"""Administration: instance settings, auth sources, roles, users and role assignments, service accounts,
modules and the audit log.

Every mutation writes a history event in the same transaction. Sensitive actions (login policy, auth
sources, role and role-assignment changes, user flags, MFA reset) require a re-authentication within the
last ``ASSETRA_REAUTH_WINDOW_MINUTES``. Nobody can grant rights they do not hold themselves.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
from collections.abc import AsyncIterator, Iterable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import Session, WriteSession, get_rt, require
from assetra.api.idempotency import Idem, finish
from assetra.api.routers.tokens import token_out
from assetra.api.schemas.auth import (
    AdminModule,
    AdminModuleList,
    AdminSettings,
    AdminSettingsPatch,
    AuditVerify,
    AuthSourceAdmin,
    AuthSourceAdminList,
    AuthSourceCreate,
    AuthSourcePatch,
    AuthSourceTest,
    RoleAssignmentCreate,
    RoleAssignmentList,
    RoleAssignmentOut,
    RoleCreate,
    RoleList,
    RoleOut,
    RolePatch,
    ServiceAccountCreate,
    ServiceAccountList,
    TokenCreate,
    TokenCreated,
    TokenList,
    TotpEnrolment,
    UserAdmin,
    UserPatch,
)
from assetra.api.schemas.common import ChangeEvent as ChangeEventOut
from assetra.api.schemas.common import Page, PrincipalRef
from assetra.api.schemas.common import Scope as ScopeIn
from assetra.core import events, history
from assetra.core.auth import audit, oidc, sessions, store, tokens, totp
from assetra.core.auth.reauth import require_recent_auth
from assetra.core.db import utcnow
from assetra.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from assetra.core.models import (
    ApiToken,
    Asset,
    AssetType,
    AuthSource,
    ChangeEvent,
    GroupMembership,
    OrgUnit,
    Principal,
    Role,
    RoleAssignment,
    UserSession,
)
from assetra.core.module_admin import module_infos, set_module_enabled
from assetra.core.rbac import ADMIN_WILDCARD, CORE_PERMISSIONS, AuthContext, Scope
from assetra.core.runtime import Runtime

router = APIRouter(prefix="/admin", tags=["admin"])

Rt = Annotated[Runtime, Depends(get_rt)]
AuthAdmin = Annotated[AuthContext, Depends(require("admin.auth:manage"))]
RolesAdmin = Annotated[AuthContext, Depends(require("admin.roles:manage"))]
UsersAdmin = Annotated[AuthContext, Depends(require("admin.users:manage"))]
ModulesAdmin = Annotated[AuthContext, Depends(require("admin.modules:manage"))]
AuditReader = Annotated[AuthContext, Depends(require("audit:read"))]
AuditExporter = Annotated[AuthContext, Depends(require("audit:export"))]
Limit = Annotated[int, Query(ge=1, le=500)]

ENTRA_ISSUER = re.compile(r"^https://login\.microsoftonline\.com/[A-Za-z0-9.-]+/v2\.0/?$")
ADMIN_ROLE = "administrator"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _encode_offset(offset: int) -> str:
    return base64.urlsafe_b64encode(f"o:{offset}".encode()).decode().rstrip("=")


def _decode_offset(cursor: str | None) -> int:
    if not cursor:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
        kind, _, value = raw.partition(":")
        if kind != "o" or int(value) < 0:
            raise ValueError(cursor)
        return int(value)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationFailed("invalid cursor", errors=[{"field": "cursor", "message": "invalid"}]) from exc


def _catalog(rt: Runtime) -> dict[str, str]:
    return rt.modules.all_permissions(CORE_PERMISSIONS)


def _check_grantable(ctx: AuthContext, permissions: Iterable[str]) -> None:
    """No privilege escalation: the caller must hold every permission they hand out."""
    missing = sorted({p for p in permissions if not ctx.has(p)})
    if missing:
        raise Forbidden(
            f"you cannot grant permissions you do not hold: {', '.join(missing)}",
            missing=missing,
        )


def _validate_permissions(perms: list[str], catalog: dict[str, str], field: str = "permissions") -> list[str]:
    """Known permission strings, ``*`` or ``<prefix>.*`` wildcards covering at least one known permission."""
    cleaned = sorted({p.strip() for p in perms if p.strip()})
    errors = []
    for p in cleaned:
        if p == ADMIN_WILDCARD or p in catalog:
            continue
        if p.endswith(".*") and any(k.startswith(p[:-1]) for k in catalog):
            continue
        errors.append({"field": field, "message": f"unknown permission {p!r}"})
    if errors:
        raise ValidationFailed("unknown permissions", errors=errors)
    return cleaned


async def _validate_scope(db: AsyncSession, scope: ScopeIn | None, field: str = "scope") -> None:
    """Scope references must exist (types, org units, location assets); tag names are free."""
    if scope is None:
        return
    errors: list[dict[str, Any]] = []
    if scope.types:
        known = set((await db.scalars(select(AssetType.key).where(AssetType.key.in_(scope.types)))).all())
        errors += [
            {"field": f"{field}.types", "message": f"unknown type {t!r}"}
            for t in scope.types
            if t not in known
        ]
    if scope.org_units:
        known = set((await db.scalars(select(OrgUnit.id).where(OrgUnit.id.in_(scope.org_units)))).all())
        errors += [
            {"field": f"{field}.org_units", "message": f"unknown org unit {o!r}"}
            for o in scope.org_units
            if o not in known
        ]
    if scope.locations:
        known = set((await db.scalars(select(Asset.id).where(Asset.id.in_(scope.locations)))).all())
        errors += [
            {"field": f"{field}.locations", "message": f"unknown location {loc!r}"}
            for loc in scope.locations
            if loc not in known
        ]
    if errors:
        raise ValidationFailed("invalid scope", errors=errors)


def _scope_from_model(model: Any) -> Scope | None:
    return Scope.from_json(model.model_dump()) if model is not None else None


def _assignment_out(ra: RoleAssignment, role: Role) -> dict[str, Any]:
    scope = Scope.from_json(ra.scope)
    return {
        "id": ra.id,
        "role_key": role.key,
        "role_name": role.name,
        "scope": scope.to_json() if scope else None,
        "source": ra.source,
    }


def _principal_ref(p: Principal) -> dict[str, Any]:
    return {"id": p.id, "display_name": p.display_name, "email": p.email, "kind": p.kind}


async def _roles_by_principal(db: AsyncSession, principal_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    """Effective assignments (direct plus via groups) for several principals in two queries."""
    if not principal_ids:
        return {}
    memberships = (
        await db.execute(
            select(GroupMembership.member_id, GroupMembership.group_id).where(
                GroupMembership.member_id.in_(principal_ids)
            )
        )
    ).all()
    groups_of: dict[str, list[str]] = {}
    for member, group in memberships:
        groups_of.setdefault(member, []).append(group)
    holders = set(principal_ids) | {g for gs in groups_of.values() for g in gs}
    rows = (
        await db.execute(
            select(RoleAssignment, Role)
            .join(Role, Role.key == RoleAssignment.role_key)
            .where(RoleAssignment.principal_id.in_(holders))
            .order_by(RoleAssignment.created_at, RoleAssignment.id)
        )
    ).all()
    by_holder: dict[str, list[dict[str, Any]]] = {}
    for ra, role in rows:
        by_holder.setdefault(ra.principal_id, []).append(_assignment_out(ra, role))
    return {
        pid: by_holder.get(pid, []) + [a for g in groups_of.get(pid, []) for a in by_holder.get(g, [])]
        for pid in principal_ids
    }


def _user_out(p: Principal, roles: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        **_principal_ref(p),
        "username": p.username,
        "idp": p.idp,
        "is_active": p.is_active,
        "is_break_glass": p.is_break_glass,
        "totp_enabled": p.totp_enabled,
        "last_login_at": p.last_login_at,
        "created_at": p.created_at,
        "roles": roles,
    }


async def _get_principal(db: AsyncSession, principal_id: str, kind: str | None = None) -> Principal:
    p = await db.get(Principal, principal_id)
    if p is None or (kind is not None and p.kind != kind):
        raise NotFound(f"{kind or 'principal'} {principal_id!r} not found")
    return p


async def _active_break_glass_ids(db: AsyncSession) -> set[str]:
    return set(
        (
            await db.scalars(
                select(Principal.id).where(
                    Principal.is_break_glass.is_(True),
                    Principal.is_active.is_(True),
                    Principal.idp == "local",
                    Principal.kind == "user",
                    Principal.password_hash.is_not(None),
                    Principal.totp_secret_enc.is_not(None),
                )
            )
        ).all()
    )


async def _admin_holders(db: AsyncSession) -> list[tuple[str, str]]:
    """(assignment id, principal id) of unscoped administrator assignments of active principals."""
    rows = (
        await db.execute(
            select(RoleAssignment.id, RoleAssignment.principal_id, RoleAssignment.scope)
            .join(Principal, Principal.id == RoleAssignment.principal_id)
            .where(RoleAssignment.role_key == ADMIN_ROLE, Principal.is_active.is_(True))
        )
    ).all()
    return [(rid, pid) for rid, pid, scope in rows if Scope.from_json(scope) is None]


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=AdminSettings, operation_id="admin_settings_get")
async def admin_settings_get(ctx: AuthAdmin, db: Session, rt: Rt) -> dict[str, Any]:
    return (await store.auth_settings(db, rt.settings)).as_dict()


@router.patch("/settings", response_model=AdminSettings, operation_id="admin_settings_update")
async def admin_settings_update(
    body: AdminSettingsPatch, ctx: AuthAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    current = (await store.auth_settings(db, rt.settings)).as_dict()
    keys = {
        "base_url": store.BASE_URL,
        "local_login": store.LOCAL_LOGIN,
        "session_idle_minutes": store.SESSION_IDLE,
        "session_absolute_hours": store.SESSION_ABSOLUTE,
    }
    wanted = body.model_dump(exclude_unset=True, exclude_none=True)
    changed = {k: v for k, v in wanted.items() if current.get(k) != v}
    if "local_login" in changed:
        require_recent_auth(ctx, rt.settings)
        if changed["local_login"] == "break_glass_only" and not await _active_break_glass_ids(db):
            raise Conflict(
                "mark an active local account with TOTP as break-glass before restricting local login",
                missing=["break_glass_account"],
            )
    idle = changed.get("session_idle_minutes", current["session_idle_minutes"])
    absolute = changed.get("session_absolute_hours", current["session_absolute_hours"])
    if idle > absolute * 60:
        raise ValidationFailed(
            "idle timeout cannot exceed the absolute session lifetime",
            errors=[{"field": "session_idle_minutes", "message": "longer than session_absolute_hours"}],
        )
    for name, value in changed.items():
        await store.put(db, keys[name], value)
        await history.record(
            db,
            ctx,
            entity_type="setting",
            entity_id=keys[name],
            action="updated",
            diff={name: {"old": current.get(name), "new": value}},
            severity="high" if name == "local_login" else "info",
        )
    if changed:
        events.stage(
            db,
            events.DomainEvent(
                name="setting.updated",
                payload={"keys": sorted(changed)},
                actor_id=ctx.principal_id,
                source=ctx.source,
            ),
        )
    await events.commit(db)
    return (await store.auth_settings(db, rt.settings)).as_dict()


# ---------------------------------------------------------------------------
# Auth sources
# ---------------------------------------------------------------------------


def _source_out(src: AuthSource, base_url: str) -> dict[str, Any]:
    cfg = src.config or {}
    preset = oidc.PRESETS.get(src.preset, oidc.PRESETS["generic"])
    return {
        "id": src.id,
        "kind": src.kind,
        "name": src.name,
        "preset": src.preset,
        "enabled": src.enabled,
        "issuer": str(cfg.get("issuer", "")),
        "client_id": str(cfg.get("client_id", "")),
        "has_client_secret": bool(src.secret_enc),
        "scopes": list(cfg.get("scopes") or preset["scopes"]),
        "groups_claim": str(cfg.get("groups_claim") or preset["groups_claim"]),
        "role_mapping": [{**r, "scope": r.get("scope")} for r in (src.role_mapping or [])],
        "jit_provisioning": src.jit_provisioning,
        "redirect_uri": oidc.redirect_uri(base_url, src.id),
    }


def _source_snapshot(src: AuthSource) -> dict[str, Any]:
    """Audit view of a source: configuration without the secret."""
    return {
        "name": src.name,
        "preset": src.preset,
        "enabled": src.enabled,
        "config": dict(src.config or {}),
        "has_client_secret": bool(src.secret_enc),
        "role_mapping": list(src.role_mapping or []),
        "jit_provisioning": src.jit_provisioning,
    }


async def _validate_source(db: AsyncSession, preset: str, issuer: str, role_mapping: list[Any]) -> None:
    errors: list[dict[str, Any]] = []
    if preset == "entra" and not ENTRA_ISSUER.match(issuer):
        errors.append(
            {
                "field": "issuer",
                "message": "Entra ID issuer is https://login.microsoftonline.com/<tenant>/v2.0",
            }
        )
    keys = {r.role_key for r in role_mapping}
    if keys:
        known = set((await db.scalars(select(Role.key).where(Role.key.in_(keys)))).all())
        errors += [
            {"field": f"role_mapping.{i}.role_key", "message": f"unknown role {r.role_key!r}"}
            for i, r in enumerate(role_mapping)
            if r.role_key not in known
        ]
    for i, r in enumerate(role_mapping):
        try:
            await _validate_scope(db, r.scope, field=f"role_mapping.{i}.scope")
        except ValidationFailed as exc:
            errors += exc.errors or []
    if errors:
        raise ValidationFailed("invalid auth source", errors=errors)


async def _check_mapping_grantable(db: AsyncSession, ctx: AuthContext, role_mapping: list[Any]) -> None:
    keys = {r.role_key for r in role_mapping}
    if not keys:
        return
    roles = (await db.scalars(select(Role).where(Role.key.in_(keys)))).all()
    _check_grantable(ctx, [p for role in roles for p in role.permissions or []])


def _mapping_json(role_mapping: list[Any]) -> list[dict[str, Any]]:
    out = []
    for r in role_mapping:
        scope = _scope_from_model(r.scope)
        out.append(
            {
                "claim": r.claim,
                "value": r.value,
                "role_key": r.role_key,
                "scope": scope.to_json() if scope else None,
            }
        )
    return out


async def _get_source(db: AsyncSession, source_id: str) -> AuthSource:
    src = await db.get(AuthSource, source_id)
    if src is None:
        raise NotFound(f"auth source {source_id!r} not found")
    return src


async def _end_source_sessions(db: AsyncSession, source_id: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.auth_source == source_id))


@router.get("/auth-sources", response_model=AuthSourceAdminList, operation_id="admin_auth_sources_list")
async def admin_auth_sources_list(ctx: AuthAdmin, db: Session, rt: Rt) -> dict[str, Any]:
    base = await store.base_url(db, rt.settings)
    rows = (await db.scalars(select(AuthSource).order_by(AuthSource.name, AuthSource.id))).all()
    return {"items": [_source_out(s, base) for s in rows]}


@router.post(
    "/auth-sources", response_model=AuthSourceAdmin, status_code=201, operation_id="admin_auth_sources_create"
)
async def admin_auth_sources_create(
    body: AuthSourceCreate, ctx: AuthAdmin, db: WriteSession, rt: Rt, idem: Idem
) -> Any:
    require_recent_auth(ctx, rt.settings)
    if idem and (replay := await idem.replay(db)):
        return replay
    if await db.get(AuthSource, body.id) is not None:
        raise Conflict(f"auth source {body.id!r} exists")
    await _validate_source(db, body.preset, body.issuer, body.role_mapping)
    await _check_mapping_grantable(db, ctx, body.role_mapping)
    preset = oidc.PRESETS[body.preset]
    src = AuthSource(
        id=body.id,
        kind=body.kind,
        name=body.name,
        preset=body.preset,
        enabled=body.enabled,
        config={
            "issuer": body.issuer.rstrip("/") if body.preset != "entra" else body.issuer,
            "client_id": body.client_id,
            "scopes": body.scopes or list(preset["scopes"]),
            "groups_claim": body.groups_claim or preset["groups_claim"],
        },
        secret_enc=oidc.encrypt_client_secret(rt.settings, body.id, body.client_secret)
        if body.client_secret
        else None,
        role_mapping=_mapping_json(body.role_mapping),
        jit_provisioning=body.jit_provisioning,
    )
    db.add(src)
    await db.flush()
    await audit.record(
        db,
        ctx,
        "created",
        entity_type="auth_source",
        subject_id=src.id,
        diff=_source_snapshot(src),
        severity="high",
    )

    out = AuthSourceAdmin(**_source_out(src, await store.base_url(db, rt.settings))).model_dump(mode="json")
    return await finish(db, idem, out, status=201)


@router.get(
    "/auth-sources/{source_id}", response_model=AuthSourceAdmin, operation_id="admin_auth_sources_get"
)
async def admin_auth_sources_get(source_id: str, ctx: AuthAdmin, db: Session, rt: Rt) -> dict[str, Any]:
    return _source_out(await _get_source(db, source_id), await store.base_url(db, rt.settings))


@router.patch(
    "/auth-sources/{source_id}", response_model=AuthSourceAdmin, operation_id="admin_auth_sources_update"
)
async def admin_auth_sources_update(
    source_id: str, body: AuthSourcePatch, ctx: AuthAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    require_recent_auth(ctx, rt.settings)
    src = await _get_source(db, source_id)
    before = _source_snapshot(src)
    data = body.model_dump(exclude_unset=True)
    cfg = dict(src.config or {})
    preset = data.get("preset") or src.preset
    issuer = data.get("issuer") or cfg.get("issuer", "")
    mapping = body.role_mapping if body.role_mapping is not None else None
    await _validate_source(db, preset, issuer, mapping or [])
    if mapping is not None:
        await _check_mapping_grantable(db, ctx, mapping)
        src.role_mapping = _mapping_json(mapping)
    for name in ("name", "enabled", "jit_provisioning"):
        if data.get(name) is not None:
            setattr(src, name, data[name])
    if data.get("preset") is not None:
        src.preset = data["preset"]
    if data.get("issuer") is not None:
        cfg["issuer"] = issuer.rstrip("/") if preset != "entra" else issuer
    if data.get("client_id") is not None:
        cfg["client_id"] = data["client_id"]
    if data.get("scopes") is not None:
        cfg["scopes"] = [s for s in data["scopes"] if s] or list(oidc.PRESETS[preset]["scopes"])
    if data.get("groups_claim") is not None:
        cfg["groups_claim"] = data["groups_claim"] or oidc.PRESETS[preset]["groups_claim"]
    src.config = cfg
    if "client_secret" in data and data["client_secret"] is not None:
        secret = data["client_secret"]
        src.secret_enc = oidc.encrypt_client_secret(rt.settings, src.id, secret) if secret else None
    after = _source_snapshot(src)
    diff = history.diff_dicts(before, after)
    if data.get("client_secret"):
        diff["client_secret"] = {"old": "***", "new": "*** (changed)"}
    if diff:
        if before["enabled"] and not src.enabled:
            await _end_source_sessions(db, src.id)
        oidc.cache.clear()
        await audit.record(
            db, ctx, "updated", entity_type="auth_source", subject_id=src.id, diff=diff, severity="high"
        )
        await events.commit(db)
    return _source_out(src, await store.base_url(db, rt.settings))


@router.delete(
    "/auth-sources/{source_id}",
    status_code=204,
    response_class=Response,
    operation_id="admin_auth_sources_delete",
)
async def admin_auth_sources_delete(source_id: str, ctx: AuthAdmin, db: WriteSession, rt: Rt) -> Response:
    require_recent_auth(ctx, rt.settings)
    src = await _get_source(db, source_id)
    snapshot = _source_snapshot(src)
    await _end_source_sessions(db, src.id)
    await db.execute(delete(RoleAssignment).where(RoleAssignment.source == f"idp:{src.id}"))
    await db.delete(src)
    oidc.cache.clear()
    await audit.record(
        db, ctx, "deleted", entity_type="auth_source", subject_id=source_id, diff=snapshot, severity="high"
    )
    await events.commit(db)
    return Response(status_code=204)


@router.post(
    "/auth-sources/{source_id}/test", response_model=AuthSourceTest, operation_id="admin_auth_sources_test"
)
async def admin_auth_sources_test(source_id: str, ctx: AuthAdmin, db: Session, rt: Rt) -> dict[str, Any]:
    return await oidc.check_source(await _get_source(db, source_id), rt.settings)


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


def _role_out(role: Role) -> dict[str, Any]:
    return {
        "key": role.key,
        "name": role.name,
        "description": role.description,
        "permissions": list(role.permissions or []),
        "builtin": role.builtin,
    }


async def _custom_role(db: AsyncSession, key: str) -> Role:
    role = await db.get(Role, key)
    if role is None:
        raise NotFound(f"role {key!r} not found")
    if role.builtin:
        raise Conflict(f"built-in role {key!r} is read-only; create a custom role instead")
    return role


@router.get("/roles", response_model=RoleList, operation_id="admin_roles_list")
async def admin_roles_list(ctx: RolesAdmin, db: Session) -> dict[str, Any]:
    rows = (await db.scalars(select(Role).order_by(Role.builtin.desc(), Role.name))).all()
    return {"items": [_role_out(r) for r in rows]}


@router.post("/roles", response_model=RoleOut, status_code=201, operation_id="admin_roles_create")
async def admin_roles_create(body: RoleCreate, ctx: RolesAdmin, db: WriteSession, rt: Rt, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    if await db.get(Role, body.key) is not None:
        raise Conflict(f"role {body.key!r} exists")
    perms = _validate_permissions(body.permissions, _catalog(rt))
    _check_grantable(ctx, perms)
    role = Role(key=body.key, name=body.name, description=body.description, permissions=perms, builtin=False)
    db.add(role)
    await db.flush()
    await audit.record(
        db, ctx, "created", entity_type="role", subject_id=role.key, diff=_role_out(role), severity="high"
    )

    return await finish(db, idem, RoleOut(**_role_out(role)).model_dump(mode="json"), status=201)


@router.patch("/roles/{key}", response_model=RoleOut, operation_id="admin_roles_update")
async def admin_roles_update(
    key: str, body: RolePatch, ctx: RolesAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    require_recent_auth(ctx, rt.settings)
    role = await _custom_role(db, key)
    before = _role_out(role)
    if body.name is not None:
        role.name = body.name
    if body.description is not None:
        role.description = body.description
    if body.permissions is not None:
        perms = _validate_permissions(body.permissions, _catalog(rt))
        _check_grantable(ctx, set(perms) - set(role.permissions or []))
        role.permissions = perms
    diff = history.diff_dicts(before, _role_out(role))
    if diff:
        await audit.record(db, ctx, "updated", entity_type="role", subject_id=key, diff=diff, severity="high")
        await events.commit(db)
    return _role_out(role)


@router.delete("/roles/{key}", status_code=204, response_class=Response, operation_id="admin_roles_delete")
async def admin_roles_delete(key: str, ctx: RolesAdmin, db: WriteSession, rt: Rt) -> Response:
    require_recent_auth(ctx, rt.settings)
    role = await _custom_role(db, key)
    in_use = await db.scalar(
        select(func.count()).select_from(RoleAssignment).where(RoleAssignment.role_key == key)
    )
    mapped = [
        s.id
        for s in (await db.scalars(select(AuthSource))).all()
        if any(r.get("role_key") == key for r in s.role_mapping or [])
    ]
    if in_use or mapped:
        raise Conflict(
            f"role {key!r} is in use ({in_use or 0} assignments, "
            f"mapped by {', '.join(mapped) or 'no auth source'})",
            assignments=in_use or 0,
            auth_sources=mapped,
        )
    snapshot = _role_out(role)
    await db.delete(role)
    await audit.record(db, ctx, "deleted", entity_type="role", subject_id=key, diff=snapshot, severity="high")
    await events.commit(db)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Users and role assignments
# ---------------------------------------------------------------------------


@router.get("/users", response_model=Page[UserAdmin], operation_id="admin_users_list")
async def admin_users_list(
    ctx: UsersAdmin,
    db: Session,
    q: Annotated[str | None, Query(max_length=200)] = None,
    kind: Literal["user", "group", "service"] | None = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    conds: list[ColumnElement[bool]] = []
    if kind:
        conds.append(Principal.kind == kind)
    if q:
        pattern = f"%{q.strip().lower()}%"
        conds.append(
            or_(
                func.lower(Principal.display_name).like(pattern),
                func.lower(func.coalesce(Principal.email, "")).like(pattern),
                func.lower(func.coalesce(Principal.username, "")).like(pattern),
            )
        )
    offset = _decode_offset(cursor)
    total = await db.scalar(select(func.count()).select_from(Principal).where(*conds)) or 0
    rows = (
        await db.scalars(
            select(Principal)
            .where(*conds)
            .order_by(func.lower(Principal.display_name), Principal.id)
            .offset(offset)
            .limit(limit)
        )
    ).all()
    roles = await _roles_by_principal(db, [p.id for p in rows])
    nxt = offset + len(rows)
    return {
        "items": [_user_out(p, roles.get(p.id, [])) for p in rows],
        "next_cursor": _encode_offset(nxt) if nxt < total else None,
        "total": total,
    }


@router.patch("/users/{principal_id}", response_model=UserAdmin, operation_id="admin_users_update")
async def admin_users_update(
    principal_id: str, body: UserPatch, ctx: UsersAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    require_recent_auth(ctx, rt.settings)
    p = await _get_principal(db, principal_id)
    diff: dict[str, Any] = {}
    policy = await store.get(db, store.LOCAL_LOGIN, "all")
    if body.is_break_glass is not None and body.is_break_glass != p.is_break_glass:
        if body.is_break_glass and not (p.kind == "user" and p.idp == "local" and p.password_hash):
            raise ValidationFailed(
                "only local accounts with a password can be break-glass accounts",
                errors=[{"field": "is_break_glass", "message": "not a local account"}],
            )
        diff["is_break_glass"] = {"old": p.is_break_glass, "new": body.is_break_glass}
    if body.is_active is not None and body.is_active != p.is_active:
        if not body.is_active and p.id == ctx.principal_id:
            raise Conflict("you cannot deactivate your own account")
        diff["is_active"] = {"old": p.is_active, "new": body.is_active}
    if not diff:
        return _user_out(p, (await _roles_by_principal(db, [p.id]))[p.id])
    losing_break_glass = p.is_break_glass and (
        diff.get("is_break_glass", {}).get("new") is False or diff.get("is_active", {}).get("new") is False
    )
    if losing_break_glass and policy == "break_glass_only" and (await _active_break_glass_ids(db)) <= {p.id}:
        raise Conflict("local login is break-glass only; keep at least one active break-glass account")
    if diff.get("is_active", {}).get("new") is False and ADMIN_ROLE in {
        a["role_key"] for a in (await _roles_by_principal(db, [p.id]))[p.id] if a["scope"] is None
    }:
        if {pid for _, pid in await _admin_holders(db)} <= {p.id}:
            raise Conflict("this is the last active administrator")
    if body.is_break_glass is not None:
        p.is_break_glass = body.is_break_glass
    if body.is_active is not None:
        p.is_active = body.is_active
        if not body.is_active:
            await sessions.revoke_all(db, p.id)
    await audit.record(
        db, ctx, "updated", entity_type="principal", subject_id=p.id, diff=diff, severity="high"
    )
    await events.commit(db)
    return _user_out(p, (await _roles_by_principal(db, [p.id]))[p.id])


@router.post(
    "/users/{principal_id}/reset-mfa", response_model=TotpEnrolment, operation_id="admin_users_reset_mfa"
)
async def admin_users_reset_mfa(
    principal_id: str, ctx: UsersAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    require_recent_auth(ctx, rt.settings)
    p = await _get_principal(db, principal_id)
    if p.kind != "user" or p.idp != "local":
        raise ValidationFailed("MFA reset applies to local accounts only; OIDC users use their IdP's MFA")
    secret = totp.new_secret()
    p.totp_secret_enc = totp.encrypt_secret(rt.settings, secret, p.id)
    p.totp_enabled = False
    p.failed_logins = 0
    p.locked_until = None
    await db.execute(
        delete(UserSession).where(UserSession.principal_id == p.id, UserSession.id != (ctx.session_id or ""))
    )
    await audit.record(
        db,
        ctx,
        "mfa_reset",
        entity_type="principal",
        subject_id=p.id,
        diff={"username": p.username, "totp_enabled": {"old": True, "new": False}},
        severity="high",
    )
    await events.commit(db)
    return {"otpauth_uri": totp.provisioning_uri(secret, p.username or p.id), "secret": secret}


@router.get(
    "/users/{principal_id}/roles", response_model=RoleAssignmentList, operation_id="admin_users_roles_list"
)
async def admin_users_roles_list(principal_id: str, ctx: UsersAdmin, db: Session) -> dict[str, Any]:
    await _get_principal(db, principal_id)
    rows = (
        await db.execute(
            select(RoleAssignment, Role)
            .join(Role, Role.key == RoleAssignment.role_key)
            .where(RoleAssignment.principal_id == principal_id)
            .order_by(RoleAssignment.created_at, RoleAssignment.id)
        )
    ).all()
    return {"items": [_assignment_out(ra, role) for ra, role in rows]}


@router.post(
    "/users/{principal_id}/roles",
    response_model=RoleAssignmentOut,
    status_code=201,
    operation_id="admin_users_roles_assign",
)
async def admin_users_roles_assign(
    principal_id: str, body: RoleAssignmentCreate, ctx: UsersAdmin, db: WriteSession, rt: Rt, idem: Idem
) -> Any:
    require_recent_auth(ctx, rt.settings)
    if idem and (replay := await idem.replay(db)):
        return replay
    p = await _get_principal(db, principal_id)
    if p.kind == "service":
        raise ValidationFailed("service accounts get their rights from token scopes, not from roles")
    role = await db.get(Role, body.role_key)
    if role is None:
        raise ValidationFailed(
            f"unknown role {body.role_key!r}", errors=[{"field": "role_key", "message": "unknown role"}]
        )
    _check_grantable(ctx, role.permissions or [])
    scope = _scope_from_model(body.scope)
    await _validate_scope(db, body.scope)
    scope_json = scope.to_json() if scope else None
    existing = (
        await db.scalars(
            select(RoleAssignment).where(
                RoleAssignment.principal_id == p.id,
                RoleAssignment.role_key == role.key,
                RoleAssignment.source == "manual",
            )
        )
    ).all()
    if any((Scope.from_json(ra.scope) == scope) for ra in existing):
        raise Conflict(f"{p.display_name} already has role {role.key!r} with this scope")
    ra = RoleAssignment(principal_id=p.id, role_key=role.key, scope=scope_json, source="manual")
    db.add(ra)
    await db.flush()
    await audit.record(
        db,
        ctx,
        "created",
        entity_type="role_assignment",
        subject_id=ra.id,
        diff={"principal_id": p.id, "principal": p.display_name, "role_key": role.key, "scope": scope_json},
        severity="high",
    )

    out = RoleAssignmentOut(**_assignment_out(ra, role)).model_dump(mode="json")
    return await finish(db, idem, out, status=201)


@router.delete(
    "/role-assignments/{assignment_id}",
    status_code=204,
    response_class=Response,
    operation_id="admin_role_assignments_delete",
)
async def admin_role_assignments_delete(
    assignment_id: str, ctx: UsersAdmin, db: WriteSession, rt: Rt
) -> Response:
    require_recent_auth(ctx, rt.settings)
    ra = await db.get(RoleAssignment, assignment_id)
    if ra is None:
        raise NotFound(f"role assignment {assignment_id!r} not found")
    if ra.source.startswith("idp:"):
        raise Conflict(
            f"assignment is managed by auth source {ra.source[4:]!r}; "
            "change its role mapping or deactivate the user"
        )
    if ra.role_key == ADMIN_ROLE and Scope.from_json(ra.scope) is None:
        others = [rid for rid, _ in await _admin_holders(db) if rid != ra.id]
        if not others:
            raise Conflict("this is the last administrator assignment")
    role = await db.get(Role, ra.role_key)
    _check_grantable(ctx, role.permissions if role else [])
    snapshot = {
        "principal_id": ra.principal_id,
        "role_key": ra.role_key,
        "scope": ra.scope,
        "source": ra.source,
    }
    await db.delete(ra)
    await audit.record(
        db,
        ctx,
        "deleted",
        entity_type="role_assignment",
        subject_id=assignment_id,
        diff=snapshot,
        severity="high",
    )
    await events.commit(db)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Service accounts
# ---------------------------------------------------------------------------


@router.get(
    "/service-accounts", response_model=ServiceAccountList, operation_id="admin_service_accounts_list"
)
async def admin_service_accounts_list(ctx: UsersAdmin, db: Session) -> dict[str, Any]:
    rows = (
        await db.scalars(
            select(Principal).where(Principal.kind == "service").order_by(Principal.display_name)
        )
    ).all()
    return {"items": [_principal_ref(p) for p in rows]}


@router.post(
    "/service-accounts",
    response_model=PrincipalRef,
    status_code=201,
    operation_id="admin_service_accounts_create",
)
async def admin_service_accounts_create(
    body: ServiceAccountCreate, ctx: UsersAdmin, db: WriteSession, idem: Idem
) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    p = Principal(kind="service", idp="local", display_name=body.display_name.strip())
    db.add(p)
    await db.flush()
    await audit.record(
        db,
        ctx,
        "created",
        entity_type="principal",
        subject_id=p.id,
        diff={"kind": "service", "name": p.display_name},
    )

    return await finish(db, idem, PrincipalRef(**_principal_ref(p)).model_dump(mode="json"), status=201)


@router.get(
    "/service-accounts/{principal_id}/tokens",
    response_model=TokenList,
    operation_id="admin_service_tokens_list",
)
async def admin_service_tokens_list(principal_id: str, ctx: UsersAdmin, db: Session) -> dict[str, Any]:
    await _get_principal(db, principal_id, "service")
    return {"items": [token_out(t) for t in await tokens.list_for(db, principal_id)]}


@router.post(
    "/service-accounts/{principal_id}/tokens",
    response_model=TokenCreated,
    status_code=201,
    operation_id="admin_service_tokens_create",
)
async def admin_service_tokens_create(
    principal_id: str, body: TokenCreate, ctx: UsersAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    p = await _get_principal(db, principal_id, "service")
    scopes = tokens.validate_scopes(body.scopes, _catalog(rt))
    _check_grantable(ctx, scopes)
    issued = await tokens.issue(db, p, name=body.name, scopes=scopes, expires_in_days=body.expires_in_days)
    await audit.record(
        db,
        ctx,
        "token_created",
        entity_type="principal",
        subject_id=p.id,
        diff={
            "token_id": issued.row.id,
            "name": body.name,
            "scopes": scopes,
            "expires_in_days": body.expires_in_days,
        },
    )
    await events.commit(db)
    return {**token_out(issued.row), "token": issued.token}


@router.delete(
    "/service-accounts/{principal_id}/tokens/{token_id}",
    status_code=204,
    response_class=Response,
    operation_id="admin_service_tokens_revoke",
)
async def admin_service_tokens_revoke(
    principal_id: str, token_id: str, ctx: UsersAdmin, db: WriteSession
) -> Response:
    await _get_principal(db, principal_id, "service")
    row = await db.get(ApiToken, token_id)
    if row is None or row.principal_id != principal_id:
        raise NotFound("token not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        await audit.record(
            db,
            ctx,
            "token_revoked",
            entity_type="principal",
            subject_id=principal_id,
            diff={"token_id": row.id, "name": row.name},
        )
        await events.commit(db)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Modules
# ---------------------------------------------------------------------------


def _module_out(rt: Runtime, module_id: str) -> dict[str, Any]:
    for info in module_infos(rt, admin=True):
        if info["id"] == module_id:
            return info
    raise NotFound(f"module {module_id!r} is not installed")


@router.get("/modules", response_model=AdminModuleList, operation_id="admin_modules_list")
async def admin_modules_list(ctx: ModulesAdmin, rt: Rt) -> dict[str, Any]:
    return {"items": module_infos(rt, admin=True)}


@router.post("/modules/{module_id}/enable", response_model=AdminModule, operation_id="admin_modules_enable")
async def admin_modules_enable(module_id: str, ctx: ModulesAdmin, db: WriteSession, rt: Rt) -> dict[str, Any]:
    await set_module_enabled(rt, db, ctx, module_id, True)
    return _module_out(rt, module_id)


@router.post("/modules/{module_id}/disable", response_model=AdminModule, operation_id="admin_modules_disable")
async def admin_modules_disable(
    module_id: str, ctx: ModulesAdmin, db: WriteSession, rt: Rt
) -> dict[str, Any]:
    await set_module_enabled(rt, db, ctx, module_id, False)
    return _module_out(rt, module_id)


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


def _audit_conditions(
    *,
    entity_type: str | None = None,
    action: str | None = None,
    actor_id: str | None = None,
    asset_id: str | None = None,
    severity: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[ColumnElement[bool]]:
    conds: list[ColumnElement[bool]] = []
    if entity_type:
        conds.append(ChangeEvent.entity_type == entity_type)
    if action:
        conds.append(ChangeEvent.action == action)
    if actor_id:
        conds.append(ChangeEvent.actor_id == actor_id)
    if asset_id:
        conds.append(ChangeEvent.asset_id == asset_id)
    if severity:
        conds.append(ChangeEvent.severity == severity)
    if since:
        conds.append(ChangeEvent.at >= since)
    if until:
        conds.append(ChangeEvent.at < until)
    return conds


def _aware(value: datetime | None, field: str) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ValidationFailed(
            "timestamps need a UTC offset",
            errors=[{"field": field, "message": "use e.g. 2026-12-03T10:15:00Z"}],
        )
    return value


@router.get("/audit", response_model=Page[ChangeEventOut], operation_id="admin_audit_list")
async def admin_audit_list(
    ctx: AuditReader,
    db: Session,
    entity_type: Annotated[str | None, Query(max_length=40)] = None,
    action: Annotated[str | None, Query(max_length=80)] = None,
    actor_id: Annotated[str | None, Query(max_length=36)] = None,
    asset_id: Annotated[str | None, Query(max_length=36)] = None,
    severity: Literal["info", "high"] | None = None,
    since: Annotated[datetime | None, Query(alias="from")] = None,
    until: Annotated[datetime | None, Query(alias="to")] = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    conds = _audit_conditions(
        entity_type=entity_type,
        action=action,
        actor_id=actor_id,
        asset_id=asset_id,
        severity=severity,
        since=_aware(since, "from"),
        until=_aware(until, "to"),
    )
    total = await db.scalar(select(func.count()).select_from(ChangeEvent).where(*conds)) or 0
    page_conds = list(conds)
    if cursor:
        try:
            before_id = int(
                base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode().removeprefix("id:")
            )
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValidationFailed(
                "invalid cursor", errors=[{"field": "cursor", "message": "invalid"}]
            ) from exc
        page_conds.append(ChangeEvent.id < before_id)
    rows = (
        await db.scalars(
            select(ChangeEvent).where(*page_conds).order_by(ChangeEvent.id.desc()).limit(limit + 1)
        )
    ).all()
    items = rows[:limit]
    nxt = None
    if len(rows) > limit:
        nxt = base64.urlsafe_b64encode(f"id:{items[-1].id}".encode()).decode().rstrip("=")
    return {"items": [ChangeEventOut.from_row(ev) for ev in items], "next_cursor": nxt, "total": total}


@router.get("/audit/verify", response_model=AuditVerify, operation_id="admin_audit_verify")
async def admin_audit_verify(ctx: AuditExporter, db: Session) -> dict[str, Any]:
    result = await history.verify_chain(db)
    return {
        "ok": result.ok,
        "checked": result.checked,
        "first_bad_id": result.first_bad_id,
        "problem": result.problem,
    }


AUDIT_CSV_COLUMNS = (
    "id",
    "at",
    "entity_type",
    "entity_id",
    "asset_id",
    "actor_id",
    "actor_name",
    "source",
    "action",
    "severity",
    "reason",
    "diff",
    "token_id",
    "prev_hash",
    "hash",
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: Any) -> str:
    """Cell text with spreadsheet formula injection neutralised (leading ``'``)."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


def audit_row(ev: ChangeEvent) -> dict[str, Any]:
    return {
        "id": ev.id,
        "at": ev.at.isoformat().replace("+00:00", "Z"),
        "entity_type": ev.entity_type,
        "entity_id": ev.entity_id,
        "asset_id": ev.asset_id,
        "actor_id": ev.actor_id,
        "actor_name": ev.actor_name,
        "source": ev.source,
        "action": ev.action,
        "severity": ev.severity,
        "reason": ev.reason,
        "diff": ev.diff or {},
        "token_id": ev.token_id,
        "prev_hash": ev.prev_hash,
        "hash": ev.hash,
    }


async def stream_audit(
    db: AsyncSession, fmt: Literal["json", "csv"], conds: list[ColumnElement[bool]], batch: int = 1000
) -> AsyncIterator[str]:
    """Audit events oldest first as a JSON array or CSV, read in batches (constant memory)."""
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(AUDIT_CSV_COLUMNS)
        yield buf.getvalue()
    else:
        yield "["
    last_id = 0
    first = True
    while True:
        rows = (
            await db.scalars(
                select(ChangeEvent)
                .where(*conds, ChangeEvent.id > last_id)
                .order_by(ChangeEvent.id)
                .limit(batch)
            )
        ).all()
        if not rows:
            break
        last_id = rows[-1].id
        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.writer(buf)
            for ev in rows:
                row = audit_row(ev)
                row["diff"] = json.dumps(row["diff"], sort_keys=True, ensure_ascii=False, default=str)
                writer.writerow([csv_safe(row[c]) for c in AUDIT_CSV_COLUMNS])
            yield buf.getvalue()
        else:
            parts = []
            for ev in rows:
                parts.append(
                    ("" if first else ",") + json.dumps(audit_row(ev), ensure_ascii=False, default=str)
                )
                first = False
            yield "".join(parts)
    if fmt == "json":
        yield "]"


@router.get(
    "/audit/export",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/json": {}, "text/csv": {}}, "description": "Audit log file"}},
    operation_id="admin_audit_export",
)
async def admin_audit_export(
    ctx: AuditExporter,
    db: WriteSession,
    rt: Rt,
    format: Literal["json", "csv"] = "json",
    since: Annotated[datetime | None, Query(alias="from")] = None,
    until: Annotated[datetime | None, Query(alias="to")] = None,
) -> StreamingResponse:
    conds = _audit_conditions(since=_aware(since, "from"), until=_aware(until, "to"))
    await history.record(
        db,
        ctx,
        entity_type="audit",
        action="exported",
        diff={
            "format": format,
            "from": since.isoformat() if since else None,
            "to": until.isoformat() if until else None,
        },
    )
    await events.commit(db)

    async def body() -> AsyncIterator[str]:
        async with rt.db.sessionmaker() as read:
            async for chunk in stream_audit(read, format, conds):
                yield chunk

    stamp = utcnow().strftime("%Y%m%dT%H%M%SZ")
    media = "text/csv; charset=utf-8" if format == "csv" else "application/json"
    return StreamingResponse(
        body(),
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="assetra-audit-{stamp}.{format}"'},
    )
