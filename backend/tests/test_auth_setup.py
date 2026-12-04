"""Setup wizard: token, admin with mandatory TOTP, configuration, permanent lock."""

from __future__ import annotations

import httpx
from authkit import ADMIN_PASSWORD, code, events_of, run_setup, setup_token, xsrf
from fastapi import FastAPI

from assetra.core.auth import bootstrap
from assetra.core.runtime import Runtime


async def test_setup_happy_path_then_locked(client: httpx.AsyncClient, runtime: Runtime) -> None:
    r = await client.get("/api/v1/setup/status")
    assert r.json() == {"required": True, "stage": "admin"}
    token = await setup_token(runtime)
    assert token.startswith("ast_setup_")

    r = await client.post(
        "/api/v1/setup/admin",
        json={"setup_token": token, "username": "Admin", "display_name": "Admin", "password": ADMIN_PASSWORD},
    )
    assert r.status_code == 200, r.text
    enrol = r.json()
    assert enrol["otpauth_uri"].startswith("otpauth://totp/Assetra:admin")
    assert (await client.get("/api/v1/setup/status")).json()["stage"] == "totp"

    # TOTP is mandatory: a wrong code does not finish enrolment and gives no session
    r = await client.post("/api/v1/setup/admin/verify", json={"setup_token": token, "code": "000000"})
    assert r.status_code == 422
    assert "assetra_session" not in client.cookies

    r = await client.post(
        "/api/v1/setup/admin/verify", json={"setup_token": token, "code": code(enrol["secret"])}
    )
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["username"] == "admin" and me["totp_enabled"] is True
    assert "admin.modules:manage" in me["permissions"]
    cookies = r.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("assetra_session="))
    assert (
        "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie and "Secure" not in session_cookie
    )
    xsrf_cookie = next(c for c in cookies if c.startswith("XSRF-TOKEN="))
    assert "HttpOnly" not in xsrf_cookie
    assert (await client.get("/api/v1/setup/status")).json()["stage"] == "configure"

    r = await client.get("/api/v1/setup/config")
    assert r.status_code == 200
    assert r.json()["base_url"] == "http://testserver"
    r = await client.put(
        "/api/v1/setup/config",
        json={"base_url": "https://assetra.example.test/", "enabled_modules": []},
        headers=xsrf(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["base_url"] == "https://assetra.example.test"

    r = await client.post("/api/v1/setup/complete", headers=xsrf(client))
    assert r.json() == {"stage": "done"}
    assert (await client.get("/api/v1/setup/status")).json() == {"required": False, "stage": "done"}

    # locked forever: 410 for every wizard step, even for the logged-in admin and with the old token
    for method, path, body in (
        (
            "POST",
            "/api/v1/setup/admin",
            {"setup_token": token, "username": "x2", "display_name": "x", "password": ADMIN_PASSWORD},
        ),
        ("POST", "/api/v1/setup/admin/verify", {"setup_token": token, "code": "123456"}),
        ("GET", "/api/v1/setup/config", None),
        ("POST", "/api/v1/setup/complete", None),
    ):
        r = await client.request(method, path, json=body, headers=xsrf(client))
        assert r.status_code == 410, (path, r.text)
        assert r.json()["type"].endswith("/gone")

    actions = [e.action for e in await events_of(runtime, entity_type="auth")]
    assert actions[:3] == ["setup_admin_created", "setup_admin_verified", "login"]
    completed = await events_of(runtime, action="setup_completed")
    assert completed and completed[0].severity == "high"


async def test_setup_rejects_wrong_token_and_throttles(client: httpx.AsyncClient) -> None:
    body = {
        "setup_token": "ast_setup_wrong",
        "username": "admin",
        "display_name": "A",
        "password": ADMIN_PASSWORD,
    }
    for _ in range(10):
        r = await client.post("/api/v1/setup/admin", json=body)
        assert r.status_code == 401
    r = await client.post("/api/v1/setup/admin", json=body)
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0


async def test_setup_password_policy(client: httpx.AsyncClient, runtime: Runtime) -> None:
    token = await setup_token(runtime)
    r = await client.post(
        "/api/v1/setup/admin",
        json={"setup_token": token, "username": "admin", "display_name": "A", "password": "short"},
    )
    assert r.status_code == 422


async def test_setup_token_survives_restart_and_config_needs_admin(app: FastAPI, runtime: Runtime) -> None:
    token = await setup_token(runtime)
    async with runtime.db.sessionmaker() as s:
        await bootstrap.initialise(s, runtime.settings, runtime.modules)
        await s.commit()
    assert await setup_token(runtime) == token  # a restart (or a CLI command) keeps the logged token valid
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        assert (await c.get("/api/v1/setup/config")).status_code == 401


async def test_completed_setup_clears_token(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await run_setup(client, runtime)
    async with runtime.db.sessionmaker() as s:
        assert await bootstrap.current_setup_token(s, runtime.settings) is None
