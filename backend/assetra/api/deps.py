"""FastAPI dependencies shared by all routers (core and modules)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core.errors import Forbidden, NotFound, Unauthorized
from assetra.core.modules import ModuleManager
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


def get_rt(request: Request) -> Runtime:
    rt: Runtime = request.app.state.runtime
    return rt


def get_settings_dep(request: Request) -> Settings:
    return get_rt(request).settings


def get_modules(request: Request) -> ModuleManager:
    return get_rt(request).modules


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Read session. Use ``WriteSession`` for anything that mutates state."""
    async for s in get_rt(request).db.session():
        yield s


async def get_write_session(request: Request) -> AsyncIterator[AsyncSession]:
    """Serialised write session (see ``Database.write_session``). Endpoints commit via ``events.commit``."""
    async for s in get_rt(request).db.write_session():
        yield s


Session = Annotated[AsyncSession, Depends(get_session)]
WriteSession = Annotated[AsyncSession, Depends(get_write_session)]


async def get_auth(request: Request) -> AuthContext:
    """Resolve the caller once per request (session cookie or bearer token).

    Returns ``rbac.ANONYMOUS`` when no credentials were presented. Cached on ``request.state``.
    """
    cached: AuthContext | None = getattr(request.state, "auth", None)
    if cached is not None:
        return cached
    from assetra.core.auth.resolve import resolve_auth

    async with get_rt(request).db.sessionmaker() as s:
        ctx = await resolve_auth(request, s)
        await s.commit()  # last_seen / last_used bookkeeping
    request.state.auth = ctx
    return ctx


# Documentation only: credentials are resolved by ``get_auth``. Declaring them as security dependencies of
# ``get_user`` puts both schemes into the OpenAPI document (Authorize button in /api/v1/docs) and marks
# every operation that needs a logged-in caller with them as alternatives; public operations carry none.
bearer_scheme = HTTPBearer(
    scheme_name="bearerAuth",
    bearerFormat="ast_...",
    description="Personal or service-account API token (`Authorization: Bearer ast_...`)",
    auto_error=False,
)
cookie_scheme = APIKeyCookie(
    name="assetra_session",
    scheme_name="cookieAuth",
    description="Browser session cookie; unsafe methods also need the `X-XSRF-TOKEN` header",
    auto_error=False,
)


async def get_user(
    ctx: Annotated[AuthContext, Depends(get_auth)],
    _bearer: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)],
    _cookie: Annotated[str | None, Security(cookie_scheme)],
) -> AuthContext:
    if not ctx.is_authenticated:
        raise Unauthorized("authentication required")
    return ctx


CurrentUser = Annotated[AuthContext, Depends(get_user)]


def require(*perms: str) -> Callable[..., Coroutine[Any, Any, AuthContext]]:
    """Dependency: caller must hold every permission in ``perms`` (in at least some scope).

    Scope filtering of individual rows is done in the repository layer via ``AuthContext.asset_filter``.
    """

    async def dep(ctx: CurrentUser) -> AuthContext:
        missing = [p for p in perms if not ctx.has(p)]
        if missing:
            raise Forbidden(f"missing permission: {', '.join(missing)}", missing=missing)
        return ctx

    return dep


def require_any(*perms: str) -> Callable[..., Coroutine[Any, Any, AuthContext]]:
    """Dependency: caller must hold at least one permission in ``perms`` (in at least some scope)."""

    async def dep(ctx: CurrentUser) -> AuthContext:
        if not any(ctx.has(p) for p in perms):
            raise Forbidden(f"missing permission: one of {', '.join(perms)}", missing=list(perms))
        return ctx

    return dep


def module_gate(module_id: str) -> Callable[[Request], None]:
    """Router-level dependency: a disabled module's routes answer 404."""

    def dep(request: Request) -> None:
        if not get_modules(request).is_enabled(module_id):
            raise NotFound(f"module {module_id!r} is not enabled")

    return dep
