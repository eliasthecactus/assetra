"""OIDC Authorization Code + PKCE against a fake identity provider (httpx MockTransport)."""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpcore
import httpx
import pytest
from authkit import age_sessions, events_of, new_client, run_setup, xsrf
from fastapi import FastAPI
from joserfc import jwt
from joserfc.jwk import RSAKey
from sqlalchemy import select

from assetra.core import outbound
from assetra.core.auth import oidc
from assetra.core.models import AuthSource, Principal
from assetra.core.runtime import Runtime

ISSUER = "https://idp.example.test/realms/corp"
CLIENT_ID = "assetra"
CLIENT_SECRET = "s3cr3t/with+chars"


@dataclass
class FakeIdP:
    """Discovery, JWKS and token endpoint; codes are minted by ``authorize`` with the user's claims."""

    key: RSAKey = field(default_factory=lambda: RSAKey.generate_key(2048, parameters={"kid": "k1"}))
    codes: dict[str, dict[str, Any]] = field(default_factory=dict)
    token_requests: list[dict[str, Any]] = field(default_factory=list)
    nonce_override: str | None = None
    omit_auth_time: bool = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
                    "id_token_signing_alg_values_supported": ["RS256"],
                    "token_endpoint_auth_methods_supported": ["client_secret_basic"],
                },
            )
        if url == f"{ISSUER}/protocol/openid-connect/certs":
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if url == f"{ISSUER}/protocol/openid-connect/token":
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append({"form": form, "auth": request.headers.get("authorization")})
            grant = self.codes.pop(form.get("code", ""), None)
            if grant is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            if base64.urlsafe_b64encode(digest).rstrip(b"=").decode() != grant["challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "PKCE"})
            expected = "Basic " + base64.b64encode(f"{CLIENT_ID}:{'s3cr3t%2Fwith%2Bchars'}".encode()).decode()
            if request.headers.get("authorization") != expected:
                return httpx.Response(401, json={"error": "invalid_client"})
            now = int(time.time())
            claims = {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "iat": now,
                "exp": now + 300,
                "auth_time": now,
                "nonce": self.nonce_override or grant["nonce"],
                **grant["claims"],
            }
            if self.omit_auth_time:
                del claims["auth_time"]
            id_token = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, self.key)
            return httpx.Response(
                200, json={"access_token": "at", "token_type": "Bearer", "id_token": id_token}
            )
        return httpx.Response(404)

    def authorize(self, location: str, claims: dict[str, Any]) -> tuple[str, str]:
        """Simulate the user logging in at the IdP; returns (code, state) for the callback."""
        params = {k: v[0] for k, v in parse_qs(urlsplit(location).query).items()}
        assert params["response_type"] == "code" and params["code_challenge_method"] == "S256"
        assert params["client_id"] == CLIENT_ID
        assert params["redirect_uri"] == "http://testserver/api/v1/auth/oidc/corp/callback"
        code = f"code-{len(self.codes)}-{time.monotonic_ns()}"
        self.codes[code] = {"nonce": params["nonce"], "challenge": params["code_challenge"], "claims": claims}
        return code, params["state"]


@pytest.fixture
def idp(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeIdP]:
    fake = FakeIdP()

    async def resolve(host: str, port: int) -> list[str]:
        return {"idp.example.test": ["203.0.113.10"], "metadata.evil.test": ["169.254.169.254"]}.get(host, [])

    monkeypatch.setattr(outbound, "resolve", resolve)
    oidc.transport = httpx.MockTransport(fake.handler)
    yield fake
    oidc.transport = None


async def _create_source(client: httpx.AsyncClient, **extra: Any) -> dict[str, Any]:
    body = {
        "id": "corp",
        "name": "Corp SSO",
        "preset": "keycloak",
        "issuer": ISSUER,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        "role_mapping": [
            {"claim": "groups", "value": "inventory-auditors", "role_key": "auditor"},
            {"claim": "realm_access.roles", "value": "asset-admin", "role_key": "asset_manager"},
        ],
        **extra,
    }
    r = await client.post("/api/v1/admin/auth-sources", json=body, headers=xsrf(client))
    assert r.status_code == 201, r.text
    return dict(r.json())


async def _oidc_login(
    c: httpx.AsyncClient, idp: FakeIdP, claims: dict[str, Any], *, next_path: str = "/assets"
) -> httpx.Response:
    r = await c.get("/api/v1/auth/oidc/corp/login", params={"next": next_path})
    assert r.status_code == 302, r.text
    code, state = idp.authorize(r.headers["location"], claims)
    return await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": state})


async def _oidc_login_fresh(app: FastAPI, idp: FakeIdP, claims: dict[str, Any], **kw: Any) -> httpx.Response:
    async with new_client(app) as c:
        return await _oidc_login(c, idp, claims, **kw)


async def test_oidc_login_jit_and_role_mapping(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    source = await _create_source(client)
    assert source["has_client_secret"] is True and "client_secret" not in source
    assert source["redirect_uri"] == "http://testserver/api/v1/auth/oidc/corp/callback"
    assert (await client.post("/api/v1/admin/auth-sources/corp/test", headers=xsrf(client))).json() == {
        "ok": True,
        "issuer": ISSUER,
        "error": None,
    }
    public = (await client.get("/api/v1/auth/sources")).json()["sources"]
    assert public == [{"id": "corp", "name": "Corp SSO", "kind": "oidc", "preset": "keycloak"}]

    claims = {
        "sub": "u-1",
        "name": "Olivia",
        "email": "olivia@example.test",
        "groups": ["inventory-auditors"],
        "realm_access": {"roles": ["asset-admin"]},
    }
    async with new_client(app) as c:
        r = await _oidc_login(c, idp, claims)
        assert r.status_code == 302 and r.headers["location"] == "/assets"
        assert idp.token_requests[-1]["form"]["grant_type"] == "authorization_code"
        me = (await c.get("/api/v1/meta/me")).json()
        assert me["auth_source"] == "corp" and me["display_name"] == "Olivia"
        assert sorted((ro["role_key"], ro["source"]) for ro in me["roles"]) == [
            ("asset_manager", "idp:corp"),
            ("auditor", "idp:corp"),
        ]
        assert "audit:read" in me["permissions"]

    # mapping is re-evaluated at every login: group removed at the IdP → role gone
    async with new_client(app) as c:
        r = await _oidc_login(c, idp, {**claims, "groups": [], "realm_access": {"roles": []}})
        assert r.status_code == 302
        me = (await c.get("/api/v1/meta/me")).json()
        assert me["roles"] == [] and "audit:read" not in me["permissions"]

    async with runtime.db.sessionmaker() as s:
        users = (await s.scalars(select(Principal).where(Principal.idp == "corp"))).all()
    assert len(users) == 1 and users[0].external_id == f"{ISSUER}|u-1"
    assert [e.action for e in await events_of(runtime, entity_id=users[0].id, entity_type="auth")].count(
        "login"
    ) == 2
    mapped = await events_of(runtime, action="roles_mapped")
    assert len(mapped) == 2


async def test_oidc_matches_on_issuer_and_sub_not_email(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    await _create_source(client)
    for sub in ("u-1", "u-2"):
        r = await _oidc_login_fresh(app, idp, {"sub": sub, "email": "same@example.test"})
        assert r.status_code == 302
    async with runtime.db.sessionmaker() as s:
        ids = (await s.scalars(select(Principal.external_id).where(Principal.idp == "corp"))).all()
    assert sorted(ids) == [f"{ISSUER}|u-1", f"{ISSUER}|u-2"]


async def test_oidc_rejects_tampering_and_open_redirects(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    await _create_source(client)

    r = await _oidc_login_fresh(app, idp, {"sub": "u-1"}, next_path="https://evil.example/steal")
    assert r.headers["location"] == "/"
    r = await _oidc_login_fresh(app, idp, {"sub": "u-1"}, next_path="//evil.example/x")
    assert r.headers["location"] == "/"

    # wrong state
    async with new_client(app) as c:
        r = await c.get("/api/v1/auth/oidc/corp/login")
        code, _ = idp.authorize(r.headers["location"], {"sub": "u-1"})
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": "forged"})
        assert r.headers["location"] == "/login?error=state_mismatch"
        assert "assetra_session" not in c.cookies

    # callback without the state cookie (e.g. login CSRF from another browser)
    async with new_client(app) as c:
        r = await c.get("/api/v1/auth/oidc/corp/login")
        code, state = idp.authorize(r.headers["location"], {"sub": "u-1"})
        c.cookies.clear()
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": state})
        assert r.headers["location"] == "/login?error=state_mismatch"

    # replayed nonce / token for another login
    idp.nonce_override = "other-nonce"
    r = await _oidc_login_fresh(app, idp, {"sub": "u-1"})
    assert r.headers["location"] == "/login?error=invalid_id_token"
    idp.nonce_override = None

    # IdP error
    async with new_client(app) as c:
        r = await c.get("/api/v1/auth/oidc/corp/login")
        _, state = idp.authorize(r.headers["location"], {"sub": "u-1"})
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"error": "access_denied", "state": state})
        assert r.headers["location"] == "/login?error=idp_error"

    async with new_client(app) as c:
        r = await c.get("/api/v1/auth/oidc/nope/login")
        assert r.headers["location"] == "/login?error=unknown_source"
    failed = await events_of(runtime, action="login_failed")
    assert {e.diff["reason"] for e in failed} >= {"state_mismatch", "invalid_id_token", "idp_error"}


async def test_oidc_jit_disabled_and_disabled_source(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    await _create_source(client, jit_provisioning=False)
    r = await _oidc_login_fresh(app, idp, {"sub": "stranger"})
    assert r.headers["location"] == "/login?error=not_provisioned"

    r = await client.patch(
        "/api/v1/admin/auth-sources/corp", json={"jit_provisioning": True}, headers=xsrf(client)
    )
    assert r.status_code == 200
    async with new_client(app) as c:
        r = await _oidc_login(c, idp, {"sub": "u-9"})
        assert r.status_code == 302 and r.headers["location"] == "/assets"
        assert (await c.get("/api/v1/meta/me")).status_code == 200
        # disabling the source ends its sessions
        r = await client.patch(
            "/api/v1/admin/auth-sources/corp", json={"enabled": False}, headers=xsrf(client)
        )
        assert r.status_code == 200
        assert (await c.get("/api/v1/meta/me")).status_code == 401
    assert (await client.get("/api/v1/auth/sources")).json()["sources"] == []


async def test_auth_source_validation_and_ssrf(
    client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    bad = {"id": "entra", "name": "Entra", "preset": "entra", "issuer": ISSUER, "client_id": "x"}
    r = await client.post("/api/v1/admin/auth-sources", json=bad, headers=xsrf(client))
    assert r.status_code == 422
    # Entra: the tenant segment must be the directory (tenant) ID; domains do not work with v2.0
    r = await client.post(
        "/api/v1/admin/auth-sources",
        json={**bad, "issuer": "https://login.microsoftonline.com/contoso.onmicrosoft.com/v2.0"},
        headers=xsrf(client),
    )
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "issuer"
    assert "use the directory (tenant) ID, a GUID" in r.json()["errors"][0]["message"]
    r = await client.post(
        "/api/v1/admin/auth-sources",
        json={**bad, "issuer": "https://login.microsoftonline.com/3f2504e0-4f89-11d3-9a0c-0305e82c3301/v2.0"},
        headers=xsrf(client),
    )
    assert r.status_code == 201 and r.json()["groups_claim"] == "groups"
    r = await client.patch(
        "/api/v1/admin/auth-sources/entra",
        json={"issuer": "https://login.microsoftonline.com/common/v2.0"},
        headers=xsrf(client),
    )
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "issuer"
    # rows stored before 1.1 with a domain keep working: only a written issuer/preset is checked
    async for s in runtime.db.write_session():
        src = await s.get(AuthSource, "entra")
        assert src is not None
        src.config = {**src.config, "issuer": "https://login.microsoftonline.com/contoso.com/v2.0"}
        await s.commit()
    r = await client.patch(
        "/api/v1/admin/auth-sources/entra", json={"name": "Entra (legacy)"}, headers=xsrf(client)
    )
    assert r.status_code == 200 and r.json()["issuer"].endswith("/contoso.com/v2.0")
    r = await client.post(
        "/api/v1/admin/auth-sources",
        json={
            **bad,
            "id": "x",
            "preset": "generic",
            "role_mapping": [{"claim": "g", "value": "v", "role_key": "nope"}],
        },
        headers=xsrf(client),
    )
    assert r.status_code == 422

    for issuer in ("http://169.254.169.254/latest", "https://metadata.evil.test", "http://[fe80::1]/x"):
        r = await client.post(
            "/api/v1/admin/auth-sources",
            json={"id": "meta", "name": "M", "issuer": issuer, "client_id": "x"},
            headers=xsrf(client),
        )
        assert r.status_code == 201, r.text
        result = (await client.post("/api/v1/admin/auth-sources/meta/test", headers=xsrf(client))).json()
        assert result["ok"] is False
        assert "link-local" in result["error"] or "metadata" in result["error"]
        assert (
            await client.delete("/api/v1/admin/auth-sources/meta", headers=xsrf(client))
        ).status_code == 204


async def test_outbound_guard() -> None:
    for url in (
        "http://169.254.169.254/",
        "http://[::ffff:169.254.169.254]/",
        "http://metadata.google.internal/",
        "ftp://idp.example.test/",
        "http://user:pw@10.0.0.1/",
        "http://0.0.0.0/",
        "http://224.0.0.1/",
    ):
        with pytest.raises(outbound.BlockedDestination):
            await outbound.check_url(url)
    for url in ("http://10.1.2.3/realms/x", "https://127.0.0.1:8443/", "http://[2001:db8::1]/"):
        await outbound.check_url(url)


class _FakeStream(httpcore.AsyncNetworkStream):
    """One canned HTTP/1.1 response; records what was written and the TLS server name."""

    def __init__(self) -> None:
        self.written = b""
        self.server_hostname: str | None = None
        self._response = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:  # noqa: ASYNC109 (httpcore's interface)
        out, self._response = self._response, b""
        return out

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:  # noqa: ASYNC109 (httpcore's interface)
        self.written += buffer

    async def aclose(self) -> None:
        pass

    async def start_tls(
        self,
        ssl_context: Any,
        server_hostname: str | None = None,
        timeout: float | None = None,  # noqa: ASYNC109 (httpcore's interface)
    ) -> httpcore.AsyncNetworkStream:
        self.server_hostname = server_hostname
        return self

    def get_extra_info(self, info: str) -> Any:
        return None


class _FakeBackend(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self.connects: list[tuple[str, int]] = []
        self.stream = _FakeStream()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 (httpcore's interface)
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.AsyncNetworkStream:
        self.connects.append((host, port))
        return self.stream


async def test_outbound_connections_are_pinned_to_vetted_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = {"idp.example.test": ["203.0.113.10"]}

    async def resolve(host: str, port: int) -> list[str]:
        return answers.get(host, [])

    monkeypatch.setattr(outbound, "resolve", resolve)
    transport = outbound.guarded_transport()
    guarded = transport._pool._network_backend
    assert isinstance(guarded, outbound.GuardedNetworkBackend)
    fake = _FakeBackend()
    guarded._inner = fake
    async with httpx.AsyncClient(transport=transport) as client:
        r = await client.get("https://idp.example.test/realms/corp")
    assert r.status_code == 200 and r.text == "ok"
    # connected to the vetted IP; TLS (SNI, certificate check) and Host still use the hostname
    assert fake.connects == [("203.0.113.10", 443)]
    assert fake.stream.server_hostname == "idp.example.test"
    assert b"Host: idp.example.test\r\n" in fake.stream.written

    # DNS rebinding: the name now resolves to the metadata service; nothing is connected
    answers["idp.example.test"] = ["169.254.169.254"]
    fake.connects.clear()
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(httpx.ConnectError, match=r"169\.254\.169\.254"):
            await client.get("http://idp.example.test/x")
    assert fake.connects == []
    with pytest.raises(httpcore.ConnectError):
        await guarded.connect_tcp("169.254.169.254", 80)
    with pytest.raises(httpcore.ConnectError):
        await guarded.connect_unix_socket("/var/run/docker.sock")


async def test_oidc_reauth_round_trip(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    await _create_source(client)
    async with new_client(app) as c:
        assert (
            await _oidc_login(c, idp, {"sub": "u-1", "groups": ["inventory-auditors"]})
        ).status_code == 302
        me = (await c.get("/api/v1/meta/me")).json()
        await age_sessions(runtime, me["id"], reauth_at=timedelta(minutes=30))
        stale = (await c.get("/api/v1/meta/me")).json()["reauth_valid_until"]

        # local reauth is not available to OIDC users; they go through the IdP with prompt=login
        r = await c.post("/api/v1/auth/reauth", json={"password": "x", "code": "123456"}, headers=xsrf(c))
        assert r.status_code == 422 and r.json()["reauth_url"].startswith("/api/v1/auth/oidc/corp/login")
        r = await c.get("/api/v1/auth/oidc/corp/login", params={"reauth": 1, "next": "/admin/users"})
        params = parse_qs(urlsplit(r.headers["location"]).query)
        assert params["prompt"] == ["login"] and params["max_age"] == ["0"]
        code, state = idp.authorize(r.headers["location"], {"sub": "u-1", "groups": ["inventory-auditors"]})
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": state})
        assert r.headers["location"] == "/admin/users"
        fresh = (await c.get("/api/v1/meta/me")).json()["reauth_valid_until"]
        assert fresh > stale

        # re-authenticating as somebody else does not refresh (or replace) the session
        r = await c.get("/api/v1/auth/oidc/corp/login", params={"reauth": 1})
        code, state = idp.authorize(r.headers["location"], {"sub": "intruder"})
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": state})
        assert r.headers["location"] == "/login?error=reauth_mismatch"
        assert (await c.get("/api/v1/meta/me")).json()["id"] == me["id"]


async def test_oidc_reauth_needs_auth_time(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, idp: FakeIdP
) -> None:
    await run_setup(client, runtime)
    await _create_source(client)
    idp.omit_auth_time = True
    async with new_client(app) as c:
        # normal logins do not need auth_time
        assert (await _oidc_login(c, idp, {"sub": "u-1"})).status_code == 302
        me = (await c.get("/api/v1/meta/me")).json()
        await age_sessions(runtime, me["id"], reauth_at=timedelta(minutes=30))
        stale = (await c.get("/api/v1/meta/me")).json()["reauth_valid_until"]
        r = await c.get("/api/v1/auth/oidc/corp/login", params={"reauth": 1})
        code, state = idp.authorize(r.headers["location"], {"sub": "u-1"})
        r = await c.get("/api/v1/auth/oidc/corp/callback", params={"code": code, "state": state})
        assert r.headers["location"] == "/login?error=reauth_failed"
        assert (await c.get("/api/v1/meta/me")).json()["reauth_valid_until"] == stale
    failed = (await events_of(runtime, action="login_failed"))[-1]
    assert failed.diff["reason"] == "reauth_failed" and "auth_time" in failed.diff["detail"]
