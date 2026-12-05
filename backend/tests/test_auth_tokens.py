"""Personal and service-account API tokens: scopes, intersection with current grants, revocation."""

from __future__ import annotations

import hashlib
from datetime import timedelta

import httpx
from authkit import ADMIN_PASSWORD, age_sessions, code, login, make_local_user, new_client, run_setup, xsrf
from fastapi import FastAPI
from sqlalchemy import delete, select

from assetra.api.middleware import TokenBucketLimiter
from assetra.core.auth.grants import intersect_permissions, restrict_grants
from assetra.core.models import ApiToken, RoleAssignment
from assetra.core.rbac import Grant, Scope
from assetra.core.runtime import Runtime


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_intersection_keeps_role_scopes_and_wildcards() -> None:
    assert intersect_permissions({"*"}, {"assets:read"}) == {"assets:read"}
    assert intersect_permissions({"assets:read", "assets:write"}, {"*"}) == {"assets:read", "assets:write"}
    assert intersect_permissions({"isms.*"}, {"isms.risk:read", "assets:read"}) == {"isms.risk:read"}
    finance = Scope(org_units=("finance",))
    grants = restrict_grants(
        [Grant(frozenset({"assets:read", "assets:write"}), finance), Grant(frozenset({"types:read"}))],
        ["assets:write", "audit:read"],
    )
    assert grants == [Grant(frozenset({"assets:write"}), finance)]


async def test_personal_token_scopes_intersect_current_grants(app: FastAPI, runtime: Runtime) -> None:
    user = await make_local_user(runtime, "tara", roles=["contributor"])
    async with new_client(app) as c:
        assert (await login(c, user)).status_code == 200
        r = await c.post(
            "/api/v1/tokens",
            json={"name": "too much", "scopes": ["assets:read", "assets:delete"], "expires_in_days": 30},
            headers=xsrf(c),
        )
        assert r.status_code == 403
        assert r.json()["missing"] == ["assets:delete"]
        r = await c.post(
            "/api/v1/tokens",
            json={"name": "x", "scopes": ["no.such:perm"], "expires_in_days": 30},
            headers=xsrf(c),
        )
        assert r.status_code == 422

        r = await c.post(
            "/api/v1/tokens",
            json={
                "name": "ci",
                "scopes": ["assets:read", "assets:write", "tokens:manage"],
                "expires_in_days": 30,
            },
            headers=xsrf(c),
        )
        assert r.status_code == 201, r.text
        created = r.json()
        token = created["token"]
        assert token.startswith("ast_") and created["prefix"] == token[:12]
        listed = (await c.get("/api/v1/tokens")).json()["items"]
        assert [t["id"] for t in listed] == [created["id"]] and "token" not in listed[0]

    async with runtime.db.sessionmaker() as s:
        row = await s.get(ApiToken, created["id"])
        assert row is not None and row.token_hash == hashlib.sha256(token.encode()).hexdigest()

    async with new_client(app) as api:
        me = (await api.get("/api/v1/meta/me", headers=bearer(token))).json()
        assert set(me["permissions"]) == {"assets:read", "assets:write", "tokens:manage"}
        # tokens cannot create tokens (a leaked token must not mint longer-lived ones)
        r = await api.post(
            "/api/v1/tokens",
            json={"name": "nested", "scopes": ["assets:read"], "expires_in_days": 1},
            headers=bearer(token),
        )
        assert r.status_code == 403 and "interactive session" in r.json()["detail"]
        assert len((await api.get("/api/v1/tokens", headers=bearer(token))).json()["items"]) == 1

        # rights shrink with the owner's grants: contributor → viewer
        async for s in runtime.db.write_session():
            await s.execute(delete(RoleAssignment).where(RoleAssignment.principal_id == user.id))
            s.add(RoleAssignment(principal_id=user.id, role_key="viewer", source="manual"))
            await s.commit()
        me = (await api.get("/api/v1/meta/me", headers=bearer(token))).json()
        assert set(me["permissions"]) == {"assets:read", "tokens:manage"}

        r = await api.delete(f"/api/v1/tokens/{created['id']}", headers=bearer(token))
        assert r.status_code == 204
        r = await api.get("/api/v1/meta/me", headers=bearer(token))
        assert r.status_code == 401
        assert (await api.get("/api/v1/meta/me", headers=bearer("ast_unknown"))).status_code == 401
        assert (await api.get("/api/v1/meta/me", headers={"Authorization": "Basic abc"})).status_code == 401


async def test_service_account_tokens(client: httpx.AsyncClient, runtime: Runtime, app: FastAPI) -> None:
    await run_setup(client, runtime)
    r = await client.post(
        "/api/v1/admin/service-accounts", json={"display_name": "Exporter"}, headers=xsrf(client)
    )
    assert r.status_code == 201
    sa = r.json()
    assert sa["kind"] == "service"
    assert [a["id"] for a in (await client.get("/api/v1/admin/service-accounts")).json()["items"]] == [
        sa["id"]
    ]

    r = await client.post(
        f"/api/v1/admin/service-accounts/{sa['id']}/tokens",
        json={"name": "nightly", "scopes": ["assets:read", "assets:export"], "expires_in_days": 90},
        headers=xsrf(client),
    )
    assert r.status_code == 201, r.text
    created = r.json()
    async with new_client(app) as api:
        me = (await api.get("/api/v1/meta/me", headers=bearer(created["token"]))).json()
        assert me["kind"] == "service"
        assert set(me["permissions"]) == {"assets:read", "assets:export"}
        # service accounts cannot assign themselves rights: no admin access
        assert (await api.get("/api/v1/admin/users", headers=bearer(created["token"]))).status_code == 403

        r = await client.delete(
            f"/api/v1/admin/service-accounts/{sa['id']}/tokens/{created['id']}", headers=xsrf(client)
        )
        assert r.status_code == 204
        assert (await api.get("/api/v1/meta/me", headers=bearer(created["token"]))).status_code == 401
    tokens = (await client.get(f"/api/v1/admin/service-accounts/{sa['id']}/tokens")).json()["items"]
    assert tokens[0]["revoked_at"] is not None


async def test_token_callers_cannot_pass_reauth(
    client: httpx.AsyncClient, runtime: Runtime, app: FastAPI
) -> None:
    await run_setup(client, runtime)
    r = await client.post(
        "/api/v1/tokens", json={"name": "admin", "scopes": ["*"], "expires_in_days": 1}, headers=xsrf(client)
    )
    token = r.json()["token"]
    async with new_client(app) as api:
        r = await api.patch("/api/v1/admin/settings", json={"local_login": "all"}, headers=bearer(token))
        assert r.status_code == 200  # unchanged value: nothing sensitive happens
        r = await client.post("/api/v1/admin/roles", json={"key": "r1", "name": "R1"}, headers=xsrf(client))
        assert r.status_code == 201
        sa = (
            await client.post(
                "/api/v1/admin/service-accounts", json={"display_name": "Bot"}, headers=xsrf(client)
            )
        ).json()
        token_body = {"name": "t", "scopes": ["assets:read"], "expires_in_days": 1}
        for method, url, body in [
            ("POST", "/api/v1/admin/roles", {"key": "r2", "name": "R2"}),
            ("PATCH", "/api/v1/admin/roles/r1", {"permissions": ["assets:read"]}),
            ("DELETE", "/api/v1/admin/roles/r1", None),
            ("POST", "/api/v1/admin/service-accounts", {"display_name": "Bot 2"}),
            ("POST", f"/api/v1/admin/service-accounts/{sa['id']}/tokens", token_body),
        ]:
            r = await api.request(method, url, json=body, headers=bearer(token))
            assert r.status_code == 403 and r.json()["type"].endswith("/reauth-required"), (method, url)
            assert r.json()["reauth_url"] is None


async def test_role_and_service_account_creation_need_recent_reauth(
    client: httpx.AsyncClient, runtime: Runtime
) -> None:
    admin = await run_setup(client, runtime)
    sa = (
        await client.post(
            "/api/v1/admin/service-accounts", json={"display_name": "Bot"}, headers=xsrf(client)
        )
    ).json()
    await age_sessions(runtime, admin.id, reauth_at=timedelta(minutes=11))
    token_body = {"name": "t", "scopes": ["assets:read"], "expires_in_days": 1}
    for url, body in [
        ("/api/v1/admin/roles", {"key": "r1", "name": "R1"}),
        ("/api/v1/admin/service-accounts", {"display_name": "Bot 2"}),
        (f"/api/v1/admin/service-accounts/{sa['id']}/tokens", token_body),
    ]:
        r = await client.post(url, json=body, headers=xsrf(client))
        assert r.status_code == 403 and r.json()["type"].endswith("/reauth-required"), url
        assert r.json()["reauth_url"] == "/api/v1/auth/reauth"
    r = await client.post(
        "/api/v1/auth/reauth",
        json={"password": ADMIN_PASSWORD, "code": code(admin.secret)},
        headers=xsrf(client),
    )
    assert r.status_code == 204, r.text
    r = await client.post("/api/v1/admin/roles", json={"key": "r1", "name": "R1"}, headers=xsrf(client))
    assert r.status_code == 201


async def test_rate_limit_per_token(client: httpx.AsyncClient, runtime: Runtime, app: FastAPI) -> None:
    await run_setup(client, runtime)
    token = (
        await client.post(
            "/api/v1/tokens",
            json={"name": "t", "scopes": ["assets:read"], "expires_in_days": 1},
            headers=xsrf(client),
        )
    ).json()["token"]
    app.state.rate_limits.per_credential = TokenBucketLimiter(3, 3)
    async with new_client(app) as api:
        codes = [(await api.get("/api/v1/meta/me", headers=bearer(token))).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        r = await api.get("/api/v1/meta/me", headers=bearer(token))
        assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
        # other credentials have their own bucket
        assert (await client.get("/api/v1/meta/me")).status_code == 200
    async with runtime.db.sessionmaker() as s:
        assert (await s.scalars(select(ApiToken))).first() is not None
