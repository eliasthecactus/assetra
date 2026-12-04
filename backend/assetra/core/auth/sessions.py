"""Server-side browser sessions with idle and absolute timeouts, and the CSRF double-submit cookie.

The session cookie holds a random value; the database stores only its SHA-256 (``user_session.id``).
The CSRF token is random per session, stored with it and mirrored into the readable ``XSRF-TOKEN``
cookie; unsafe requests must echo it in ``X-XSRF-TOKEN`` (Angular's default names).
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Response
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core.auth import store
from assetra.core.db import random_token, utcnow
from assetra.core.models import Principal, UserSession

SESSION_COOKIE = "assetra_session"
CSRF_COOKIE = "XSRF-TOKEN"
CSRF_HEADER = "X-XSRF-TOKEN"
_TOUCH_INTERVAL = timedelta(seconds=60)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class IssuedSession:
    cookie: str
    csrf_token: str
    row: UserSession
    max_age: int


async def create_session(
    db: AsyncSession,
    principal: Principal,
    *,
    auth_source: str,
    settings: Settings,
    ip: str | None,
    user_agent: str | None,
) -> IssuedSession:
    """New session; a fresh login counts as a (re-)authentication."""
    cfg = await store.auth_settings(db, settings)
    now = utcnow()
    cookie = random_token(32)
    lifetime = timedelta(hours=cfg.session_absolute_hours)
    row = UserSession(
        id=sha256_hex(cookie),
        principal_id=principal.id,
        csrf_token=random_token(32),
        auth_source=auth_source,
        created_at=now,
        last_seen_at=now,
        expires_at=now + lifetime,
        reauth_at=now,
        ip=ip,
        user_agent=(user_agent or "")[:400] or None,
    )
    db.add(row)
    return IssuedSession(cookie, row.csrf_token, row, int(lifetime.total_seconds()))


def set_cookies(response: Response, issued: IssuedSession, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        issued.cookie,
        max_age=issued.max_age,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.set_cookie(
        CSRF_COOKIE,
        issued.csrf_token,
        max_age=issued.max_age,
        path="/",
        secure=settings.cookie_secure,
        httponly=False,
        samesite="lax",
    )


def clear_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in ((SESSION_COOKIE, True), (CSRF_COOKIE, False)):
        response.delete_cookie(
            name, path="/", secure=settings.cookie_secure, httponly=httponly, samesite="lax"
        )


async def load_session(db: AsyncSession, cookie: str, settings: Settings) -> UserSession | None:
    """Valid session for ``cookie`` or None. Expired sessions are deleted; activity is recorded."""
    if not cookie or len(cookie) > 200:
        return None
    row = await db.get(UserSession, sha256_hex(cookie))
    if row is None:
        return None
    cfg = await store.auth_settings(db, settings)
    now = utcnow()
    absolute = min(row.expires_at, row.created_at + timedelta(hours=cfg.session_absolute_hours))
    if now >= absolute or now - row.last_seen_at >= timedelta(minutes=cfg.session_idle_minutes):
        await db.delete(row)
        return None
    if now - row.last_seen_at >= _TOUCH_INTERVAL:
        row.last_seen_at = now
    return row


def csrf_valid(row: UserSession, header_value: str | None) -> bool:
    return bool(header_value) and hmac.compare_digest(row.csrf_token, header_value or "")


async def revoke(db: AsyncSession, cookie: str | None) -> None:
    if cookie:
        await db.execute(delete(UserSession).where(UserSession.id == sha256_hex(cookie)))


async def revoke_all(db: AsyncSession, principal_id: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.principal_id == principal_id))
