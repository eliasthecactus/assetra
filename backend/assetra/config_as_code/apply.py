"""Apply a loaded ``assetra.yaml``: declarative upsert in one transaction, plus the stored status.

Order: settings, modules, types, relation types, org units, tags, roles, auth sources, connectors (each
section can reference what the previous ones declare). Objects missing in the database are created (the
create payload of the API, so its required fields apply), existing ones get the listed fields (patch
semantics); nothing is deleted. Every write goes through the service function the admin API uses, so the
file cannot do what the API would reject, and is audited the same way with the actor ``assetra.yaml``.
Applying the same file again changes nothing and writes no history.

Module changes need their migrations: those run first (outside the transaction, like enabling a module
through the API), the flag, type sync and history then join the single transaction.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.schemas.assets import OrgUnitCreate, TagCreate, TagPatch
from assetra.api.schemas.auth import AuthSourceCreate, AuthSourcePatch, RoleCreate, RolePatch
from assetra.api.schemas.connectors import ConnectorCreate, ConnectorPatch
from assetra.api.schemas.types import RelationTypeCreate, RelationTypePatch, TypeCreate, TypePatch
from assetra.config import Settings
from assetra.config_as_code.loader import (
    LIST_SECTIONS,
    ConfigError,
    Item,
    LoadedConfig,
    Problem,
    field_path,
    file_sha256,
    join,
    load_config,
    pydantic_problems,
    split_org_path,
)
from assetra.core import events, history, migrate, org
from assetra.core.auth import manage, store
from assetra.core.db import utcnow
from assetra.core.errors import AssetraError, Conflict, ValidationFailed
from assetra.core.models import AssetType, AuthSource, ConnectorInstance, OrgUnit, RelationType, Role
from assetra.core.module_admin import record_module_change
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime
from assetra.core.types import service as types_service

log = logging.getLogger(__name__)

CONFIG_ACTOR = "assetra.yaml"
STATUS_KEY = "config_as_code.status"
_LOCK_ID = 0x41535943  # "ASYC": serialises concurrent applies (several workers starting on PostgreSQL)


def config_actor(source: str = "config") -> AuthContext:
    """System principal for changes made by the file (history ``actor_name`` = ``assetra.yaml``)."""
    return AuthContext.system(source=source, name=CONFIG_ACTOR)


@dataclass(frozen=True)
class Change:
    section: str
    key: str
    action: str  # created, updated, enabled, disabled
    fields: tuple[str, ...] = ()

    def describe(self) -> str:
        suffix = f" ({', '.join(self.fields)})" if self.fields else ""
        return f"{self.action:<8} {self.section}: {self.key}{suffix}"


@dataclass
class ApplyResult:
    changes: list[Change] = field(default_factory=list)
    managed: dict[str, list[str]] = field(default_factory=dict)
    dry_run: bool = False


# ---------------------------------------------------------------------------
# Status (setting row; shown by GET /admin/config-status)
# ---------------------------------------------------------------------------


def _empty_managed() -> dict[str, list[str]]:
    return {"settings": [], "modules": [], **{s: [] for s in LIST_SECTIONS}}


async def read_status(db: AsyncSession) -> dict[str, Any] | None:
    value = await store.get(db, STATUS_KEY)
    return value if isinstance(value, dict) else None


async def _write_status(
    db: AsyncSession,
    *,
    path: str,
    sha256: str | None,
    applied_at: str | None,
    error: str | None,
    managed: dict[str, list[str]],
) -> None:
    await store.put(
        db,
        STATUS_KEY,
        {"path": path, "sha256": sha256, "applied_at": applied_at, "error": error, "managed": managed},
    )


async def record_failure(rt: Runtime, path: str, sha256: str | None, error: str) -> None:
    """Keep the last successful apply (``applied_at``, ``managed``) and add the error of this attempt."""
    async with aclosing(rt.db.write_session()) as sessions:
        async for db in sessions:
            await _record_failure(db, path, sha256, error)


async def _record_failure(db: AsyncSession, path: str, sha256: str | None, error: str) -> None:
    previous = await read_status(db) or {}
    await _write_status(
        db,
        path=path,
        sha256=sha256,
        applied_at=previous.get("applied_at"),
        error=error,
        managed={**_empty_managed(), **(previous.get("managed") or {})},
    )
    await db.commit()


def status_out(settings: Settings, row: dict[str, Any] | None) -> dict[str, Any]:
    """Response of ``GET /admin/config-status``."""
    managed = _empty_managed()
    if settings.config_file is None:
        return {
            "enabled": False,
            "path": None,
            "sha256": None,
            "applied_at": None,
            "error": None,
            "managed": managed,
        }
    row = row or {}
    for section, keys in (row.get("managed") or {}).items():
        if section in managed:
            managed[section] = list(keys)
    applied = row.get("applied_at")
    return {
        "enabled": True,
        "path": row.get("path") or str(settings.config_file),
        "sha256": row.get("sha256"),
        "applied_at": datetime.fromisoformat(applied) if applied else None,
        "error": row.get("error"),
        "managed": managed,
    }


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _at(path: str) -> AsyncIterator[None]:
    """Turn service and payload errors into a ``ConfigError`` naming the YAML path."""
    try:
        yield
    except ConfigError:
        raise
    except ValidationError as exc:
        raise ConfigError(pydantic_problems(exc, path)) from None
    except ValidationFailed as exc:
        problems = [(field_path(path, e.get("field")), str(e.get("message", ""))) for e in exc.errors or []]
        raise ConfigError(problems or [(path, exc.detail)]) from None
    except AssetraError as exc:
        raise ConfigError([(path, exc.detail)]) from None


def _check_modules(rt: Runtime, wanted: dict[str, bool]) -> None:
    """Module ids exist and the resulting selection is consistent (all problems at once)."""
    mm = rt.modules
    problems: list[Problem] = []
    for mid in wanted:
        if mid == "core":
            problems.append((join("modules", mid), "the core is always enabled and cannot be listed"))
        elif mid not in mm.modules:
            installed = ", ".join(sorted(mm.modules)) or "none"
            problems.append((join("modules", mid), f"unknown module (installed: {installed})"))
    if problems:
        raise ConfigError(problems)
    target = {m for m in mm.enabled if wanted.get(m, True)} | {m for m, on in wanted.items() if on}
    for mid in sorted(target):
        missing = mm.missing_dependencies(mid, target)
        if missing and wanted.get(mid):
            problems.append((join("modules", mid), f"requires {', '.join(missing)}; enable it as well"))
    for mid, on in sorted(wanted.items()):
        if not on:
            dependants = mm.dependants(mid, target)
            if dependants:
                problems.append(
                    (join("modules", mid), f"required by {', '.join(dependants)}; disable it as well")
                )
    if problems:
        raise ConfigError(problems)


async def _lock(db: AsyncSession) -> None:
    if db.get_bind().dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _LOCK_ID})


class _Applier:
    def __init__(self, rt: Runtime, db: AsyncSession, ctx: AuthContext, cfg: LoadedConfig) -> None:
        self.rt = rt
        self.db = db
        self.ctx = ctx
        self.cfg = cfg
        self.changes: list[Change] = []

    def note(self, section: str, key: str, action: str, fields: Any = ()) -> None:
        self.changes.append(Change(section, key, action, tuple(sorted(fields))))

    async def run(self) -> None:
        await self.settings()
        await self.modules()
        await self.types()
        await self.relation_types()
        await self.org_units()
        await self.tags()
        await self.roles()
        await self.auth_sources()
        await self.connectors()

    # -- settings and modules ------------------------------------------------------------

    async def settings(self) -> None:
        if not self.cfg.settings:
            return
        async with _at("settings"):
            changed = await manage.update_settings(self.db, self.ctx, self.rt.settings, self.cfg.settings)
        if changed:
            self.note("settings", "settings", "updated", changed)

    async def modules(self) -> None:
        mm = self.rt.modules
        wanted = self.cfg.modules
        if not wanted:
            return
        _check_modules(self.rt, wanted)
        order = mm.dependency_order()
        for mid in reversed(order):
            if wanted.get(mid) is False and mm.is_enabled(mid):
                async with _at(join("modules", mid)):
                    await record_module_change(self.rt, self.db, self.ctx, mid, False)
                self.note("modules", mid, "disabled")
        for mid in order:
            if wanted.get(mid) is True and not mm.is_enabled(mid):
                async with _at(join("modules", mid)):
                    await record_module_change(self.rt, self.db, self.ctx, mid, True)
                self.note("modules", mid, "enabled")

    # -- types ---------------------------------------------------------------------------------

    def _types_in_order(self) -> list[Item]:
        """Parents before children (a new type may extend another one declared in the file)."""
        items = {i.key: i for i in self.cfg.types}
        done: set[str] = set()
        order: list[Item] = []

        def visit(item: Item, stack: tuple[str, ...]) -> None:
            if item.key in done or item.key in stack:
                return
            parent = item.data.get("parent_key")
            if isinstance(parent, str) and parent in items:
                visit(items[parent], (*stack, item.key))
            done.add(item.key)
            order.append(item)

        for item in self.cfg.types:
            visit(item, ())
        return order

    async def types(self) -> None:
        for item in self._types_in_order():
            async with _at(item.path):
                await self._type(item)

    async def _type(self, item: Item) -> None:
        row = await self.db.get(AssetType, item.key)
        data = dict(item.data)
        if row is None:
            if "custom_fields" in data:
                raise ValidationFailed(
                    "custom_fields on a new type",
                    errors=[
                        {
                            "field": "custom_fields",
                            "message": "only for module types; a new type defines its fields in 'fields'",
                        }
                    ],
                )
            body = TypeCreate.model_validate(data)
            await types_service.create_type(
                self.db,
                self.ctx,
                key=body.key,
                name=body.name,
                description=body.description,
                icon=body.icon,
                parent_key=body.parent_key,
                is_abstract=body.is_abstract,
                fields=body.fields,
                statuses=body.statuses,
            )
            self.note("types", item.key, "created")
            return
        data.pop("key", None)
        if "parent_key" in data:
            if data.pop("parent_key") != row.parent_key:
                raise ValidationFailed(
                    "parent_key cannot change",
                    errors=[
                        {"field": "parent_key", "message": "cannot be changed; create a new type instead"}
                    ],
                )
        if not data:
            return
        patch = TypePatch.model_validate(data)
        changes = {name: getattr(patch, name) for name in patch.model_fields_set}
        before = types_service.type_snapshot(row)
        await types_service.patch_type(
            self.db, self.ctx, item.key, expected_version=row.version, changes=changes
        )
        diff = history.diff_dicts(before, types_service.type_snapshot(row))
        if diff:
            self.note("types", item.key, "updated", diff)

    async def relation_types(self) -> None:
        for item in self.cfg.relation_types:
            async with _at(item.path):
                row = await self.db.get(RelationType, item.key)
                if row is None:
                    body = RelationTypeCreate.model_validate(item.data)
                    await types_service.create_relation_type(self.db, self.ctx, body.model_dump())
                    self.note("relation_types", item.key, "created")
                    continue
                data = {k: v for k, v in item.data.items() if k != "key"}
                if not data:
                    continue
                patch = RelationTypePatch.model_validate(data)
                before = types_service.relation_type_snapshot(row)
                await types_service.patch_relation_type(
                    self.db, self.ctx, item.key, patch.model_dump(exclude_unset=True)
                )
                diff = history.diff_dicts(before, types_service.relation_type_snapshot(row))
                if diff:
                    self.note("relation_types", item.key, "updated", diff)

    # -- org units and tags --------------------------------------------------------------------

    async def _org_unit_by_path(self, parts: list[str]) -> OrgUnit | None:
        parent: OrgUnit | None = None
        for name in parts:
            parent = await org.find_org_unit(self.db, name, parent.id if parent else None)
            if parent is None:
                return None
        return parent

    async def org_units(self) -> None:
        for item in sorted(self.cfg.org_units, key=lambda i: len(split_org_path(i.key))):
            async with _at(item.path):
                parts = split_org_path(item.key)
                parent_id: str | None = None
                if len(parts) > 1:
                    parent = await self._org_unit_by_path(parts[:-1])
                    if parent is None:
                        raise ValidationFailed(
                            "unknown parent",
                            errors=[
                                {
                                    "field": "parent",
                                    "message": f"org unit {'/'.join(parts[:-1])!r} does not exist; "
                                    "declare it in org_units or create it first",
                                }
                            ],
                        )
                    parent_id = parent.id
                unit = await org.find_org_unit(self.db, parts[-1], parent_id)
                kind = item.data.get("kind")
                if unit is None:
                    body = OrgUnitCreate.model_validate(
                        {
                            "name": item.data["name"],
                            "parent_id": parent_id,
                            **({"kind": kind} if kind else {}),
                        }
                    )
                    await org.create_org_unit(
                        self.db, self.ctx, name=body.name, kind=body.kind, parent_id=parent_id
                    )
                    self.note("org_units", item.key, "created")
                elif kind:
                    diff = await org.update_org_unit(self.db, self.ctx, unit, {"kind": kind})
                    if diff:
                        self.note("org_units", item.key, "updated", diff)

    async def tags(self) -> None:
        for item in self.cfg.tags:
            async with _at(item.path):
                tag = await org.find_tag(self.db, item.key)
                if tag is None:
                    body = TagCreate.model_validate(item.data)
                    await org.create_tag(
                        self.db, self.ctx, name=body.name, colour=body.colour, scope=body.scope
                    )
                    self.note("tags", item.key, "created")
                    continue
                data = {k: v for k, v in item.data.items() if k != "name"}
                if not data:
                    continue
                patch = TagPatch.model_validate(data)
                diff = await org.update_tag(self.db, self.ctx, tag, patch.model_dump(exclude_unset=True))
                if diff:
                    self.note("tags", item.key, "updated", diff)

    # -- roles and auth sources ----------------------------------------------------------------

    async def roles(self) -> None:
        catalog = manage.permission_catalog(self.rt.modules)  # after module changes
        for item in self.cfg.roles:
            async with _at(item.path):
                role = await self.db.get(Role, item.key)
                if role is None:
                    body = RoleCreate.model_validate(item.data)
                    await manage.create_role(
                        self.db,
                        self.ctx,
                        catalog,
                        key=body.key,
                        name=body.name,
                        description=body.description,
                        permissions=body.permissions,
                    )
                    self.note("roles", item.key, "created")
                    continue
                if role.builtin:
                    raise Conflict(f"built-in role {item.key!r} is read-only; declare a custom role instead")
                data = {k: v for k, v in item.data.items() if k != "key"}
                if not data:
                    continue
                patch = RolePatch.model_validate(data)
                diff = await manage.update_role(
                    self.db, self.ctx, catalog, role, patch.model_dump(exclude_unset=True)
                )
                if diff:
                    self.note("roles", item.key, "updated", diff)

    async def _resolve_org_unit(self, ref: str, path: str) -> str:
        """Org unit scope entries: an existing id, or a path such as ``Finance/Accounting``."""
        if await self.db.get(OrgUnit, ref) is not None:
            return ref
        unit = await self._org_unit_by_path(split_org_path(ref))
        if unit is None:
            raise ConfigError(
                [(path, f"unknown org unit {ref!r} (use a path declared in org_units or an id)")]
            )
        return unit.id

    async def _role_mapping(self, item: Item) -> list[Any] | None:
        mapping = item.data.get("role_mapping")
        if not isinstance(mapping, list):
            return mapping
        out = []
        for j, rule in enumerate(mapping):
            rule = dict(rule)
            scope = rule.get("scope")
            if isinstance(scope, dict) and scope.get("org_units"):
                base = join(join(join(join(item.path, "role_mapping"), j), "scope"), "org_units")
                resolved = [
                    await self._resolve_org_unit(str(ref), join(base, k))
                    for k, ref in enumerate(scope["org_units"])
                ]
                rule["scope"] = {**scope, "org_units": resolved}
            out.append(rule)
        return out

    async def auth_sources(self) -> None:
        settings = self.rt.settings
        for item in self.cfg.auth_sources:
            async with _at(item.path):
                data = dict(item.data)
                if "role_mapping" in data:
                    data["role_mapping"] = await self._role_mapping(item)
                src = await self.db.get(AuthSource, item.key)
                if src is None:
                    body = AuthSourceCreate.model_validate(data)
                    values = {
                        **body.model_dump(),
                        "role_mapping": [r.model_dump() for r in body.role_mapping],
                    }
                    await manage.create_auth_source(self.db, self.ctx, settings, values)
                    self.note("auth_sources", item.key, "created")
                    continue
                data.pop("id", None)
                data.pop("kind", None)
                if "client_secret" in data:
                    wanted = data["client_secret"]
                    # Unchanged secrets are not rewritten (no audit entry; the ciphertext differs per write).
                    if wanted is None or (wanted or None) == manage.stored_client_secret(settings, src):
                        del data["client_secret"]
                if not data:
                    continue
                patch = AuthSourcePatch.model_validate(data)
                values = patch.model_dump(exclude_unset=True)
                if patch.role_mapping is not None:
                    values["role_mapping"] = [r.model_dump() for r in patch.role_mapping]
                diff = await manage.update_auth_source(self.db, self.ctx, settings, src, values)
                if diff:
                    self.note("auth_sources", item.key, "updated", diff)

    # -- connectors (since 1.2) ----------------------------------------------------------------

    async def connectors(self) -> None:
        """Upsert by id through the instance service; unchanged values (secrets compared after decryption)
        write nothing."""
        from assetra.core.connectors import instances

        for item in self.cfg.connectors:
            async with _at(item.path):
                inst = await self.db.get(ConnectorInstance, item.key)
                if inst is None:
                    body = ConnectorCreate.model_validate(item.data)
                    await instances.create_instance(
                        self.rt, self.db, self.ctx, body.model_dump(exclude_unset=True)
                    )
                    self.note("connectors", item.key, "created")
                    continue
                data = {k: v for k, v in item.data.items() if k != "id"}
                if data.get("kind", inst.kind) == inst.kind:
                    data.pop("kind", None)
                if not data:
                    continue
                patch = ConnectorPatch.model_validate(data)
                diff = await instances.patch_instance(
                    self.rt, self.db, self.ctx, inst, None, patch.model_dump(exclude_unset=True)
                )
                if diff:
                    self.note("connectors", item.key, "updated", {k.split(".", 1)[0] for k in diff})


async def apply_config(
    rt: Runtime,
    cfg: LoadedConfig,
    *,
    ctx: AuthContext | None = None,
    dry_run: bool = False,
    record_status: bool = True,
) -> ApplyResult:
    """Apply ``cfg`` in one transaction (all or nothing). ``dry_run`` plans and rolls back (and runs no
    migrations). Raises ``ConfigError`` naming the YAML path of the first problem."""
    ctx = ctx or config_actor()
    mm = rt.modules
    try:
        if cfg.modules:
            _check_modules(rt, cfg.modules)
            to_enable = [m for m in mm.dependency_order() if cfg.modules.get(m) and not mm.is_enabled(m)]
            if to_enable and not dry_run:
                await asyncio.to_thread(migrate.upgrade, rt.settings, to_enable, mm)
        result = ApplyResult(managed=cfg.managed(), dry_run=dry_run)
        async with aclosing(rt.db.write_session()) as sessions:
            async for db in sessions:
                await _apply_in(rt, db, ctx, cfg, result, dry_run=dry_run, record_status=record_status)
        return result
    except ConfigError as exc:
        raise exc.with_source(cfg.source) from None


async def _apply_in(
    rt: Runtime,
    db: AsyncSession,
    ctx: AuthContext,
    cfg: LoadedConfig,
    result: ApplyResult,
    *,
    dry_run: bool,
    record_status: bool,
) -> None:
    mm = rt.modules
    baseline = set(mm.enabled)
    try:
        await _lock(db)
        if not dry_run:
            await mm.load_state(db)  # another worker may have applied the file meanwhile
            baseline = set(mm.enabled)
        applier = _Applier(rt, db, ctx, cfg)
        await applier.run()
        result.changes = applier.changes
        if dry_run:
            raise _DryRun
        if record_status:
            await _write_status(
                db,
                path=cfg.source,
                sha256=cfg.sha256,
                applied_at=utcnow().isoformat(),
                error=None,
                managed=result.managed,
            )
        await events.commit(db)
    except BaseException as exc:
        events.discard(db)
        await db.rollback()
        mm.enabled = baseline
        if not isinstance(exc, _DryRun):
            raise


class _DryRun(Exception):
    """Internal: roll the transaction back after planning."""


async def apply_at_startup(rt: Runtime) -> None:
    """Apply ``ASSETRA_CONFIG_FILE`` before the app serves requests.

    Strict mode (default): any problem stops the start, like a failed migration. Otherwise the error is
    logged and stored in the status, and the app starts without applying the file.
    """
    path = rt.settings.config_file
    if path is None:
        return
    sha: str | None = None
    try:
        cfg = load_config(path)
        sha = cfg.sha256
        result = await apply_config(rt, cfg, ctx=config_actor("config"))
    except Exception as exc:
        if isinstance(exc, ConfigError):
            message = str(exc)
        else:
            message = f"unexpected error while applying {path}: {type(exc).__name__}"
            log.exception("applying %s failed", path)
        try:
            await record_failure(rt, str(path), sha or file_sha256(path), message)
        except Exception:
            log.exception("could not record the configuration status")
        if rt.settings.config_strict:
            log.error(
                "%s\nAssetra refuses to start (set ASSETRA_CONFIG_STRICT=false to start without it).", message
            )
            raise
        log.error("%s\nASSETRA_CONFIG_STRICT=false: starting without applying the file.", message)
        return
    if result.changes:
        log.info(
            "applied %s: %d change(s): %s",
            path,
            len(result.changes),
            "; ".join(f"{c.action} {c.section} {c.key}" for c in result.changes),
        )
    else:
        log.info("applied %s: no changes", path)
