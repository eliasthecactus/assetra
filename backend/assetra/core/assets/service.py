"""Asset service: every asset write goes through here, so validation, scopes, history, events,
attribute sources and the search text are applied the same way for UI, API, import, bulk and CLI.

Scope rules: reads are filtered with ``AuthContext.asset_filter``; writes check
``AuthContext.can_on_asset`` on the state before and after the change (so nobody can move an asset
into or out of their scope). Confidential fields are redacted on output unless the caller holds
``assets.confidential:read`` for that asset; callers without it cannot write confidential values.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import events, history
from assetra.core.db import utcnow
from assetra.core.errors import (
    Conflict,
    Forbidden,
    NotFound,
    PreconditionRequired,
    ValidationFailed,
)
from assetra.core.models import (
    Asset,
    AttributeSource,
    OrgUnit,
    Principal,
    Relation,
    Tag,
)
from assetra.core.rbac import AuthContext
from assetra.core.types.fields import FieldDef, FieldError, is_empty, search_tokens, validate_value
from assetra.core.types.registry import TypeRegistry, get_registry

CONFIDENTIAL_READ = "assets.confidential:read"
LOCATION_TYPE = "location"
CORE_KEYS = ("name", "status", "owner_id", "org_unit_id", "location_id", "criticality")
CRITICALITY = ("low", "medium", "high", "very_high")
SEARCH_TEXT_MAX = 20000
TAG_NAME_MAX = 100
_DEFAULT_STATUS_PREFERENCE = ("in_use", "active")

# ---------------------------------------------------------------------------
# State snapshots
# ---------------------------------------------------------------------------


@dataclass
class AssetState:
    """Editable state of an asset; ``tags`` are names (sorted, unique case-insensitively)."""

    name: str
    status: str
    owner_id: str | None
    org_unit_id: str | None
    location_id: str | None
    criticality: str | None
    attributes: dict[str, Any]
    tags: list[str]

    @classmethod
    def of(cls, row: Asset) -> AssetState:
        return cls(
            name=row.name,
            status=row.status,
            owner_id=row.owner_id,
            org_unit_id=row.org_unit_id,
            location_id=row.location_id,
            criticality=row.criticality,
            attributes=dict(row.attributes or {}),
            tags=sorted((t.name for t in row.tags), key=str.lower),
        )

    def flat(self) -> dict[str, Any]:
        """Flat mapping used for diffs and attribute sources: core keys, ``tags``, ``attributes.<f>``."""
        out: dict[str, Any] = {k: getattr(self, k) for k in CORE_KEYS}
        out["tags"] = list(self.tags)
        for k, v in self.attributes.items():
            out[f"attributes.{k}"] = v
        return out


def state_diff(before: AssetState | None, after: AssetState | None) -> dict[str, Any]:
    b = before.flat() if before else {}
    a = after.flat() if after else {}
    if before is None:
        b = {k: None for k in a}
    if after is None:
        a = {k: None for k in b}
    out = history.diff_dicts(b, a)
    return {k: v for k, v in out.items() if not (is_empty(v["old"]) and is_empty(v["new"]))}


def source_key(flat_key: str) -> str:
    """Key in ``attribute_source`` / ``Asset.sources``: attribute name or core field name."""
    return flat_key[len("attributes.") :] if flat_key.startswith("attributes.") else flat_key


def dialect_name(session: AsyncSession) -> str:
    return session.get_bind().dialect.name


# ---------------------------------------------------------------------------
# Visibility and permission helpers
# ---------------------------------------------------------------------------


def read_filter(ctx: AuthContext, reg: TypeRegistry, perm: str = "assets:read") -> ColumnElement[bool] | None:
    return ctx.asset_filter(perm, reg.expand_types)


def can_on_state(ctx: AuthContext, reg: TypeRegistry, perm: str, type_key: str, state: AssetState) -> bool:
    return ctx.can_on_asset(
        perm,
        type_lineage=reg.lineage(type_key),
        org_unit_id=state.org_unit_id,
        location_id=state.location_id,
        tag_names=state.tags,
    )


def can_read_confidential(ctx: AuthContext, reg: TypeRegistry, row: Asset) -> bool:
    if ctx.has_unscoped(CONFIDENTIAL_READ):
        return True
    if not ctx.has(CONFIDENTIAL_READ):
        return False
    return ctx.can_on_asset(
        CONFIDENTIAL_READ,
        type_lineage=reg.lineage(row.type_key),
        org_unit_id=row.org_unit_id,
        location_id=row.location_id,
        tag_names=[t.name for t in row.tags],
    )


def _require_scope(
    ctx: AuthContext, reg: TypeRegistry, perm: str, type_key: str, state: AssetState, when: str
) -> None:
    if not can_on_state(ctx, reg, perm, type_key, state):
        raise Forbidden(f"{perm} does not cover this asset {when}", missing=[perm])


async def load_asset(
    session: AsyncSession,
    ctx: AuthContext,
    asset_id: str,
    *,
    reg: TypeRegistry | None = None,
    for_update: bool = False,
    include_deleted: bool = True,
) -> Asset:
    """Asset visible to the caller under ``assets:read``; 404 otherwise (no existence leak)."""
    reg = reg or await get_registry(session)
    stmt = select(Asset).where(Asset.id == asset_id)
    pred = read_filter(ctx, reg)
    if pred is not None:
        stmt = stmt.where(pred)
    if not include_deleted:
        stmt = stmt.where(Asset.deleted_at.is_(None))
    if for_update:
        stmt = stmt.with_for_update()
    row = (await session.scalars(stmt)).first()
    if row is None:
        raise NotFound(f"asset {asset_id} not found")
    return row


def parse_if_match(value: str | None) -> int:
    """``If-Match: "3"`` (quotes and weak prefix optional) → 3; 428 when missing."""
    if value is None or not value.strip():
        raise PreconditionRequired(
            'If-Match header with the current version is required (e.g. If-Match: "3")'
        )
    raw = value.strip()
    if raw.startswith("W/"):
        raw = raw[2:]
    raw = raw.strip('"')
    try:
        return int(raw)
    except ValueError:
        raise ValidationFailed(
            "If-Match must carry the resource version",
            errors=[{"field": "If-Match", "message": "not a version"}],
        ) from None


def check_version(row: Asset, expected: int) -> None:
    if row.version != expected:
        raise Conflict(
            f"version mismatch: asset is at version {row.version}, request was based on {expected}",
            current_version=row.version,
            code="version_conflict",
        )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def default_status(reg: TypeRegistry, type_key: str) -> str:
    statuses = reg.statuses(type_key)
    for s in _DEFAULT_STATUS_PREFERENCE:
        if s in statuses:
            return s
    return statuses[0]


def normalise_tags(names: Iterable[str]) -> tuple[list[str], list[dict[str, Any]]]:
    out: dict[str, str] = {}
    errors: list[dict[str, Any]] = []
    for raw in names:
        name = " ".join(str(raw).split())
        if not name:
            errors.append({"field": "tags", "message": "tag names must not be empty"})
        elif len(name) > TAG_NAME_MAX:
            errors.append({"field": "tags", "message": f"tag {name[:20]!r}… is longer than {TAG_NAME_MAX}"})
        else:
            out.setdefault(name.lower(), name)
    return sorted(out.values(), key=str.lower), errors


def _validate_attributes(
    reg: TypeRegistry, type_key: str, attributes: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fields = reg.field_map(type_key)
    out: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    for name, value in attributes.items():
        f = fields.get(name)
        if f is None:
            errors.append({"field": f"attributes.{name}", "message": f"unknown field for type {type_key!r}"})
            continue
        if value is None:
            continue
        try:
            out[name] = validate_value(f.definition, value)
        except FieldError as exc:
            errors.append({"field": f"attributes.{name}", "message": str(exc)})
    for name, f in fields.items():
        if (
            f.definition.required
            and is_empty(out.get(name))
            and not any(e["field"] == f"attributes.{name}" for e in errors)
        ):
            errors.append({"field": f"attributes.{name}", "message": "is required"})
    return {k: v for k, v in out.items() if not is_empty(v)}, errors


async def _validate_refs(
    session: AsyncSession,
    reg: TypeRegistry,
    type_key: str,
    state: AssetState,
    self_id: str | None,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if state.owner_id is not None and await session.get(Principal, state.owner_id) is None:
        errors.append({"field": "owner_id", "message": "principal does not exist"})
    if state.org_unit_id is not None and await session.get(OrgUnit, state.org_unit_id) is None:
        errors.append({"field": "org_unit_id", "message": "org unit does not exist"})
    if state.location_id is not None:
        loc = await session.get(Asset, state.location_id)
        if loc is None or loc.deleted_at is not None:
            errors.append({"field": "location_id", "message": "location does not exist"})
        elif state.location_id == self_id:
            errors.append({"field": "location_id", "message": "an asset cannot be its own location"})
        elif not reg.is_a(loc.type_key, [LOCATION_TYPE]):
            errors.append({"field": "location_id", "message": f"asset is a {loc.type_key}, not a location"})

    fields = reg.field_map(type_key)
    asset_refs: dict[str, list[tuple[str, FieldDef]]] = {}
    principal_refs: dict[str, list[str]] = {}
    for name, value in state.attributes.items():
        f = fields.get(name)
        if f is None or f.definition.type not in ("asset_ref", "principal_ref"):
            continue
        values = value if isinstance(value, list) else [value]
        for v in values:
            if f.definition.type == "asset_ref":
                asset_refs.setdefault(v, []).append((name, f.definition))
            else:
                principal_refs.setdefault(v, []).append(name)
    if asset_refs:
        found = {
            a.id: a
            for a in (await session.scalars(select(Asset).where(Asset.id.in_(list(asset_refs))))).all()
        }
        for ref_id, uses in asset_refs.items():
            target = found.get(ref_id)
            for name, fdef in uses:
                if target is None or target.deleted_at is not None:
                    errors.append(
                        {"field": f"attributes.{name}", "message": f"asset {ref_id} does not exist"}
                    )
                elif fdef.ref_type and not reg.is_a(target.type_key, [fdef.ref_type]):
                    errors.append(
                        {
                            "field": f"attributes.{name}",
                            "message": f"asset {ref_id} is a {target.type_key}, expected {fdef.ref_type}",
                        }
                    )
    if principal_refs:
        found_p = set(
            (await session.scalars(select(Principal.id).where(Principal.id.in_(list(principal_refs))))).all()
        )
        for ref_id, names in principal_refs.items():
            if ref_id not in found_p:
                errors.extend(
                    {"field": f"attributes.{n}", "message": f"principal {ref_id} does not exist"}
                    for n in names
                )
    return errors


async def _tag_rows(session: AsyncSession, names: list[str]) -> dict[str, Tag]:
    if not names:
        return {}
    rows = (
        await session.scalars(select(Tag).where(func.lower(Tag.name).in_([n.lower() for n in names])))
    ).all()
    return {r.name.lower(): r for r in rows}


def _tag_scope_errors(reg: TypeRegistry, type_key: str, tags: Mapping[str, Tag]) -> list[dict[str, Any]]:
    errors = []
    lineage = reg.lineage(type_key)
    for tag in tags.values():
        if tag.scope and tag.scope not in lineage:
            errors.append({"field": "tags", "message": f"tag {tag.name!r} is limited to type {tag.scope!r}"})
    return errors


async def _canonical_tags(session: AsyncSession, names: list[str]) -> list[str]:
    """Use the stored spelling of existing tags so case variants do not create duplicates."""
    existing = await _tag_rows(session, names)
    return sorted((existing[n.lower()].name if n.lower() in existing else n for n in names), key=str.lower)


async def _validate_state(
    session: AsyncSession,
    reg: TypeRegistry,
    type_key: str,
    state: AssetState,
    self_id: str | None,
    *,
    base_errors: list[dict[str, Any]] | None = None,
) -> AssetState:
    errors = list(base_errors or [])
    name = " ".join(state.name.split()) if state.name else ""
    if not name:
        errors.append({"field": "name", "message": "is required"})
    elif len(name) > 300:
        errors.append({"field": "name", "message": "must be at most 300 characters"})
    statuses = reg.statuses(type_key)
    if state.status not in statuses:
        errors.append({"field": "status", "message": f"must be one of: {', '.join(statuses)}"})
    if state.criticality is not None and state.criticality not in CRITICALITY:
        errors.append({"field": "criticality", "message": f"must be one of: {', '.join(CRITICALITY)}"})
    attributes, attr_errors = _validate_attributes(reg, type_key, state.attributes)
    errors += attr_errors
    clean = dataclasses.replace(state, name=name, attributes=attributes)
    errors += await _validate_refs(session, reg, type_key, clean, self_id)
    tag_rows = await _tag_rows(session, clean.tags)
    errors += _tag_scope_errors(reg, type_key, tag_rows)
    if errors:
        raise ValidationFailed("asset validation failed", errors=errors)
    return clean


async def _module_validation(session: AsyncSession, reg: TypeRegistry, type_key: str, row: Asset) -> None:
    from assetra.core.runtime import get_runtime

    try:
        modules = get_runtime().modules
    except RuntimeError:
        return
    lineage = reg.lineage(type_key)
    errors: list[dict[str, Any]] = []
    for lm in modules.enabled_modules():
        for key, fn in lm.registry.validators:
            if key == "*" or key in lineage:
                errors.extend(await fn(session, row, lineage))
    if errors:
        raise ValidationFailed("asset validation failed", errors=errors)


async def _check_unique(
    session: AsyncSession,
    reg: TypeRegistry,
    type_key: str,
    state: AssetState,
    self_id: str | None,
    names: Iterable[str] | None = None,
) -> None:
    """Unique fields: no other live asset of the defining type (incl. subtypes) holds the same value."""
    fields = reg.field_map(type_key)
    wanted = set(names) if names is not None else set(state.attributes)
    errors = []
    is_pg = dialect_name(session) == "postgresql"
    for name in sorted(wanted):
        f = fields.get(name)
        value = state.attributes.get(name)
        if f is None or not f.definition.unique or is_empty(value):
            continue
        if is_pg:
            # Serialise concurrent writers of the same unique field (released at commit).
            await session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"unique:{f.inherited_from}:{name}"}
            )
        scope_types = sorted(reg.expand_types([f.inherited_from]))
        if f.definition.type == "int":
            col: Any = Asset.attributes[name].as_integer()
        elif f.definition.type == "decimal":
            col = Asset.attributes[name].as_float()
        else:
            col = Asset.attributes[name].as_string()
        stmt = select(Asset.id).where(
            Asset.type_key.in_(scope_types), Asset.deleted_at.is_(None), col == value
        )
        if self_id is not None:
            stmt = stmt.where(Asset.id != self_id)
        other = (await session.scalars(stmt.limit(1))).first()
        if other is not None:
            errors.append(
                {"field": f"attributes.{name}", "message": f"value is already used by asset {other}"}
            )
    if errors:
        raise Conflict("unique field value already in use", errors=errors)


# ---------------------------------------------------------------------------
# Derived data
# ---------------------------------------------------------------------------


def build_search_text(
    reg: TypeRegistry, type_key: str, attributes: Mapping[str, Any], tags: Sequence[str]
) -> str:
    """Denormalised search text: non-confidential attribute values and tag names."""
    fields = reg.field_map(type_key)
    parts: list[str] = []
    for name, value in attributes.items():
        f = fields.get(name)
        if f is not None and f.definition.sensitivity == "confidential":
            continue
        parts.extend(search_tokens(value))
    parts.extend(tags)
    return " ".join(p for p in parts if p)[:SEARCH_TEXT_MAX]


async def _set_tags(session: AsyncSession, row: Asset, names: list[str]) -> None:
    existing = await _tag_rows(session, names)
    tags: list[Tag] = []
    for n in names:
        tag = existing.get(n.lower())
        if tag is None:
            tag = Tag(name=n)
            session.add(tag)
            existing[n.lower()] = tag
        tags.append(tag)
    row.tags = tags


async def _touch_sources(
    session: AsyncSession,
    asset_id: str,
    keys: Iterable[str],
    source: str,
    removed: Iterable[str] = (),
    *,
    run_id: str | None = None,
) -> None:
    """Record ``source`` (and the connector ``run_id``) for written keys; drop unlocked rows of cleared keys.

    Reads all rows of the asset in one query; locks (and who set them) survive every write.
    """
    keys = list(keys)
    removed = list(removed)
    if not keys and not removed:
        return
    now = utcnow()
    rows = {
        r.field: r
        for r in (
            await session.scalars(select(AttributeSource).where(AttributeSource.asset_id == asset_id))
        ).all()
    }
    for key in keys:
        row = rows.get(key)
        if row is None:
            session.add(
                AttributeSource(asset_id=asset_id, field=key, source=source, observed_at=now, run_id=run_id)
            )
        else:
            row.source = source
            row.observed_at = now
            row.run_id = run_id
    for key in removed:
        row = rows.get(key)
        if row is not None and not row.locked:
            await session.delete(row)
    await session.flush()


async def _write_sources(
    session: AsyncSession,
    asset_id: str,
    present: list[str],
    removed: list[str],
    source: str,
    opts: WriteOptions,
) -> None:
    if opts.attribute_source is None:
        await _touch_sources(session, asset_id, present, source, removed, run_id=opts.run_id)
        return
    special = [k for k in present if opts.attribute_source_for is None or k in opts.attribute_source_for]
    plain = [k for k in present if k not in special]
    await _touch_sources(session, asset_id, special, opts.attribute_source, removed, run_id=opts.run_id)
    await _touch_sources(session, asset_id, plain, source)


def _apply_state(row: Asset, state: AssetState) -> None:
    row.name = state.name
    row.status = state.status
    row.owner_id = state.owner_id
    row.org_unit_id = state.org_unit_id
    row.location_id = state.location_id
    row.criticality = state.criticality
    row.attributes = dict(state.attributes)


def _event(name: str, ctx: AuthContext, payload: dict[str, Any]) -> events.DomainEvent:
    return events.DomainEvent(name=name, payload=payload, actor_id=ctx.principal_id, source=ctx.source)


def _reject_confidential_writes(
    ctx: AuthContext, reg: TypeRegistry, type_key: str, attributes: dict[str, Any], row: Asset | None
) -> dict[str, Any]:
    """Callers without confidential read access cannot set confidential values; their nulls are ignored
    (a client echoing a redacted ``null`` back must not wipe the stored value)."""
    confidential = reg.confidential_fields(type_key) & set(attributes)
    if not confidential:
        return attributes
    allowed = (
        ctx.has_unscoped(CONFIDENTIAL_READ)
        or (row is not None and can_read_confidential(ctx, reg, row))
        or (row is None and ctx.has(CONFIDENTIAL_READ))
    )
    if allowed:
        return attributes
    written = sorted(k for k in confidential if attributes[k] is not None)
    if written:
        raise Forbidden(
            f"writing confidential fields needs {CONFIDENTIAL_READ}: {', '.join(written)}",
            missing=[CONFIDENTIAL_READ],
        )
    return {k: v for k, v in attributes.items() if k not in confidential}


# ---------------------------------------------------------------------------
# Mutations
# ---------------------------------------------------------------------------


@dataclass
class WriteOptions:
    perm: str = "assets:write"
    source: str | None = None  # attribute source / history source; default ctx.source
    reason: str | None = None
    # Since 1.2: connector run that writes, history context, and an attribute source that differs from the
    # history source (the review queue keeps "connector:<id>" while the reviewer is the actor).
    run_id: str | None = None
    context: dict[str, Any] | None = None
    attribute_source: str | None = None
    attribute_source_for: frozenset[str] | None = None  # keys that get attribute_source (None = all)


async def create_asset(
    session: AsyncSession, ctx: AuthContext, data: Mapping[str, Any], opts: WriteOptions | None = None
) -> Asset:
    """``data`` follows ``AssetCreate`` (type_key, name, status, owner_id, ..., attributes, tags)."""
    opts = opts or WriteOptions()
    reg = await get_registry(session)
    type_key = str(data.get("type_key") or "")
    info = reg.types.get(type_key)
    if info is None:
        raise ValidationFailed(
            "unknown asset type", errors=[{"field": "type_key", "message": f"unknown type {type_key!r}"}]
        )
    if not info.enabled:
        raise ValidationFailed(
            "type is disabled",
            errors=[{"field": "type_key", "message": f"type {type_key!r} belongs to a disabled module"}],
        )
    if info.is_abstract:
        raise ValidationFailed(
            "type is abstract",
            errors=[{"field": "type_key", "message": f"type {type_key!r} is abstract; pick a subtype"}],
        )
    attrs_in = _reject_confidential_writes(ctx, reg, type_key, dict(data.get("attributes") or {}), None)
    attributes: dict[str, Any] = {}
    for f in reg.effective_fields(type_key):
        if f.definition.default is not None:
            attributes[f.name] = f.definition.default
    attributes.update({k: v for k, v in attrs_in.items() if v is not None})
    for k, v in attrs_in.items():
        if v is None and k not in reg.field_map(type_key):
            attributes[k] = None  # still reported as unknown
    tags, tag_errors = normalise_tags(data.get("tags") or [])
    state = AssetState(
        name=str(data.get("name") or ""),
        status=str(data.get("status") or default_status(reg, type_key)),
        owner_id=data.get("owner_id"),
        org_unit_id=data.get("org_unit_id"),
        location_id=data.get("location_id"),
        criticality=data.get("criticality"),
        attributes=attributes,
        tags=await _canonical_tags(session, tags),
    )
    state = await _validate_state(session, reg, type_key, state, None, base_errors=tag_errors)
    _require_scope(ctx, reg, opts.perm, type_key, state, "after the change")
    await _check_unique(session, reg, type_key, state, None)

    now = utcnow()
    row = Asset(
        type_key=type_key,
        created_at=now,
        updated_at=now,
        created_by=ctx.principal_id,
        updated_by=ctx.principal_id,
        version=1,
        search_text=build_search_text(reg, type_key, state.attributes, state.tags),
    )
    _apply_state(row, state)
    await _set_tags(session, row, state.tags)
    await _module_validation(session, reg, type_key, row)
    session.add(row)
    await session.flush()
    diff = state_diff(None, state)
    source = opts.source or ctx.source
    await _write_sources(session, row.id, [source_key(k) for k in diff], [], source, opts)
    await history.record(
        session,
        ctx,
        entity_type="asset",
        entity_id=row.id,
        asset_id=row.id,
        action="created",
        diff={"type_key": {"old": None, "new": type_key}, **diff},
        reason=opts.reason or data.get("reason"),
        source=source,
        context=opts.context,
    )
    events.stage(session, _event("asset.created", ctx, {"asset_id": row.id, "type_key": type_key}))
    return row


async def patch_asset(
    session: AsyncSession,
    ctx: AuthContext,
    asset_id: str,
    expected_version: int | None,
    data: Mapping[str, Any],
    opts: WriteOptions | None = None,
    *,
    row: Asset | None = None,
) -> Asset:
    """``data`` holds only the keys present in the request (``AssetPatch``).

    Attributes merge (null deletes a key); tags replace the current set.
    """
    opts = opts or WriteOptions()
    reg = await get_registry(session)
    if row is None:
        row = await load_asset(session, ctx, asset_id, reg=reg, for_update=True)
    if expected_version is None:
        raise PreconditionRequired("the current version is required (If-Match)")
    check_version(row, expected_version)
    if row.deleted_at is not None:
        raise Conflict("asset is deleted; restore it first")
    before = AssetState.of(row)
    _require_scope(ctx, reg, opts.perm, row.type_key, before, "before the change")

    after = dataclasses.replace(before, attributes=dict(before.attributes))
    tag_errors: list[dict[str, Any]] = []
    for key in CORE_KEYS:
        if key in data:
            value = data[key]
            if key in ("name", "status") and value is None:
                tag_errors.append({"field": key, "message": "must not be null"})
                continue
            setattr(after, key, value)
    if "attributes" in data and data["attributes"] is not None:
        patch = _reject_confidential_writes(ctx, reg, row.type_key, dict(data["attributes"]), row)
        for k, v in patch.items():
            if v is None:
                after.attributes.pop(k, None)
            else:
                after.attributes[k] = v
    if "tags" in data and data["tags"] is not None:
        tags, errs = normalise_tags(data["tags"])
        tag_errors += errs
        after.tags = await _canonical_tags(session, tags)
    after = await _validate_state(session, reg, row.type_key, after, row.id, base_errors=tag_errors)
    _require_scope(ctx, reg, opts.perm, row.type_key, after, "after the change")
    diff = state_diff(before, after)
    if not diff:
        return row
    changed_attrs = [source_key(k) for k in diff if k.startswith("attributes.")]
    await _check_unique(session, reg, row.type_key, after, row.id, changed_attrs)

    _apply_state(row, after)
    if "tags" in diff:
        await _set_tags(session, row, after.tags)
    await _module_validation(session, reg, row.type_key, row)
    row.search_text = build_search_text(reg, row.type_key, after.attributes, after.tags)
    row.version += 1
    row.updated_at = utcnow()
    row.updated_by = ctx.principal_id
    await session.flush()
    source = opts.source or ctx.source
    present = [source_key(k) for k, v in diff.items() if not is_empty(v["new"])]
    removed = [source_key(k) for k, v in diff.items() if is_empty(v["new"])]
    await _write_sources(session, row.id, present, removed, source, opts)
    await history.record(
        session,
        ctx,
        entity_type="asset",
        entity_id=row.id,
        asset_id=row.id,
        action="updated",
        diff=diff,
        reason=opts.reason or data.get("reason"),
        source=source,
        context=opts.context,
    )
    events.stage(
        session,
        _event(
            "asset.updated",
            ctx,
            {"asset_id": row.id, "type_key": row.type_key, "changes": sorted(diff), "version": row.version},
        ),
    )
    return row


async def delete_asset(
    session: AsyncSession,
    ctx: AuthContext,
    asset_id: str,
    *,
    reason: str | None = None,
    perm: str = "assets:delete",
    row: Asset | None = None,
) -> Asset:
    reg = await get_registry(session)
    row = row or await load_asset(session, ctx, asset_id, reg=reg, for_update=True)
    if row.deleted_at is not None:
        return row
    _require_scope(ctx, reg, perm, row.type_key, AssetState.of(row), "")
    now = utcnow()
    row.deleted_at = now
    row.updated_at = now
    row.updated_by = ctx.principal_id
    row.version += 1
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="asset",
        entity_id=row.id,
        asset_id=row.id,
        action="deleted",
        diff={"deleted_at": {"old": None, "new": now.isoformat()}},
        reason=reason,
    )
    events.stage(session, _event("asset.deleted", ctx, {"asset_id": row.id, "type_key": row.type_key}))
    return row


async def restore_asset(
    session: AsyncSession, ctx: AuthContext, asset_id: str, *, reason: str | None = None
) -> Asset:
    reg = await get_registry(session)
    row = await load_asset(session, ctx, asset_id, reg=reg, for_update=True)
    if row.deleted_at is None:
        return row
    state = AssetState.of(row)
    _require_scope(ctx, reg, "assets:delete", row.type_key, state, "")
    await _check_unique(session, reg, row.type_key, state, row.id)
    old = row.deleted_at
    row.deleted_at = None
    row.updated_at = utcnow()
    row.updated_by = ctx.principal_id
    row.version += 1
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="asset",
        entity_id=row.id,
        asset_id=row.id,
        action="restored",
        diff={"deleted_at": {"old": old.isoformat(), "new": None}},
        reason=reason,
    )
    events.stage(session, _event("asset.restored", ctx, {"asset_id": row.id, "type_key": row.type_key}))
    return row


async def purge_asset(
    session: AsyncSession, ctx: AuthContext, settings: Settings, asset_id: str, *, reason: str | None = None
) -> None:
    """Hard delete of a soft-deleted asset (``assets:purge`` + recent re-authentication)."""
    from assetra.core.auth.reauth import require_recent_auth

    reg = await get_registry(session)
    row = await load_asset(session, ctx, asset_id, reg=reg, for_update=True)
    state = AssetState.of(row)
    type_key = row.type_key
    _require_scope(ctx, reg, "assets:purge", type_key, state, "")
    if row.deleted_at is None:
        raise Conflict("only deleted assets can be purged; delete it first")
    require_recent_auth(ctx, settings)
    rels = (
        await session.scalars(
            select(Relation).where((Relation.from_id == row.id) | (Relation.to_id == row.id))
        )
    ).all()
    for rel in rels:
        await history.record(
            session,
            ctx,
            entity_type="relation",
            entity_id=rel.id,
            asset_id=rel.from_id,
            action="deleted",
            diff=relation_event_diff(rel),
            reason="asset purged",
        )
        await session.delete(rel)
    await session.flush()  # relations first: the asset delete would cascade them away in the database
    snapshot = {"type_key": type_key, **state.flat()}
    snapshot = {k: v for k, v in snapshot.items() if k.split(".", 1)[0] != "attributes"}
    await session.delete(row)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="asset",
        entity_id=asset_id,
        asset_id=asset_id,
        action="purged",
        severity="high",
        diff={k: {"old": v, "new": None} for k, v in snapshot.items() if not is_empty(v)},
        reason=reason,
    )
    events.stage(session, _event("asset.purged", ctx, {"asset_id": asset_id, "type_key": type_key}))


def relation_event_diff(rel: Relation) -> dict[str, Any]:
    """Diff stored on relation events. ``from_id``/``to_id`` let the history of either asset find it."""
    return {
        "type_key": rel.type_key,
        "from_id": rel.from_id,
        "to_id": rel.to_id,
        "attributes": rel.attributes or {},
        "valid_from": rel.valid_from.isoformat() if rel.valid_from else None,
        "valid_to": rel.valid_to.isoformat() if rel.valid_to else None,
    }


async def refresh_search_text(session: AsyncSession, asset_ids: Iterable[str]) -> None:
    """Recompute ``search_text`` (e.g. after a tag rename); no version bump, no history."""
    reg = await get_registry(session)
    ids = list(asset_ids)
    for i in range(0, len(ids), 500):
        rows = (await session.scalars(select(Asset).where(Asset.id.in_(ids[i : i + 500])))).all()
        for row in rows:
            row.search_text = build_search_text(
                reg, row.type_key, row.attributes or {}, [t.name for t in row.tags]
            )
    await session.flush()


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


async def serialize_assets(
    session: AsyncSession, ctx: AuthContext, rows: Sequence[Asset], reg: TypeRegistry | None = None
) -> list[dict[str, Any]]:
    """``Asset`` dicts (contract shape); refs loaded in batches, confidential fields redacted."""
    reg = reg or await get_registry(session)
    if not rows:
        return []
    owner_ids = {r.owner_id for r in rows if r.owner_id}
    org_ids = {r.org_unit_id for r in rows if r.org_unit_id}
    loc_ids = {r.location_id for r in rows if r.location_id}
    asset_ids = [r.id for r in rows]
    owners = (
        {p.id: p for p in (await session.scalars(select(Principal).where(Principal.id.in_(owner_ids)))).all()}
        if owner_ids
        else {}
    )
    orgs = (
        {o.id: o for o in (await session.scalars(select(OrgUnit).where(OrgUnit.id.in_(org_ids)))).all()}
        if org_ids
        else {}
    )
    locs: dict[str, tuple[str, str]] = {}
    if loc_ids:
        for lid, lname in (
            await session.execute(select(Asset.id, Asset.name).where(Asset.id.in_(loc_ids)))
        ).all():
            locs[lid] = (lid, lname)
    sources = await field_provenance(session, asset_ids)
    stale = await stale_flags(session, asset_ids)
    out = []
    for r in rows:
        info = reg.types.get(r.type_key)
        attributes = dict(r.attributes or {})
        redacted: list[str] = []
        if not can_read_confidential(ctx, reg, r):
            for name in sorted(reg.confidential_fields(r.type_key)):
                if name in attributes:
                    attributes[name] = None
                    redacted.append(name)
        owner = owners.get(r.owner_id) if r.owner_id else None
        org = orgs.get(r.org_unit_id) if r.org_unit_id else None
        loc = locs.get(r.location_id) if r.location_id else None
        out.append(
            {
                "id": r.id,
                "type_key": r.type_key,
                "type_name": info.name if info else r.type_key,
                "name": r.name,
                "status": r.status,
                "owner": (
                    {
                        "id": owner.id,
                        "display_name": owner.display_name,
                        "email": owner.email,
                        "kind": owner.kind,
                    }
                    if owner
                    else None
                ),
                "org_unit": {"id": org.id, "name": org.name} if org else None,
                "location": {"id": loc[0], "name": loc[1]} if loc else None,
                "criticality": r.criticality,
                "attributes": attributes,
                "redacted_fields": redacted,
                "sources": sources.get(r.id, {}),
                "stale": stale.get(r.id, False),
                "tags": [{"id": t.id, "name": t.name, "colour": t.colour} for t in r.tags],
                "created_at": r.created_at,
                "updated_at": r.updated_at,
                "created_by": r.created_by,
                "updated_by": r.updated_by,
                "version": r.version,
                "deleted_at": r.deleted_at,
            }
        )
    return out


async def field_provenance(session: AsyncSession, asset_ids: Sequence[str]) -> dict[str, dict[str, Any]]:
    """``FieldProvenance`` per asset and field key (contract "Asset provenance")."""
    from assetra.core.models import ConnectorInstance

    rows: list[AttributeSource] = []
    for i in range(0, len(asset_ids), 500):
        chunk = list(asset_ids[i : i + 500])
        rows.extend(
            (await session.scalars(select(AttributeSource).where(AttributeSource.asset_id.in_(chunk)))).all()
        )
    connector_ids = {r.source.split(":", 1)[1] for r in rows if r.source.startswith("connector:")}
    lockers = {r.locked_by for r in rows if r.locked_by}
    instances: dict[str, dict[str, str]] = {}
    if connector_ids:
        for cid, cname, ckind in (
            await session.execute(
                select(ConnectorInstance.id, ConnectorInstance.name, ConnectorInstance.kind).where(
                    ConnectorInstance.id.in_(connector_ids)
                )
            )
        ).all():
            instances[cid] = {"id": cid, "name": cname, "kind": ckind}
    people: dict[str, dict[str, Any]] = {}
    if lockers:
        for p in (await session.scalars(select(Principal).where(Principal.id.in_(lockers)))).all():
            people[p.id] = {"id": p.id, "display_name": p.display_name, "email": p.email, "kind": p.kind}
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        connector = instances.get(r.source.split(":", 1)[1]) if r.source.startswith("connector:") else None
        out.setdefault(r.asset_id, {})[r.field] = {
            "source": r.source,
            "observed_at": r.observed_at,
            "locked": r.locked,
            "connector": connector,
            "run_id": r.run_id,
            "locked_by": people.get(r.locked_by) if r.locked_by else None,
            "locked_at": r.locked_at,
            "lock_reason": r.lock_reason,
        }
    return out


async def stale_flags(session: AsyncSession, asset_ids: Sequence[str]) -> dict[str, bool]:
    """``Asset.stale``: linked to connectors and every link is stale (one grouped query per chunk)."""
    from sqlalchemy import case

    from assetra.core.models import ConnectorLink

    out: dict[str, bool] = {}
    for i in range(0, len(asset_ids), 500):
        chunk = list(asset_ids[i : i + 500])
        fresh = func.sum(case((ConnectorLink.stale.is_(False), 1), else_=0))
        for aid, total, fresh_count in (
            await session.execute(
                select(ConnectorLink.asset_id, func.count(), fresh)
                .where(ConnectorLink.asset_id.in_(chunk))
                .group_by(ConnectorLink.asset_id)
            )
        ).all():
            out[aid] = bool(total) and not fresh_count
    return out


ALWAYS_FIELDS = ("id", "type_key", "version")


def parse_fields(raw: str | None) -> list[str] | None:
    if raw is None or not raw.strip():
        return None
    return [f.strip() for f in raw.split(",") if f.strip()]


def sparse(item: dict[str, Any], fields: list[str]) -> dict[str, Any]:
    """Keep ``fields`` (``attr.<f>`` selects single attributes) plus id, type_key, version."""
    out = {k: item[k] for k in ALWAYS_FIELDS}
    if "stale" in item:
        out["stale"] = item["stale"]
    attrs: list[str] = []
    for f in fields:
        if f.startswith("attr."):
            attrs.append(f[5:])
        elif f in item:
            out[f] = item[f]
    if attrs and "attributes" not in out:
        out["attributes"] = {a: item["attributes"][a] for a in attrs if a in item["attributes"]}
        out["redacted_fields"] = [a for a in item["redacted_fields"] if a in attrs]
    return out


def iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json_default(o: Any) -> Any:
    if isinstance(o, datetime):
        return iso_z(o)
    raise TypeError(type(o).__name__)


def dumps(value: Any) -> str:
    """JSON text with datetimes as ISO 8601 UTC ``Z`` strings (exports, stored responses)."""
    return json.dumps(value, default=_json_default, ensure_ascii=False, separators=(",", ":"))


def json_safe(value: Any) -> Any:
    return json.loads(dumps(value))
