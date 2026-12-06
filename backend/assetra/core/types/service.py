"""Type definitions: module sync at start/enable time, and the type designer (custom types and fields)."""

from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from assetra.core.models import Asset, AssetType, Relation, RelationType
from assetra.core.modules import ModuleManager
from assetra.core.rbac import AuthContext
from assetra.core.types.definitions import (
    RelationDefinition,
    TypeDefinition,
    builtin_relation_files,
    builtin_type_files,
    load_relation_files,
    load_type_files,
    status_errors,
)
from assetra.core.types.fields import FieldDef
from assetra.core.types.registry import TypeRegistry, get_registry, reload_registry

log = logging.getLogger(__name__)

__all__ = [
    "create_relation_type",
    "create_type",
    "delete_relation_type",
    "delete_type",
    "get_registry",
    "patch_relation_type",
    "patch_type",
    "relation_type_out",
    "relation_type_snapshot",
    "sync_definitions",
    "type_counts",
    "type_out",
    "type_snapshot",
]


# ---------------------------------------------------------------------------
# Module sync
# ---------------------------------------------------------------------------


def _topological(defs: dict[str, tuple[str, TypeDefinition]], existing: set[str]) -> list[str]:
    order: list[str] = []
    state: dict[str, int] = {}

    def visit(key: str) -> None:
        if state.get(key) == 2:
            return
        if state.get(key) == 1:
            raise RuntimeError(f"asset type inheritance cycle at {key!r}")
        state[key] = 1
        parent = defs[key][1].parent
        if parent is not None:
            if parent in defs:
                visit(parent)
            elif parent not in existing:
                raise RuntimeError(f"asset type {key!r}: parent {parent!r} is not defined")
        state[key] = 2
        order.append(key)

    for key in sorted(defs):
        visit(key)
    return order


async def sync_definitions(session: AsyncSession, modules: ModuleManager) -> None:
    """Upsert built-in and enabled modules' YAML definitions; refresh the type registry.

    Types and relation types of disabled modules stay in the database (their assets are kept) and are
    reported as ``enabled: false``. Designer-added ``custom_fields`` on module types are preserved.
    """
    type_defs: dict[str, tuple[str, TypeDefinition]] = {}
    rel_defs: dict[str, tuple[str, RelationDefinition]] = {}
    sources: list[tuple[str, list[TypeDefinition], list[RelationDefinition]]] = [
        ("core", load_type_files(builtin_type_files()), load_relation_files(builtin_relation_files()))
    ]
    for lm in modules.enabled_modules():
        sources.append(
            (
                lm.id,
                load_type_files(lm.registry.asset_type_files),
                load_relation_files(lm.registry.relation_type_files),
            )
        )
    for module_id, tdefs, rdefs in sources:
        for td in tdefs:
            if td.key in type_defs:
                raise RuntimeError(f"asset type {td.key!r} defined by {type_defs[td.key][0]} and {module_id}")
            type_defs[td.key] = (module_id, td)
        for rd in rdefs:
            if rd.key in rel_defs:
                raise RuntimeError(f"relation type {rd.key!r} defined twice ({module_id})")
            rel_defs[rd.key] = (module_id, rd)

    rows = {r.key: r for r in (await session.scalars(select(AssetType))).all()}
    for key in _topological(type_defs, set(rows)):
        module_id, td = type_defs[key]
        row = rows.get(key)
        schema = td.stored_schema()
        if row is None:
            row = AssetType(
                key=key,
                name=td.name,
                description=td.description,
                icon=td.icon,
                parent_key=td.parent,
                module=module_id,
                schema=schema,
                custom_fields={},
                is_abstract=td.abstract,
                version=1,
            )
            session.add(row)
            rows[key] = row
            continue
        if row.schema and "custom_field_order" in row.schema:
            schema["custom_field_order"] = row.schema["custom_field_order"]
        if row.module != module_id:
            if row.module is None:
                raise RuntimeError(f"module {module_id} defines type {key!r}, which exists as a custom type")
            log.warning("asset type %s moves from module %s to %s", key, row.module, module_id)
        new = {
            "name": td.name,
            "description": td.description,
            "icon": td.icon,
            "parent_key": td.parent,
            "module": module_id,
            "schema": schema,
            "is_abstract": td.abstract,
        }
        changed = {k: v for k, v in new.items() if getattr(row, k) != v}
        if changed:
            for k, v in changed.items():
                setattr(row, k, v)
            row.version += 1
    _check_lineage_fields(type_defs, rows)

    rel_rows = {r.key: r for r in (await session.scalars(select(RelationType))).all()}
    for key, (module_id, rd) in sorted(rel_defs.items()):
        values: dict[str, Any] = {
            "name": rd.name,
            "inverse_name": rd.inverse_name,
            "from_types": rd.from_types,
            "to_types": rd.to_types,
            "cardinality": rd.cardinality,
            "propagates_protection": rd.propagates_protection,
            "module": module_id,
        }
        rrow = rel_rows.get(key)
        if rrow is None:
            session.add(RelationType(key=key, **values))
        else:
            if rrow.module is None:
                raise RuntimeError(
                    f"module {module_id} defines relation type {key!r}, which exists as custom"
                )
            for k, v in values.items():
                if getattr(rrow, k) != v:
                    setattr(rrow, k, v)
    await session.flush()
    await reload_registry(session)


def _check_lineage_fields(defs: dict[str, tuple[str, TypeDefinition]], rows: dict[str, AssetType]) -> None:
    for key, (module_id, _td) in defs.items():
        seen: dict[str, str] = {}
        chain: list[str] = []
        current: str | None = key
        while current is not None and current not in chain:
            chain.append(current)
            current = rows[current].parent_key if current in rows else None
        for k in reversed(chain):
            schema_fields = (rows[k].schema or {}).get("fields", {})
            for name in schema_fields:
                if name in seen and seen[name] != k:
                    raise RuntimeError(
                        f"module {module_id}: field {name!r} of type {k!r} "
                        f"is already defined by {seen[name]!r}"
                    )
                seen[name] = k


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


async def type_counts(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(
        select(Asset.type_key, func.count()).where(Asset.deleted_at.is_(None)).group_by(Asset.type_key)
    )
    return {k: int(n) for k, n in rows.all()}


def type_out(reg: TypeRegistry, key: str, counts: dict[str, int]) -> dict[str, Any]:
    info = reg.get(key)
    return {
        "key": info.key,
        "name": info.name,
        "description": info.description,
        "icon": info.icon,
        "parent_key": info.parent_key,
        "module": info.module,
        "is_abstract": info.is_abstract,
        "version": info.version,
        "fields": info.fields,
        "custom_fields": info.custom_fields,
        "effective_fields": [
            {
                **f.definition.model_dump(),
                "name": f.name,
                "inherited_from": f.inherited_from,
                "custom": f.custom,
            }
            for f in reg.effective_fields(key)
        ],
        "statuses": reg.statuses(key),
        "lineage": reg.lineage(key),
        "subtypes": list(reg.children.get(key, [])),
        "editable": info.editable,
        "enabled": info.enabled,
        "asset_count": counts.get(key, 0),
    }


def relation_type_out(reg: TypeRegistry, key: str) -> dict[str, Any]:
    r = reg.get_relation(key)
    return {
        "key": r.key,
        "name": r.name,
        "inverse_name": r.inverse_name,
        "from_types": r.from_types,
        "to_types": r.to_types,
        "cardinality": r.cardinality,
        "propagates_protection": r.propagates_protection,
        "module": r.module,
        "editable": r.editable,
    }


# ---------------------------------------------------------------------------
# Designer
# ---------------------------------------------------------------------------


SOURCE_OF_TRUTH = re.compile(r"^(manual|kind:[a-z][a-z0-9_-]{0,39}|connector:[a-z][a-z0-9_-]{1,62})$")


def _field_errors(
    reg: TypeRegistry, fields: dict[str, FieldDef], taken: dict[str, str], prefix: str
) -> list[dict[str, Any]]:
    """Checks needing the registry: names unique across the lineage, ``ref_type`` exists."""
    errors: list[dict[str, Any]] = []
    for name, fdef in fields.items():
        if name in taken:
            errors.append(
                {"field": f"{prefix}.{name}", "message": f"already defined by type {taken[name]!r}"}
            )
        if fdef.ref_type is not None and fdef.ref_type not in reg.types:
            errors.append(
                {"field": f"{prefix}.{name}.ref_type", "message": f"unknown type {fdef.ref_type!r}"}
            )
        if fdef.source_of_truth is not None and not SOURCE_OF_TRUTH.match(fdef.source_of_truth):
            errors.append(
                {
                    "field": f"{prefix}.{name}.source_of_truth",
                    "message": "must be null, 'manual', 'kind:<connector kind>' or 'connector:<instance id>'",
                }
            )
    return errors


def _descendant_fields(reg: TypeRegistry, key: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for d in reg.descendants(key):
        info = reg.types[d]
        for name in [*info.fields, *info.custom_fields]:
            out.setdefault(name, d)
    return out


def _dump_fields(fields: dict[str, FieldDef]) -> dict[str, Any]:
    return {k: f.to_json() for k, f in fields.items()}


def type_snapshot(row: AssetType) -> dict[str, Any]:
    return {
        "name": row.name,
        "description": row.description,
        "icon": row.icon,
        "parent_key": row.parent_key,
        "is_abstract": row.is_abstract,
        "fields": (row.schema or {}).get("fields", {}),
        "statuses": (row.schema or {}).get("statuses"),
        "custom_fields": row.custom_fields or {},
    }


CONFIDENTIAL_READ = "assets.confidential:read"


def _unprotected(prefix: str, stored: dict[str, Any], new: dict[str, FieldDef]) -> list[str]:
    """Stored confidential fields that ``new`` removes or makes non-confidential."""
    return [
        f"{prefix}.{name}"
        for name, raw in stored.items()
        if (raw or {}).get("sensitivity") == "confidential"
        and (name not in new or new[name].sensitivity != "confidential")
    ]


def check_version(current: int, expected: int) -> None:
    if current != expected:
        raise Conflict(
            f"version mismatch: resource is at version {current}, request was based on {expected}",
            current_version=current,
            code="version_conflict",
        )


async def create_type(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    key: str,
    name: str,
    description: str = "",
    icon: str = "box",
    parent_key: str | None = None,
    is_abstract: bool = False,
    fields: dict[str, FieldDef],
    statuses: list[str] | None = None,
) -> AssetType:
    reg = await get_registry(session)
    if key in reg.types:
        raise Conflict(f"asset type {key!r} already exists")
    errors: list[dict[str, Any]] = []
    taken: dict[str, str] = {}
    if parent_key is not None:
        parent = reg.types.get(parent_key)
        if parent is None:
            errors.append({"field": "parent_key", "message": f"unknown type {parent_key!r}"})
        elif not parent.enabled:
            errors.append(
                {"field": "parent_key", "message": f"type {parent_key!r} belongs to a disabled module"}
            )
        else:
            taken = {f.name: f.inherited_from for f in reg.effective_fields(parent_key)}
    errors += _field_errors(reg, fields, taken, "fields")
    if statuses is not None:
        errors += [{"field": "statuses", "message": m} for m in status_errors(statuses)]
    if errors:
        raise ValidationFailed("invalid type definition", errors=errors)
    row = AssetType(
        key=key,
        name=name,
        description=description,
        icon=icon,
        parent_key=parent_key,
        module=None,
        schema={"fields": _dump_fields(fields), "field_order": list(fields), "statuses": statuses},
        custom_fields={},
        is_abstract=is_abstract,
        version=1,
    )
    session.add(row)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="asset_type",
        entity_id=key,
        action="created",
        diff=history.diff_dicts({}, type_snapshot(row)),
    )
    events.stage(session, events.DomainEvent("type.created", {"key": key}, ctx.principal_id, ctx.source))
    await reload_registry(session)
    return row


async def patch_type(
    session: AsyncSession,
    ctx: AuthContext,
    key: str,
    *,
    expected_version: int,
    changes: dict[str, Any],
) -> AssetType:
    """``changes`` holds only the keys present in the request (values already validated)."""
    reg = await get_registry(session)
    row = await session.get(AssetType, key)
    if row is None:
        raise NotFound(f"asset type {key!r} does not exist")
    check_version(row.version, expected_version)
    info = reg.get(key)
    before = type_snapshot(row)
    errors: list[dict[str, Any]] = []
    if row.module is not None:
        not_allowed = sorted(set(changes) - {"custom_fields"})
        if not_allowed:
            raise ValidationFailed(
                "module types only accept custom_fields",
                errors=[{"field": f, "message": "not editable on a module type"} for f in not_allowed],
            )
    elif "custom_fields" in changes:
        raise ValidationFailed(
            "custom types define their fields in 'fields'",
            errors=[{"field": "custom_fields", "message": "only for module types"}],
        )
    if not info.enabled:
        raise ValidationFailed(f"type {key!r} belongs to a disabled module")

    ancestors_taken: dict[str, str] = {}
    if row.parent_key:
        ancestors_taken = {f.name: f.inherited_from for f in reg.effective_fields(row.parent_key)}
    below = _descendant_fields(reg, key)
    exposed: list[str] = []
    if "fields" in changes:
        exposed += _unprotected("fields", (row.schema or {}).get("fields") or {}, changes["fields"])
    if "custom_fields" in changes:
        exposed += _unprotected("custom_fields", row.custom_fields or {}, changes["custom_fields"])
    if exposed and not ctx.has_unscoped(CONFIDENTIAL_READ):
        raise Forbidden(
            "changing the sensitivity of a confidential field or removing it needs assets.confidential:read "
            f"(it would expose the stored values): {', '.join(exposed)}",
            missing=[CONFIDENTIAL_READ],
            errors=[{"field": f, "message": "confidential field"} for f in exposed],
        )
    if "fields" in changes:
        fields: dict[str, FieldDef] = changes["fields"]
        errors += _field_errors(reg, fields, {**below, **ancestors_taken}, "fields")
        row.schema = {**(row.schema or {}), "fields": _dump_fields(fields), "field_order": list(fields)}
    if "custom_fields" in changes:
        cfields: dict[str, FieldDef] = changes["custom_fields"]
        own_module = {n: key for n in info.fields}
        errors += _field_errors(reg, cfields, {**below, **ancestors_taken, **own_module}, "custom_fields")
        row.custom_fields = _dump_fields(cfields)
        row.schema = {**(row.schema or {}), "custom_field_order": list(cfields)}
    if "statuses" in changes:
        if changes["statuses"] is not None:
            errors += [{"field": "statuses", "message": m} for m in status_errors(changes["statuses"])]
        row.schema = {**(row.schema or {}), "statuses": changes["statuses"]}
    if changes.get("is_abstract") and not row.is_abstract:
        direct = await session.scalar(select(func.count()).select_from(Asset).where(Asset.type_key == key))
        if direct:
            errors.append({"field": "is_abstract", "message": "type has assets; abstract types cannot"})
    if errors:
        raise ValidationFailed("invalid type definition", errors=errors)
    for attr in ("name", "description", "icon", "is_abstract"):
        if attr in changes and changes[attr] is not None:
            setattr(row, attr, changes[attr])
    diff = history.diff_dicts(before, type_snapshot(row))
    if diff:
        row.version += 1
        await session.flush()
        await history.record(
            session, ctx, entity_type="asset_type", entity_id=key, action="updated", diff=diff
        )
        events.stage(
            session,
            events.DomainEvent(
                "type.updated", {"key": key, "changes": sorted(diff)}, ctx.principal_id, ctx.source
            ),
        )
        await reload_registry(session)
    return row


async def delete_type(session: AsyncSession, ctx: AuthContext, key: str) -> None:
    reg = await get_registry(session)
    row = await session.get(AssetType, key)
    if row is None:
        raise NotFound(f"asset type {key!r} does not exist")
    if row.module is not None:
        raise Conflict("module types cannot be deleted; disable the module instead")
    if reg.children.get(key):
        raise Conflict(f"type has subtypes: {', '.join(reg.children[key])}")
    used = await session.scalar(select(func.count()).select_from(Asset).where(Asset.type_key == key))
    if used:
        raise Conflict(f"type is used by {used} asset(s), including deleted ones; purge them first")
    snapshot = type_snapshot(row)
    await session.delete(row)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="asset_type",
        entity_id=key,
        action="deleted",
        diff=history.diff_dicts(snapshot, {}),
    )
    events.stage(session, events.DomainEvent("type.deleted", {"key": key}, ctx.principal_id, ctx.source))
    await reload_registry(session)


def _relation_type_errors(reg: TypeRegistry, values: dict[str, Any]) -> list[dict[str, Any]]:
    errors = []
    for side in ("from_types", "to_types"):
        for k in values.get(side) or []:
            if k not in reg.types:
                errors.append({"field": side, "message": f"unknown type {k!r}"})
    return errors


def relation_type_snapshot(row: RelationType) -> dict[str, Any]:
    return {
        "name": row.name,
        "inverse_name": row.inverse_name,
        "from_types": row.from_types,
        "to_types": row.to_types,
        "cardinality": row.cardinality,
        "propagates_protection": row.propagates_protection,
    }


async def create_relation_type(
    session: AsyncSession, ctx: AuthContext, values: dict[str, Any]
) -> RelationType:
    reg = await get_registry(session)
    if values["key"] in reg.relation_types:
        raise Conflict(f"relation type {values['key']!r} already exists")
    errors = _relation_type_errors(reg, values)
    if errors:
        raise ValidationFailed("invalid relation type", errors=errors)
    row = RelationType(**values, module=None)
    session.add(row)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="relation_type",
        entity_id=row.key,
        action="created",
        diff=history.diff_dicts({}, relation_type_snapshot(row)),
    )
    events.stage(
        session, events.DomainEvent("relation_type.created", {"key": row.key}, ctx.principal_id, ctx.source)
    )
    await reload_registry(session)
    return row


async def patch_relation_type(
    session: AsyncSession, ctx: AuthContext, key: str, changes: dict[str, Any]
) -> RelationType:
    reg = await get_registry(session)
    row = await session.get(RelationType, key)
    if row is None:
        raise NotFound(f"relation type {key!r} does not exist")
    if row.module is not None:
        raise Conflict("relation types of modules are not editable")
    errors = _relation_type_errors(reg, changes)
    if errors:
        raise ValidationFailed("invalid relation type", errors=errors)
    before = relation_type_snapshot(row)
    for k, v in changes.items():
        if v is not None:
            setattr(row, k, v)
    diff = history.diff_dicts(before, relation_type_snapshot(row))
    if diff:
        await session.flush()
        await history.record(
            session, ctx, entity_type="relation_type", entity_id=key, action="updated", diff=diff
        )
        events.stage(
            session,
            events.DomainEvent(
                "relation_type.updated", {"key": key, "changes": sorted(diff)}, ctx.principal_id, ctx.source
            ),
        )
        await reload_registry(session)
    return row


async def delete_relation_type(session: AsyncSession, ctx: AuthContext, key: str) -> None:
    await get_registry(session)
    row = await session.get(RelationType, key)
    if row is None:
        raise NotFound(f"relation type {key!r} does not exist")
    if row.module is not None:
        raise Conflict("relation types of modules cannot be deleted")
    used = await session.scalar(select(func.count()).select_from(Relation).where(Relation.type_key == key))
    if used:
        raise Conflict(f"relation type is used by {used} relation(s)")
    snapshot = relation_type_snapshot(row)
    await session.delete(row)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="relation_type",
        entity_id=key,
        action="deleted",
        diff=history.diff_dicts(snapshot, {}),
    )
    events.stage(
        session, events.DomainEvent("relation_type.deleted", {"key": key}, ctx.principal_id, ctx.source)
    )
    await reload_registry(session)
