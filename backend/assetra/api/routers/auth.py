"""Login, logout, re-authentication and OIDC redirects."""

from __future__ import annotations

import logging
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from assetra.api.deps import CurrentUser, Session, WriteSession, get_auth, get_rt
from assetra.api.routers.setup import client_ip
from assetra.api.schemas.auth import AuthSources, LoginIn, Me, ReauthIn
from assetra.core import events
from assetra.core.auth import audit, local, oidc, sessions, store
from assetra.core.auth.me import build_me, context_for_session
from assetra.core.models import AuthSource
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

Rt = Annotated[Runtime, Depends(get_rt)]
MaybeUser = Annotated[AuthContext, Depends(get_auth)]
_OIDC_COOKIE_PATH = "/api/v1/auth/oidc"
_REDIRECT: dict[int | str, dict[str, Any]] = {302: {"description": "Redirect"}}


@router.get("/sources", response_model=AuthSources, operation_id="auth_sources")
async def auth_sources(db: Session) -> dict[str, Any]:
    rows = (
        await db.scalars(select(AuthSource).where(AuthSource.enabled.is_(True)).order_by(AuthSource.name))
    ).all()
    return {
        "local_login": await store.get(db, store.LOCAL_LOGIN, "all"),
        "sources": [{"id": s.id, "name": s.name, "kind": s.kind, "preset": s.preset} for s in rows],
    }


@router.post("/login", response_model=Me, operation_id="auth_login")
async def auth_login(
    body: LoginIn, request: Request, response: Response, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    result = await local.login(
        db,
        rt.settings,
        username=body.username,
        password=body.password,
        code=body.code,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    await sessions.revoke(db, request.cookies.get(sessions.SESSION_COOKIE))  # no session fixation
    ctx = await context_for_session(db, result.principal, result.session)
    me = await build_me(db, ctx, rt.settings, rt.modules)
    await events.commit(db)
    sessions.set_cookies(response, result.session, rt.settings)
    return me


@router.post("/logout", status_code=204, response_class=Response, operation_id="auth_logout")
async def auth_logout(request: Request, ctx: MaybeUser, db: WriteSession, rt: Rt) -> Response:
    await local.logout(db, ctx, request.cookies.get(sessions.SESSION_COOKIE) if ctx.session_id else None)
    await events.commit(db)
    response = Response(status_code=204)
    sessions.clear_cookies(response, rt.settings)
    return response


@router.post("/reauth", status_code=204, response_class=Response, operation_id="auth_reauth")
async def auth_reauth(
    body: ReauthIn, request: Request, ctx: CurrentUser, db: WriteSession, rt: Rt
) -> Response:
    await local.reauthenticate(
        db, rt.settings, ctx, password=body.password, code=body.code, ip=client_ip(request)
    )
    await events.commit(db)
    return Response(status_code=204)


def _login_error(code: str) -> RedirectResponse:
    return RedirectResponse(f"/login?error={quote(code)}", status_code=302)


async def _enabled_oidc_source(db: Session | WriteSession, source_id: str) -> AuthSource | None:
    source = await db.get(AuthSource, source_id)
    if source is None or not source.enabled or source.kind != "oidc":
        return None
    return source


@router.get(
    "/oidc/{source_id}/login",
    status_code=302,
    response_class=RedirectResponse,
    responses=_REDIRECT,
    operation_id="auth_oidc_login",
)
async def auth_oidc_login(
    source_id: str,
    db: Session,
    rt: Rt,
    next: Annotated[str | None, Query(max_length=2000)] = None,
    reauth: Annotated[int, Query(ge=0, le=1)] = 0,
) -> RedirectResponse:
    source = await _enabled_oidc_source(db, source_id)
    if source is None:
        return _login_error("unknown_source")
    try:
        start = await oidc.begin_login(db, rt.settings, source, next_path=next, reauth=bool(reauth))
    except oidc.OidcError as exc:
        log.warning("OIDC login start for %s failed: %s", source_id, exc.detail)
        return _login_error(exc.code)
    response = RedirectResponse(start.authorize_url, status_code=302)
    response.set_cookie(
        oidc.STATE_COOKIE,
        start.state_cookie,
        max_age=oidc.STATE_TTL,
        path=_OIDC_COOKIE_PATH,
        secure=rt.settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get(
    "/oidc/{source_id}/callback",
    status_code=302,
    response_class=RedirectResponse,
    responses=_REDIRECT,
    operation_id="auth_oidc_callback",
)
async def auth_oidc_callback(
    source_id: str, request: Request, ctx: MaybeUser, db: WriteSession, rt: Rt
) -> RedirectResponse:
    source = await _enabled_oidc_source(db, source_id)
    if source is None:
        return _login_error("unknown_source")
    try:
        outcome = await oidc.complete_login(
            db,
            rt.settings,
            source,
            params=dict(request.query_params),
            state_cookie=request.cookies.get(oidc.STATE_COOKIE),
            current_principal_id=ctx.principal_id if ctx.session_id else None,
            ip=client_ip(request),
            user_agent=request.headers.get("user-agent"),
        )
    except oidc.OidcError as exc:
        await db.rollback()
        events.discard(db)
        log.warning("OIDC login via %s failed: %s", source_id, exc.detail)
        await audit.record(
            db,
            audit.anonymous(),
            "login_failed",
            diff={
                "auth_source": source_id,
                "reason": exc.code,
                "detail": exc.detail[:300],
                "ip": client_ip(request),
            },
        )
        await events.commit(db)
        response = _login_error(exc.code)
        response.delete_cookie(oidc.STATE_COOKIE, path=_OIDC_COOKIE_PATH)
        return response
    await sessions.revoke(db, request.cookies.get(sessions.SESSION_COOKIE))
    await events.commit(db)
    response = RedirectResponse(outcome.next_path, status_code=302)
    response.delete_cookie(oidc.STATE_COOKIE, path=_OIDC_COOKIE_PATH)
    sessions.set_cookies(response, outcome.session, rt.settings)
    return response
