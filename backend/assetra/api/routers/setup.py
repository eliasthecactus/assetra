"""First-run setup wizard. Public until completed, then every endpoint except ``/status`` answers 410."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import func, select

from assetra.api.deps import Session, WriteSession, get_rt, require
from assetra.api.schemas.auth import (
    Me,
    SetupAdminIn,
    SetupConfig,
    SetupConfigIn,
    SetupDone,
    SetupStatus,
    SetupVerifyIn,
    TotpEnrolment,
)
from assetra.core import events
from assetra.core.auth import audit, bootstrap, passwords, sessions, store, throttle, totp
from assetra.core.auth.me import build_me, context_for_session
from assetra.core.db import uuid7
from assetra.core.errors import Conflict, Gone, TooManyRequests, Unauthorized, ValidationFailed
from assetra.core.models import Principal, RoleAssignment
from assetra.core.module_admin import apply_module_selection, module_infos
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

router = APIRouter(prefix="/setup", tags=["setup"])

Rt = Annotated[Runtime, Depends(get_rt)]
SetupAdminCtx = Annotated[AuthContext, Depends(require("admin.modules:manage"))]


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _check_token(db: WriteSession, request: Request, token: str) -> None:
    ip = client_ip(request) or "unknown"
    retry = throttle.setup_ips.retry_after(ip)
    if retry:
        raise TooManyRequests("too many invalid setup tokens; try again later", retry_after=retry)
    if not await bootstrap.check_setup_token(db, token):
        throttle.setup_ips.fail(ip)
        raise Unauthorized("invalid setup token; see the server log or run 'assetra setup-token'")


async def _stage_not_done(db: Session | WriteSession) -> str:
    stage = await bootstrap.setup_stage(db)
    if stage == "done":
        raise Gone("setup has been completed and is locked")
    return stage


@router.get("/status", response_model=SetupStatus, operation_id="setup_status")
async def setup_status(db: Session) -> dict[str, Any]:
    stage = await bootstrap.setup_stage(db)
    return {"required": stage != "done", "stage": stage}


@router.post("/admin", response_model=TotpEnrolment, operation_id="setup_create_admin")
async def setup_create_admin(
    body: SetupAdminIn, request: Request, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    stage = await _stage_not_done(db)
    if stage not in ("admin", "totp"):
        raise Conflict("the setup admin is already enrolled")
    await _check_token(db, request, body.setup_token)
    passwords.validate_policy(body.password)

    admin = await bootstrap.setup_admin(db)
    clash = await db.scalar(
        select(Principal.id).where(
            func.lower(Principal.username) == body.username, Principal.id != (admin.id if admin else "")
        )
    )
    if clash:
        raise Conflict(f"username {body.username!r} is taken")
    secret = totp.new_secret()
    if admin is None:
        admin = Principal(
            id=uuid7(), kind="user", idp="local", username=body.username, display_name=body.display_name
        )
        db.add(admin)
        db.add(RoleAssignment(principal_id=admin.id, role_key="administrator", source="setup"))
        await store.put(db, store.SETUP_ADMIN_ID, admin.id)
    admin.username = body.username
    admin.display_name = body.display_name
    admin.email = body.email
    admin.password_hash = passwords.hash_password(body.password)
    admin.totp_secret_enc = totp.encrypt_secret(rt.settings, secret, admin.id)
    admin.totp_enabled = False
    await db.flush()
    await audit.record(
        db,
        audit.actor(admin, auth_source="local"),
        "setup_admin_created",
        subject_id=admin.id,
        diff={"username": admin.username, "ip": client_ip(request)},
    )
    await events.commit(db)
    return {"otpauth_uri": totp.provisioning_uri(secret, admin.username or ""), "secret": secret}


@router.post("/admin/verify", response_model=Me, operation_id="setup_verify_admin")
async def setup_verify_admin(
    body: SetupVerifyIn, request: Request, response: Response, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    stage = await _stage_not_done(db)
    if stage != "totp":
        raise Conflict(
            "create the setup admin first" if stage == "admin" else "the setup admin is already verified"
        )
    await _check_token(db, request, body.setup_token)
    admin = await bootstrap.setup_admin(db)
    if admin is None or not admin.totp_secret_enc:
        raise Conflict("create the setup admin first")
    secret = totp.decrypt_secret(rt.settings, admin.totp_secret_enc, admin.id)
    if not await totp.verify(db, admin, secret, body.code):
        raise ValidationFailed("invalid code", errors=[{"field": "code", "message": "code does not match"}])
    admin.totp_enabled = True
    await bootstrap.clear_setup_token(db)
    issued = await sessions.create_session(
        db,
        admin,
        auth_source="local",
        settings=rt.settings,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    actor = audit.actor(admin, auth_source="local")
    await audit.record(
        db, actor, "setup_admin_verified", subject_id=admin.id, diff={"ip": client_ip(request)}
    )
    await audit.record(
        db, actor, "login", subject_id=admin.id, diff={"ip": client_ip(request), "auth_source": "local"}
    )
    ctx = await context_for_session(db, admin, issued)
    me = await build_me(db, ctx, rt.settings, rt.modules)
    await events.commit(db)
    sessions.set_cookies(response, issued, rt.settings)
    return me


async def _config(db: Session | WriteSession, rt: Runtime) -> dict[str, Any]:
    return {"base_url": await store.base_url(db, rt.settings), "modules": module_infos(rt)}


@router.get("/config", response_model=SetupConfig, operation_id="setup_get_config")
async def setup_get_config(ctx: SetupAdminCtx, db: Session, rt: Rt) -> dict[str, Any]:
    await _stage_not_done(db)
    return await _config(db, rt)


@router.put("/config", response_model=SetupConfig, operation_id="setup_put_config")
async def setup_put_config(
    body: SetupConfigIn, ctx: SetupAdminCtx, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    await _stage_not_done(db)
    old = await store.base_url(db, rt.settings)
    await store.put(db, store.BASE_URL, body.base_url)
    if old != body.base_url:
        await audit.record(
            db,
            ctx,
            "updated",
            entity_type="setting",
            subject_id=store.BASE_URL,
            diff={"base_url": {"old": old, "new": body.base_url}},
        )
    await events.commit(db)
    await apply_module_selection(rt, db, ctx, set(body.enabled_modules))
    return await _config(db, rt)


@router.post("/complete", response_model=SetupDone, operation_id="setup_complete")
async def setup_complete(ctx: SetupAdminCtx, db: WriteSession) -> dict[str, Any]:
    stage = await _stage_not_done(db)
    if stage != "configure":
        raise Conflict("enrol and verify the setup admin first")
    await store.put(db, store.SETUP_COMPLETED, True)
    await bootstrap.clear_setup_token(db)
    await audit.record(
        db, ctx, "setup_completed", entity_type="setting", subject_id=store.SETUP_COMPLETED, severity="high"
    )
    await events.commit(db)
    return {"stage": "done"}
