"""Helpers for auth, admin and CLI tests: run the setup wizard, create local users, compute TOTP codes."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pyotp
from sqlalchemy import select, update

from assetra.core.auth import bootstrap, passwords, totp
from assetra.core.db import utcnow, uuid7
from assetra.core.models import Principal, RoleAssignment, UserSession
from assetra.core.runtime import Runtime

ADMIN_PASSWORD = "correct horse battery staple"
USER_PASSWORD = "another long passphrase"


_clock = [time.time()]


def code(secret: str) -> str:
    """A TOTP code of a fresh time step: each step is accepted once per account (stored in the database)
    and tests log in several times per 30 s, so the TOTP clock moves one step per generated code."""
    _clock[0] += 30
    totp.clock = lambda: _clock[0]
    return str(pyotp.TOTP(secret).at(_clock[0]))


def xsrf(client: httpx.AsyncClient) -> dict[str, str]:
    """Header for unsafe requests with cookie auth (Angular's double-submit convention)."""
    value = client.cookies.get("XSRF-TOKEN")
    assert value, "no XSRF-TOKEN cookie; log in first"
    return {"X-XSRF-TOKEN": value}


async def setup_token(rt: Runtime) -> str:
    async with rt.db.sessionmaker() as s:
        token = await bootstrap.current_setup_token(s, rt.settings)
    assert token is not None
    return token


@dataclass
class Admin:
    id: str
    username: str
    secret: str


async def run_setup(client: httpx.AsyncClient, rt: Runtime, *, complete: bool = True) -> Admin:
    """Setup wizard: create and verify the admin (client is then logged in), optionally complete it."""
    token = await setup_token(rt)
    r = await client.post(
        "/api/v1/setup/admin",
        json={
            "setup_token": token,
            "username": "admin",
            "display_name": "Setup Admin",
            "email": "admin@example.test",
            "password": ADMIN_PASSWORD,
        },
    )
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = await client.post("/api/v1/setup/admin/verify", json={"setup_token": token, "code": code(secret)})
    assert r.status_code == 200, r.text
    admin = Admin(r.json()["id"], "admin", secret)
    if complete:
        r = await client.post("/api/v1/setup/complete", headers=xsrf(client))
        assert r.status_code == 200, r.text
    return admin


async def make_local_user(
    rt: Runtime,
    username: str,
    *,
    roles: list[str] | tuple[str, ...] = (),
    scope: dict[str, Any] | None = None,
    break_glass: bool = False,
    password: str = USER_PASSWORD,
) -> Admin:
    """Local account with password and enrolled TOTP, holding ``roles`` (optionally scoped)."""
    secret = totp.new_secret()
    async for s in rt.db.write_session():
        p = Principal(
            id=uuid7(),
            kind="user",
            idp="local",
            username=username,
            display_name=username.title(),
            email=f"{username}@example.test",
            password_hash=passwords.hash_password(password),
            totp_enabled=True,
            is_break_glass=break_glass,
        )
        p.totp_secret_enc = totp.encrypt_secret(rt.settings, secret, p.id)
        s.add(p)
        await s.flush()
        for role in roles:
            s.add(RoleAssignment(principal_id=p.id, role_key=role, scope=scope, source="manual"))
        await s.commit()
    return Admin(p.id, username, secret)


async def login(client: httpx.AsyncClient, user: Admin, password: str = USER_PASSWORD) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/login",
        json={"username": user.username, "password": password, "code": code(user.secret)},
    )


def new_client(app: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def age_sessions(rt: Runtime, principal_id: str, **deltas: timedelta) -> None:
    """Move session timestamps into the past (``last_seen_at``, ``created_at``, ``reauth_at``)."""
    now = utcnow()
    async for s in rt.db.write_session():
        await s.execute(
            update(UserSession)
            .where(UserSession.principal_id == principal_id)
            .values(**{k: now - v for k, v in deltas.items()})
        )
        await s.commit()


async def events_of(rt: Runtime, **where: Any) -> list[Any]:
    from assetra.core.models import ChangeEvent

    async with rt.db.sessionmaker() as s:
        q = select(ChangeEvent).order_by(ChangeEvent.id)
        for k, v in where.items():
            q = q.where(getattr(ChangeEvent, k) == v)
        return list((await s.scalars(q)).all())
