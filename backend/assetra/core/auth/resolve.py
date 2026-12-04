"""Per-request caller resolution: bearer API token or session cookie (with CSRF check)."""

from __future__ import annotations

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core.auth import sessions, store, tokens
from assetra.core.auth.grants import grants_for, restrict_grants
from assetra.core.errors import Forbidden, Unauthorized
from assetra.core.models import Principal
from assetra.core.rbac import ANONYMOUS, AuthContext, Grant

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.runtime.settings
    return settings


async def resolve_auth(request: Request, session: AsyncSession) -> AuthContext:
    """``AuthContext`` of the caller; ``ANONYMOUS`` without credentials.

    Raises ``Unauthorized`` for an invalid bearer token and ``Forbidden`` when a cookie-authenticated
    unsafe request lacks the matching ``X-XSRF-TOKEN`` header.
    """
    authorization = request.headers.get("authorization")
    if authorization:
        return await _from_token(session, authorization)
    cookie = request.cookies.get(sessions.SESSION_COOKIE)
    if not cookie:
        return ANONYMOUS
    return await _from_session(request, session, cookie)


async def _from_token(session: AsyncSession, authorization: str) -> AuthContext:
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise Unauthorized("unsupported authorization scheme; use 'Bearer ast_...'")
    found = await tokens.lookup(session, value.strip())
    if found is None:
        raise Unauthorized("invalid, expired or revoked token")
    row, owner = found
    if owner.kind == "service":
        grants = [Grant(frozenset(row.scopes))]
    else:
        grants = restrict_grants(await grants_for(session, owner.id), row.scopes)
    return AuthContext(
        principal_id=owner.id,
        display_name=owner.display_name,
        kind=owner.kind,
        source="api",
        grants=grants,
        token_id=row.id,
        auth_source=owner.idp,
        is_break_glass=owner.is_break_glass,
    )


async def _from_session(request: Request, session: AsyncSession, cookie: str) -> AuthContext:
    settings = _settings(request)
    row = await sessions.load_session(session, cookie, settings)
    if row is None:
        return ANONYMOUS
    principal = await session.get(Principal, row.principal_id)
    if principal is None or not principal.is_active:
        await session.delete(row)
        return ANONYMOUS
    if (
        row.auth_source == "local"
        and not principal.is_break_glass
        and await store.get(session, store.LOCAL_LOGIN, "all") == "break_glass_only"
    ):
        await session.delete(row)
        return ANONYMOUS
    if request.method.upper() not in SAFE_METHODS and not sessions.csrf_valid(
        row, request.headers.get(sessions.CSRF_HEADER)
    ):
        raise Forbidden("CSRF token missing or invalid; send the XSRF-TOKEN cookie value as X-XSRF-TOKEN")
    return AuthContext(
        principal_id=principal.id,
        display_name=principal.display_name,
        kind=principal.kind,
        source="ui",
        grants=await grants_for(session, principal.id),
        session_id=row.id,
        auth_source=row.auth_source,
        reauth_at=row.reauth_at,
        is_break_glass=principal.is_break_glass,
    )
