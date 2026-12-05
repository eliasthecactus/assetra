"""Local login with TOTP, lockout, CSRF, session timeouts, re-authentication, break-glass policy."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from authkit import (
    ADMIN_PASSWORD,
    USER_PASSWORD,
    age_sessions,
    code,
    events_of,
    login,
    make_local_user,
    new_client,
    run_setup,
    xsrf,
)
from fastapi import FastAPI
from pydantic import SecretStr

from assetra.api.app import create_app
from assetra.config import Settings
from assetra.core.models import Principal
from assetra.core.runtime import Runtime


async def test_login_with_totp_and_generic_failures(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime
) -> None:
    await run_setup(client, runtime)
    user = await make_local_user(runtime, "alice", roles=["viewer"])
    async with new_client(app) as c:
        failures = [
            {"username": "alice", "password": USER_PASSWORD, "code": "000000"},
            {"username": "alice", "password": "wrong password!", "code": code(user.secret)},
            {"username": "nobody", "password": USER_PASSWORD, "code": "123456"},
        ]
        bodies = []
        for body in failures:
            r = await c.post("/api/v1/auth/login", json=body)
            assert r.status_code == 401
            bodies.append(r.json()["detail"])
        assert len(set(bodies)) == 1  # no hint which part was wrong or whether the user exists

        r = await login(c, user)
        assert r.status_code == 200, r.text
        me = r.json()
        assert me["username"] == "alice" and me["auth_source"] == "local"
        assert "assets:read" in me["permissions"] and "assets:write" not in me["permissions"]
        assert me["reauth_valid_until"] is not None
        assert (await c.get("/api/v1/meta/me")).json()["id"] == user.id

        # the same code cannot be replayed within its time step
        totp_code = code(user.secret)
        r1 = await c.post(
            "/api/v1/auth/login", json={"username": "alice", "password": USER_PASSWORD, "code": totp_code}
        )
        r2 = await c.post(
            "/api/v1/auth/login", json={"username": "alice", "password": USER_PASSWORD, "code": totp_code}
        )
        assert r1.status_code == 200 and r2.status_code == 401

        r = await c.post("/api/v1/auth/logout", headers=xsrf(c))
        assert r.status_code == 204
        assert (await c.get("/api/v1/meta/me")).status_code == 401

    failed = await events_of(runtime, action="login_failed")
    reasons = [e.diff["reason"] for e in failed]
    assert {"bad_code", "bad_password", "unknown_user"} <= set(reasons)


async def test_lockout_with_backoff_and_retry_after(app: FastAPI, runtime: Runtime) -> None:
    user = await make_local_user(runtime, "bob", roles=["viewer"])
    async with new_client(app) as c:
        for _ in range(5):
            r = await c.post(
                "/api/v1/auth/login", json={"username": "bob", "password": "nope nope nope", "code": "1"}
            )
            assert r.status_code == 401
        r = await c.post(
            "/api/v1/auth/login", json={"username": "bob", "password": "nope nope nope", "code": "1"}
        )
        assert r.status_code == 429
        assert r.json()["type"].endswith("/rate-limited")
        retry = int(r.headers["Retry-After"])
        assert 0 < retry <= 60
        # correct credentials are refused while locked
        r = await login(c, user)
        assert r.status_code == 429


async def test_csrf_required_for_unsafe_cookie_requests(app: FastAPI, runtime: Runtime) -> None:
    user = await make_local_user(runtime, "carol", roles=["viewer"])
    async with new_client(app) as c:
        assert (await login(c, user)).status_code == 200
        body = {"name": "t", "scopes": ["assets:read"], "expires_in_days": 5}
        r = await c.post("/api/v1/tokens", json=body)
        assert r.status_code == 403
        r = await c.post("/api/v1/tokens", json=body, headers={"X-XSRF-TOKEN": "forged"})
        assert r.status_code == 403
        r = await c.post("/api/v1/tokens", json=body, headers=xsrf(c))
        assert r.status_code == 201, r.text
        # safe methods need no header
        assert (await c.get("/api/v1/tokens")).status_code == 200


async def test_session_idle_and_absolute_timeouts(app: FastAPI, runtime: Runtime) -> None:
    user = await make_local_user(runtime, "dave", roles=["viewer"])
    async with new_client(app) as c:
        assert (await login(c, user)).status_code == 200
        await age_sessions(runtime, user.id, last_seen_at=timedelta(minutes=30))
        assert (await c.get("/api/v1/meta/me")).status_code == 200
        await age_sessions(runtime, user.id, last_seen_at=timedelta(minutes=61))
        assert (await c.get("/api/v1/meta/me")).status_code == 401

        assert (await login(c, user)).status_code == 200
        await age_sessions(
            runtime, user.id, created_at=timedelta(hours=12, minutes=1), last_seen_at=timedelta(seconds=1)
        )
        assert (await c.get("/api/v1/meta/me")).status_code == 401


async def test_reauth_gates_sensitive_actions(client: httpx.AsyncClient, runtime: Runtime) -> None:
    admin = await run_setup(client, runtime)
    await make_local_user(runtime, "glass", roles=["administrator"], break_glass=True)
    await age_sessions(runtime, admin.id, reauth_at=timedelta(minutes=11))
    me = (await client.get("/api/v1/meta/me")).json()
    assert me["reauth_valid_until"] is not None

    r = await client.patch(
        "/api/v1/admin/settings", json={"local_login": "break_glass_only"}, headers=xsrf(client)
    )
    assert r.status_code == 403
    assert r.json()["type"].endswith("/reauth-required")
    assert r.json()["reauth_url"] == "/api/v1/auth/reauth"

    r = await client.post(
        "/api/v1/auth/reauth",
        json={"password": "wrong password", "code": code(admin.secret)},
        headers=xsrf(client),
    )
    assert r.status_code == 403
    r = await client.post(
        "/api/v1/auth/reauth",
        json={"password": ADMIN_PASSWORD, "code": code(admin.secret)},
        headers=xsrf(client),
    )
    assert r.status_code == 204
    r = await client.patch(
        "/api/v1/admin/settings", json={"local_login": "break_glass_only"}, headers=xsrf(client)
    )
    assert r.status_code == 200, r.text
    assert r.json()["local_login"] == "break_glass_only"
    ev = (await events_of(runtime, entity_type="setting", entity_id="auth.local_login"))[-1]
    assert ev.severity == "high"


async def test_break_glass_only_policy(app: FastAPI, client: httpx.AsyncClient, runtime: Runtime) -> None:
    admin = await run_setup(client, runtime)
    # refuse to lock everybody out: a break-glass account must exist first
    r = await client.patch(
        "/api/v1/admin/settings", json={"local_login": "break_glass_only"}, headers=xsrf(client)
    )
    assert r.status_code == 409
    glass = await make_local_user(runtime, "glass", roles=["administrator"], break_glass=True)
    r = await client.patch(
        "/api/v1/admin/settings", json={"local_login": "break_glass_only"}, headers=xsrf(client)
    )
    assert r.status_code == 200
    assert (await client.get("/api/v1/auth/sources")).json()["local_login"] == "break_glass_only"

    # existing non-break-glass local sessions end, new logins are refused
    assert (await client.get("/api/v1/meta/me")).status_code == 401
    async with new_client(app) as c:
        r = await c.post(
            "/api/v1/auth/login",
            json={"username": "admin", "password": ADMIN_PASSWORD, "code": code(admin.secret)},
        )
        assert r.status_code == 401
        r = await login(c, glass)
        assert r.status_code == 200
        assert r.json()["is_break_glass"] is True
    ev = (await events_of(runtime, action="break_glass_login"))[-1]
    assert ev.severity == "high" and ev.entity_id == glass.id


@pytest.fixture
async def https_app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    settings = Settings(
        DATABASE_URL=f"sqlite+aiosqlite:///{tmp_path / 'https.db'}",
        ASSETRA_SECRET_KEY=SecretStr("test-secret-key-0123456789abcdef0123456789"),
        ASSETRA_BASE_URL="https://assetra.example.test",
        ASSETRA_DATA_DIR=tmp_path / "data",
        ASSETRA_LOG_JSON=False,
    )
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


async def test_cookies_secure_and_hsts_on_https(https_app: FastAPI) -> None:
    rt: Runtime = https_app.state.runtime
    user = await make_local_user(rt, "erin", roles=["viewer"])
    transport = httpx.ASGITransport(app=https_app)
    async with httpx.AsyncClient(transport=transport, base_url="https://assetra.example.test") as c:
        r = await login(c, user)
        assert r.status_code == 200
        for cookie in r.headers.get_list("set-cookie"):
            assert "Secure" in cookie
        assert r.headers["Strict-Transport-Security"].startswith("max-age=")


async def test_totp_codes_are_single_use_across_workers(
    app: FastAPI, runtime: Runtime, settings: Settings
) -> None:
    user = await make_local_user(runtime, "tom", roles=["viewer"])
    older = code(user.secret)
    current = code(user.secret)
    body = {"username": "tom", "password": USER_PASSWORD, "code": current}
    async with new_client(app) as c:
        assert (await c.post("/api/v1/auth/login", json=body)).status_code == 200
    # a second worker (or a restarted process) sees the used step in the database
    other = create_app(settings)
    async with other.router.lifespan_context(other), new_client(other) as c:
        assert (await c.post("/api/v1/auth/login", json=body)).status_code == 401
        r = await c.post("/api/v1/auth/login", json={**body, "code": older})
        assert r.status_code == 401  # an older step is not accepted after a newer one either
        assert (await login(c, user)).status_code == 200
    async with runtime.db.sessionmaker() as s:
        row = await s.get(Principal, user.id)
        assert row is not None and row.totp_last_step is not None
    reasons = [e.diff["reason"] for e in await events_of(runtime, action="login_failed")]
    assert reasons == ["code_reused", "code_reused"]
