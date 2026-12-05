"""Local accounts: username + password + TOTP in one step, lockout with backoff, break-glass policy."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import crypto, events
from assetra.core.auth import audit, passwords, sessions, store, throttle, totp
from assetra.core.db import utcnow
from assetra.core.errors import ReauthRequired, TooManyRequests, Unauthorized, ValidationFailed
from assetra.core.models import Principal, UserSession
from assetra.core.rbac import AuthContext

log = logging.getLogger(__name__)

GENERIC_FAILURE = "invalid username, password or code"


def normalise_username(username: str) -> str:
    return username.strip().lower()


async def find_local_user(db: AsyncSession, username: str) -> Principal | None:
    return await db.scalar(
        select(Principal).where(
            func.lower(Principal.username) == normalise_username(username),
            Principal.idp == "local",
            Principal.kind == "user",
        )
    )


async def check_credentials(
    db: AsyncSession, settings: Settings, principal: Principal | None, password: str, code: str
) -> str | None:
    """None when password and TOTP code are valid, else a reason (for the audit log only)."""
    if principal is None:
        passwords.verify_password(None, password)  # same work as a real check: no timing oracle
        return "unknown_user"
    if not passwords.verify_password(principal.password_hash, password):
        return "bad_password"
    if not principal.is_active:
        return "inactive"
    if not principal.totp_secret_enc:
        return "mfa_not_enrolled"
    try:
        secret = totp.decrypt_secret(settings, principal.totp_secret_enc, principal.id)
    except crypto.DecryptionError:
        # Logs only the principal id (semgrep: logger-credential-disclosure false positive).
        # nosemgrep
        log.error("TOTP secret of principal %s cannot be decrypted (wrong secret key?)", principal.id)
        return "mfa_secret_unreadable"
    step = totp.matching_step(secret, code)
    if step is None:
        return "bad_code"
    if not await totp.claim_step(db, principal, step):
        return "code_reused"
    return None


def _retry_after(principal: Principal | None, ip_key: str, user_key: str) -> int:
    retry = max(throttle.login_ips.retry_after(ip_key), throttle.login_users.retry_after(user_key))
    if principal is not None and principal.locked_until is not None:
        retry = max(retry, math.ceil((principal.locked_until - utcnow()).total_seconds()))
    return retry


def _register_failure(principal: Principal | None, ip_key: str, user_key: str) -> None:
    throttle.login_ips.fail(ip_key)
    throttle.login_users.fail(user_key)
    if principal is not None:
        principal.failed_logins = (principal.failed_logins or 0) + 1
        seconds = throttle.USER_POLICY.lock_seconds(principal.failed_logins)
        principal.locked_until = utcnow() + timedelta(seconds=seconds) if seconds else None


@dataclass(frozen=True)
class LoginResult:
    principal: Principal
    session: sessions.IssuedSession


async def login(
    db: AsyncSession,
    settings: Settings,
    *,
    username: str,
    password: str,
    code: str,
    ip: str | None,
    user_agent: str | None,
) -> LoginResult:
    """Authenticate a local account. Failures are committed (counters, audit) before raising."""
    user_key = normalise_username(username)[:200]
    ip_key = ip or "unknown"
    principal = await find_local_user(db, user_key)

    retry = _retry_after(principal, ip_key, user_key)
    if retry > 0:
        raise TooManyRequests("too many failed logins; try again later", retry_after=retry)

    reason = await check_credentials(db, settings, principal, password, code)
    if reason is None and principal is not None:
        policy = await store.get(db, store.LOCAL_LOGIN, "all")
        if policy == "break_glass_only" and not principal.is_break_glass:
            reason = "local_login_disabled"

    if reason is not None:
        _register_failure(principal, ip_key, user_key)
        await audit.record(
            db,
            audit.actor(principal) if principal else audit.anonymous(),
            "login_failed",
            subject_id=principal.id if principal else None,
            diff={"username": user_key, "ip": ip, "reason": reason, "auth_source": "local"},
        )
        await events.commit(db)
        raise Unauthorized(GENERIC_FAILURE)

    if principal is None:
        raise Unauthorized(GENERIC_FAILURE)
    throttle.login_users.reset(user_key)
    now = utcnow()
    principal.failed_logins = 0
    principal.locked_until = None
    principal.last_login_at = now
    principal.totp_enabled = True  # first successful code after enrolment or MFA reset confirms it
    if principal.password_hash and passwords.needs_rehash(principal.password_hash):
        principal.password_hash = passwords.hash_password(password)
    issued = await sessions.create_session(
        db, principal, auth_source="local", settings=settings, ip=ip, user_agent=user_agent
    )
    if principal.is_break_glass:
        await audit.record(
            db,
            audit.actor(principal, auth_source="local"),
            "break_glass_login",
            subject_id=principal.id,
            diff={"username": principal.username, "ip": ip, "auth_source": "local"},
            severity="high",
        )
    else:
        await audit.record(
            db,
            audit.actor(principal, auth_source="local"),
            "login",
            subject_id=principal.id,
            diff={"ip": ip, "auth_source": "local"},
        )
    return LoginResult(principal, issued)


async def reauthenticate(
    db: AsyncSession, settings: Settings, ctx: AuthContext, *, password: str, code: str, ip: str | None
) -> None:
    """Refresh ``reauth_at`` of the caller's session after a password + TOTP check."""
    if ctx.session_id is None or ctx.principal_id is None:
        raise ValidationFailed("re-authentication needs an interactive session")
    if ctx.auth_source != "local":
        raise ValidationFailed(
            "OIDC accounts re-authenticate through their identity provider",
            reauth_url=f"/api/v1/auth/oidc/{ctx.auth_source}/login?reauth=1",
        )
    principal = await db.get(Principal, ctx.principal_id)
    user_key = normalise_username(principal.username or "") if principal else ""
    ip_key = ip or "unknown"
    retry = _retry_after(principal, ip_key, user_key)
    if retry > 0:
        raise TooManyRequests("too many failed attempts; try again later", retry_after=retry)
    reason = await check_credentials(db, settings, principal, password, code)
    if reason is not None:
        _register_failure(principal, ip_key, user_key)
        await audit.record(
            db, ctx, "reauth_failed", subject_id=ctx.principal_id, diff={"ip": ip, "reason": reason}
        )
        await events.commit(db)
        raise ReauthRequired(GENERIC_FAILURE)
    if principal is None:
        raise ReauthRequired(GENERIC_FAILURE)
    throttle.login_users.reset(user_key)
    principal.failed_logins = 0
    principal.locked_until = None
    row = await db.get(UserSession, ctx.session_id)
    if row is None:
        raise Unauthorized("session expired")
    row.reauth_at = utcnow()
    await audit.record(db, ctx, "reauth", subject_id=ctx.principal_id, diff={"ip": ip})


async def logout(db: AsyncSession, ctx: AuthContext, cookie: str | None) -> None:
    await sessions.revoke(db, cookie)
    if ctx.principal_id is not None:
        await audit.record(db, ctx, "logout", subject_id=ctx.principal_id)
