"""Re-authentication for sensitive actions (role changes, auth sources, login policy, purge, MFA reset)."""

from __future__ import annotations

from datetime import datetime, timedelta

from assetra.config import Settings
from assetra.core.db import utcnow
from assetra.core.errors import ReauthRequired
from assetra.core.rbac import AuthContext


def reauth_valid_until(ctx: AuthContext, settings: Settings) -> datetime | None:
    if ctx.reauth_at is None or ctx.session_id is None:
        return None
    return ctx.reauth_at + timedelta(minutes=settings.reauth_window_minutes)


def require_recent_auth(ctx: AuthContext, settings: Settings) -> None:
    """Raise ``ReauthRequired`` unless the caller authenticated within the re-auth window.

    Internal system contexts (CLI, jobs) pass. API tokens can never re-authenticate, so token callers
    cannot perform sensitive actions; those need an interactive session.
    """
    if ctx.kind == "system":
        return
    until = reauth_valid_until(ctx, settings)
    if until is None or until <= utcnow():
        hint = (
            f"/api/v1/auth/oidc/{ctx.auth_source}/login?reauth=1"
            if ctx.auth_source and ctx.auth_source != "local"
            else "/api/v1/auth/reauth"
        )
        raise ReauthRequired(
            f"re-authenticate within {settings.reauth_window_minutes} minutes before this action",
            auth_source=ctx.auth_source,
            reauth_url=hint if ctx.session_id else None,
        )
