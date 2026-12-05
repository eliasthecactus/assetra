"""Instance settings, auth sources and custom roles: validation and writes.

Shared by the admin API and configuration as code (``assetra.yaml``), so both accept exactly the same
input. Functions write history and stage domain events in the caller's transaction; callers handle
re-authentication and commit. Payloads are plain mappings (the API layer validates them first).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import events, history
from assetra.core.auth import audit, oidc, store
from assetra.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from assetra.core.models import Asset, AssetType, AuthSource, OrgUnit, Principal, Role, UserSession
from assetra.core.modules import ModuleManager
from assetra.core.rbac import CORE_PERMISSIONS, AuthContext, Scope, is_known_permission

_GUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
ENTRA_ISSUER = re.compile(rf"^https://login\.microsoftonline\.com/{_GUID}/v2\.0/?$")
ENTRA_ISSUER_MESSAGE = (
    "Entra ID issuer is https://login.microsoftonline.com/<tenant>/v2.0: use the directory (tenant) ID, "
    "a GUID; domains do not work with the v2.0 issuer"
)

SETTING_KEYS: dict[str, str] = {
    "base_url": store.BASE_URL,
    "local_login": store.LOCAL_LOGIN,
    "session_idle_minutes": store.SESSION_IDLE,
    "session_absolute_hours": store.SESSION_ABSOLUTE,
}


# ---------------------------------------------------------------------------
# Permissions and scopes
# ---------------------------------------------------------------------------


def permission_catalog(modules: ModuleManager) -> dict[str, str]:
    """Core permissions plus those of the enabled modules."""
    return modules.all_permissions(CORE_PERMISSIONS)


def check_grantable(ctx: AuthContext, permissions: Iterable[str]) -> None:
    """No privilege escalation: the caller must hold every permission they hand out."""
    missing = sorted({p for p in permissions if not ctx.has(p)})
    if missing:
        raise Forbidden(
            f"you cannot grant permissions you do not hold: {', '.join(missing)}",
            missing=missing,
        )


def validate_permissions(
    perms: Iterable[str], catalog: Mapping[str, str], field: str = "permissions"
) -> list[str]:
    """Known permission strings, ``*`` or ``<module>.*`` for a module that has permissions (``isms.*``)."""
    cleaned = sorted({p.strip() for p in perms if p.strip()})
    errors = [
        {"field": field, "message": f"unknown permission {p!r}"}
        for p in cleaned
        if not is_known_permission(p, catalog)
    ]
    if errors:
        raise ValidationFailed("unknown permissions", errors=errors)
    return cleaned


async def validate_scope(db: AsyncSession, scope: Mapping[str, Any] | None, field: str = "scope") -> None:
    """Scope references must exist (types, org units, location assets); tag names are free."""
    if not scope:
        return
    errors: list[dict[str, Any]] = []
    types = list(scope.get("types") or [])
    org_units = list(scope.get("org_units") or [])
    locations = list(scope.get("locations") or [])
    if types:
        known = set((await db.scalars(select(AssetType.key).where(AssetType.key.in_(types)))).all())
        errors += [
            {"field": f"{field}.types", "message": f"unknown type {t!r}"} for t in types if t not in known
        ]
    if org_units:
        known = set((await db.scalars(select(OrgUnit.id).where(OrgUnit.id.in_(org_units)))).all())
        errors += [
            {"field": f"{field}.org_units", "message": f"unknown org unit {o!r}"}
            for o in org_units
            if o not in known
        ]
    if locations:
        known = set((await db.scalars(select(Asset.id).where(Asset.id.in_(locations)))).all())
        errors += [
            {"field": f"{field}.locations", "message": f"unknown location {loc!r}"}
            for loc in locations
            if loc not in known
        ]
    if errors:
        raise ValidationFailed("invalid scope", errors=errors)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


async def active_break_glass_ids(db: AsyncSession) -> set[str]:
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


async def update_settings(
    db: AsyncSession, ctx: AuthContext, settings: Settings, wanted: Mapping[str, Any]
) -> dict[str, Any]:
    """Write the given settings (``SETTING_KEYS`` names, ``None`` values ignored). Returns what changed."""
    current = (await store.auth_settings(db, settings)).as_dict()
    changed = {k: v for k, v in wanted.items() if v is not None and current.get(k) != v}
    if changed.get("local_login") == "break_glass_only" and not await active_break_glass_ids(db):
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
        await store.put(db, SETTING_KEYS[name], value)
        await history.record(
            db,
            ctx,
            entity_type="setting",
            entity_id=SETTING_KEYS[name],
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
    return changed


# ---------------------------------------------------------------------------
# Auth sources
# ---------------------------------------------------------------------------


def source_snapshot(src: AuthSource) -> dict[str, Any]:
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


def mapping_json(role_mapping: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for r in role_mapping:
        scope = Scope.from_json(r.get("scope"))
        out.append(
            {
                "claim": r["claim"],
                "value": r["value"],
                "role_key": r["role_key"],
                "scope": scope.to_json() if scope else None,
            }
        )
    return out


async def validate_source(
    db: AsyncSession, *, preset: str, issuer: str | None, role_mapping: list[Mapping[str, Any]]
) -> None:
    """``issuer`` is the value being written (None: not part of this write, so stored rows keep working)."""
    errors: list[dict[str, Any]] = []
    if preset == "entra" and issuer is not None and not ENTRA_ISSUER.match(issuer):
        errors.append({"field": "issuer", "message": ENTRA_ISSUER_MESSAGE})
    keys = {r["role_key"] for r in role_mapping}
    if keys:
        known = set((await db.scalars(select(Role.key).where(Role.key.in_(keys)))).all())
        errors += [
            {"field": f"role_mapping.{i}.role_key", "message": f"unknown role {r['role_key']!r}"}
            for i, r in enumerate(role_mapping)
            if r["role_key"] not in known
        ]
    for i, r in enumerate(role_mapping):
        try:
            await validate_scope(db, r.get("scope"), field=f"role_mapping.{i}.scope")
        except ValidationFailed as exc:
            errors += exc.errors or []
    if errors:
        raise ValidationFailed("invalid auth source", errors=errors)


async def check_mapping_grantable(
    db: AsyncSession, ctx: AuthContext, role_mapping: list[Mapping[str, Any]]
) -> None:
    keys = {r["role_key"] for r in role_mapping}
    if not keys:
        return
    roles = (await db.scalars(select(Role).where(Role.key.in_(keys)))).all()
    check_grantable(ctx, [p for role in roles for p in role.permissions or []])


async def get_source(db: AsyncSession, source_id: str) -> AuthSource:
    src = await db.get(AuthSource, source_id)
    if src is None:
        raise NotFound(f"auth source {source_id!r} not found")
    return src


async def end_source_sessions(db: AsyncSession, source_id: str) -> None:
    await db.execute(delete(UserSession).where(UserSession.auth_source == source_id))


def _issuer_value(preset: str, issuer: str) -> str:
    return issuer.rstrip("/") if preset != "entra" else issuer


async def create_auth_source(
    db: AsyncSession, ctx: AuthContext, settings: Settings, values: Mapping[str, Any]
) -> AuthSource:
    """``values``: the fields of the create payload (``AuthSourceCreate``), role mapping as dicts."""
    source_id = values["id"]
    if await db.get(AuthSource, source_id) is not None:
        raise Conflict(f"auth source {source_id!r} exists")
    mapping = list(values.get("role_mapping") or [])
    preset_key = values.get("preset") or "generic"
    await validate_source(db, preset=preset_key, issuer=values["issuer"], role_mapping=mapping)
    await check_mapping_grantable(db, ctx, mapping)
    preset = oidc.PRESETS[preset_key]
    secret = values.get("client_secret")
    src = AuthSource(
        id=source_id,
        kind=values.get("kind") or "oidc",
        name=values["name"],
        preset=preset_key,
        enabled=values.get("enabled", True),
        config={
            "issuer": _issuer_value(preset_key, values["issuer"]),
            "client_id": values["client_id"],
            "scopes": values.get("scopes") or list(preset["scopes"]),
            "groups_claim": values.get("groups_claim") or preset["groups_claim"],
        },
        secret_enc=oidc.encrypt_client_secret(settings, source_id, secret) if secret else None,
        role_mapping=mapping_json(mapping),
        jit_provisioning=values.get("jit_provisioning", True),
    )
    db.add(src)
    await db.flush()
    await audit.record(
        db,
        ctx,
        "created",
        entity_type="auth_source",
        subject_id=src.id,
        diff=source_snapshot(src),
        severity="high",
    )
    return src


async def update_auth_source(
    db: AsyncSession, ctx: AuthContext, settings: Settings, src: AuthSource, data: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply the fields present in ``data`` (patch semantics, ``None`` = unchanged; ``client_secret: ""``
    removes the secret). Returns the audited diff (empty when nothing changed)."""
    before = source_snapshot(src)
    cfg = dict(src.config or {})
    preset = data.get("preset") or src.preset
    issuer = data.get("issuer") or cfg.get("issuer", "")
    written = data.get("issuer") is not None or data.get("preset") is not None
    mapping = data.get("role_mapping")
    await validate_source(
        db, preset=preset, issuer=issuer if written else None, role_mapping=list(mapping or [])
    )
    if mapping is not None:
        await check_mapping_grantable(db, ctx, list(mapping))
        src.role_mapping = mapping_json(mapping)
    for name in ("name", "enabled", "jit_provisioning"):
        if data.get(name) is not None:
            setattr(src, name, data[name])
    if data.get("preset") is not None:
        src.preset = data["preset"]
    if data.get("issuer") is not None:
        cfg["issuer"] = _issuer_value(preset, issuer)
    if data.get("client_id") is not None:
        cfg["client_id"] = data["client_id"]
    if data.get("scopes") is not None:
        cfg["scopes"] = [s for s in data["scopes"] if s] or list(oidc.PRESETS[preset]["scopes"])
    if data.get("groups_claim") is not None:
        cfg["groups_claim"] = data["groups_claim"] or oidc.PRESETS[preset]["groups_claim"]
    src.config = cfg
    if data.get("client_secret") is not None:
        secret = data["client_secret"]
        src.secret_enc = oidc.encrypt_client_secret(settings, src.id, secret) if secret else None
    diff = history.diff_dicts(before, source_snapshot(src))
    if data.get("client_secret"):
        diff["client_secret"] = {"old": "***", "new": "*** (changed)"}
    if diff:
        if before["enabled"] and not src.enabled:
            await end_source_sessions(db, src.id)
        oidc.cache.clear()
        await audit.record(
            db, ctx, "updated", entity_type="auth_source", subject_id=src.id, diff=diff, severity="high"
        )
    return diff


def stored_client_secret(settings: Settings, src: AuthSource) -> str | None:
    """Decrypted client secret of ``src`` (None when unset or sealed with another key)."""
    from assetra.core import crypto

    if not src.secret_enc:
        return None
    try:
        return crypto.decrypt(settings, src.secret_enc, aad=f"auth_source:{src.id}".encode())
    except crypto.DecryptionError:
        return None


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


def role_out(role: Role) -> dict[str, Any]:
    return {
        "key": role.key,
        "name": role.name,
        "description": role.description,
        "permissions": list(role.permissions or []),
        "builtin": role.builtin,
    }


async def get_custom_role(db: AsyncSession, key: str) -> Role:
    role = await db.get(Role, key)
    if role is None:
        raise NotFound(f"role {key!r} not found")
    if role.builtin:
        raise Conflict(f"built-in role {key!r} is read-only; create a custom role instead")
    return role


async def create_role(
    db: AsyncSession,
    ctx: AuthContext,
    catalog: Mapping[str, str],
    *,
    key: str,
    name: str,
    description: str = "",
    permissions: Iterable[str] = (),
) -> Role:
    if await db.get(Role, key) is not None:
        raise Conflict(f"role {key!r} exists")
    perms = validate_permissions(permissions, catalog)
    check_grantable(ctx, perms)
    role = Role(key=key, name=name, description=description, permissions=perms, builtin=False)
    db.add(role)
    await db.flush()
    await audit.record(
        db, ctx, "created", entity_type="role", subject_id=role.key, diff=role_out(role), severity="high"
    )
    return role


async def update_role(
    db: AsyncSession, ctx: AuthContext, catalog: Mapping[str, str], role: Role, data: Mapping[str, Any]
) -> dict[str, Any]:
    """Patch semantics (``None`` = unchanged). Returns the audited diff."""
    before = role_out(role)
    if data.get("name") is not None:
        role.name = data["name"]
    if data.get("description") is not None:
        role.description = data["description"]
    if data.get("permissions") is not None:
        perms = validate_permissions(data["permissions"], catalog)
        check_grantable(ctx, set(perms) - set(role.permissions or []))
        role.permissions = perms
    diff = history.diff_dicts(before, role_out(role))
    if diff:
        await audit.record(
            db, ctx, "updated", entity_type="role", subject_id=role.key, diff=diff, severity="high"
        )
    return diff
