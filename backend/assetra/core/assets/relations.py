"""Relations between assets, impact graph and the per-asset history.

Direction convention: **from depends on to**. Impact analysis walks outgoing edges for dependencies and
incoming edges for dependents.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.assets.service import (
    CONFIDENTIAL_READ,
    AssetState,
    can_on_state,
    can_read_confidential,
    load_asset,
    read_filter,
    relation_event_diff,
)
from assetra.core.db import utcnow
from assetra.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from assetra.core.models import Asset, ChangeEvent, Relation
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import RelationTypeInfo, TypeRegistry, get_registry

MAX_DEPTH = 6
_CHUNK = 500


def _event(name: str, ctx: AuthContext, payload: dict[str, Any]) -> events.DomainEvent:
    return events.DomainEvent(name=name, payload=payload, actor_id=ctx.principal_id, source=ctx.source)


def relation_view(
    reg: TypeRegistry,
    rel: Relation,
    asset_id: str,
    other: Asset,
    reported_by: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    rt = reg.relation_types.get(rel.type_key)
    out = rel.from_id == asset_id
    label = (rt.name if out else rt.inverse_name) if rt else rel.type_key
    return {
        "id": rel.id,
        "type_key": rel.type_key,
        "label": label,
        "direction": "out" if out else "in",
        "other": {"id": other.id, "name": other.name, "type_key": other.type_key, "status": other.status},
        "attributes": rel.attributes or {},
        "valid_from": rel.valid_from,
        "valid_to": rel.valid_to,
        "created_at": rel.created_at,
        "origin": "connector" if rel.origin else "manual",
        "reported_by": reported_by or [],
    }


async def reporters(session: AsyncSession, relation_ids: Sequence[str]) -> dict[str, list[dict[str, str]]]:
    """Connector instances currently reporting each relation (``RelationView.reported_by``)."""
    from assetra.core.models import ConnectorInstance, RelationSource

    out: dict[str, list[dict[str, str]]] = {}
    ids = list(relation_ids)
    for i in range(0, len(ids), _CHUNK):
        rows = (
            await session.execute(
                select(RelationSource.relation_id, ConnectorInstance.id, ConnectorInstance.name)
                .join(ConnectorInstance, ConnectorInstance.id == RelationSource.instance_id)
                .where(RelationSource.relation_id.in_(ids[i : i + _CHUNK]))
                .order_by(ConnectorInstance.name)
            )
        ).all()
        for rid, cid, cname in rows:
            out.setdefault(rid, []).append({"id": cid, "name": cname})
    return out


async def list_relations(session: AsyncSession, ctx: AuthContext, asset_id: str) -> list[dict[str, Any]]:
    """Relations of a visible asset whose other end is visible and not deleted."""
    reg = await get_registry(session)
    await load_asset(session, ctx, asset_id, reg=reg)
    rels = (
        await session.scalars(
            select(Relation)
            .where(or_(Relation.from_id == asset_id, Relation.to_id == asset_id))
            .order_by(Relation.type_key, Relation.created_at)
        )
    ).all()
    other_ids = {r.to_id if r.from_id == asset_id else r.from_id for r in rels}
    others: dict[str, Asset] = {}
    if other_ids:
        stmt = select(Asset).where(Asset.id.in_(other_ids), Asset.deleted_at.is_(None))
        scope = read_filter(ctx, reg)
        if scope is not None:
            stmt = stmt.where(scope)
        others = {a.id: a for a in (await session.scalars(stmt)).all()}
    reported = await reporters(session, [r.id for r in rels])
    out = []
    for r in rels:
        other = others.get(r.to_id if r.from_id == asset_id else r.from_id)
        if other is not None:
            out.append(relation_view(reg, r, asset_id, other, reported.get(r.id)))
    return out


def _type_allowed(reg: TypeRegistry, type_key: str, allowed: list[str]) -> bool:
    return not allowed or reg.is_a(type_key, allowed)


async def _check_cardinality(session: AsyncSession, rt: RelationTypeInfo, from_id: str, to_id: str) -> None:
    async def count(*conds: Any) -> int:
        return int(
            await session.scalar(
                select(func.count()).select_from(Relation).where(Relation.type_key == rt.key, *conds)
            )
            or 0
        )

    # one_to_many: one "from" relates to many "to"; each "to" has a single "from" (and vice versa).
    if rt.cardinality in ("one_to_one", "many_to_one") and await count(Relation.from_id == from_id):
        raise Conflict(
            f"{rt.key} is {rt.cardinality}: the source already has a {rt.name!r} relation",
            errors=[{"field": "type_key", "message": "cardinality exceeded on the source side"}],
        )
    if rt.cardinality in ("one_to_one", "one_to_many") and await count(Relation.to_id == to_id):
        raise Conflict(
            f"{rt.key} is {rt.cardinality}: the target already has a {rt.inverse_name!r} relation",
            errors=[{"field": "type_key", "message": "cardinality exceeded on the target side"}],
        )


async def create_relation(
    session: AsyncSession,
    ctx: AuthContext,
    asset_id: str,
    data: Mapping[str, Any],
    *,
    origin: str | None = None,
    context: dict[str, Any] | None = None,
) -> tuple[Relation, Asset]:
    """Create a relation from (``direction=out``) or to (``in``) ``asset_id``. Returns (relation, other)."""
    reg = await get_registry(session)
    asset = await load_asset(session, ctx, asset_id, reg=reg, include_deleted=False)
    if not can_on_state(ctx, reg, "assets:write", asset.type_key, AssetState.of(asset)):
        raise Forbidden("assets:write does not cover this asset", missing=["assets:write"])
    type_key = str(data.get("type_key") or "")
    rt = reg.relation_types.get(type_key)
    errors: list[dict[str, Any]] = []
    if rt is None or not rt.enabled:
        raise ValidationFailed(
            "unknown relation type",
            errors=[{"field": "type_key", "message": f"unknown relation type {type_key!r}"}],
        )
    target_id = str(data.get("target_id") or "")
    try:
        other = await load_asset(session, ctx, target_id, reg=reg, include_deleted=False)
    except NotFound:
        raise ValidationFailed(
            "target not found", errors=[{"field": "target_id", "message": "asset does not exist"}]
        ) from None
    if other.id == asset.id:
        raise ValidationFailed(
            "self relation", errors=[{"field": "target_id", "message": "an asset cannot relate to itself"}]
        )
    direction = data.get("direction") or "out"
    src, dst = (asset, other) if direction == "out" else (other, asset)
    if not _type_allowed(reg, src.type_key, rt.from_types):
        errors.append(
            {
                "field": "target_id" if direction == "in" else "type_key",
                "message": f"{rt.key} must start at {', '.join(rt.from_types)}, not {src.type_key}",
            }
        )
    if not _type_allowed(reg, dst.type_key, rt.to_types):
        errors.append(
            {
                "field": "target_id" if direction == "out" else "type_key",
                "message": f"{rt.key} must point to {', '.join(rt.to_types)}, not {dst.type_key}",
            }
        )
    valid_from: datetime | None = data.get("valid_from")
    valid_to: datetime | None = data.get("valid_to")
    if valid_from and valid_to and valid_from > valid_to:
        errors.append({"field": "valid_to", "message": "must not be before valid_from"})
    attributes = data.get("attributes") or {}
    if not isinstance(attributes, dict):
        errors.append({"field": "attributes", "message": "must be an object"})
    if errors:
        raise ValidationFailed("invalid relation", errors=errors)
    duplicate = await session.scalar(
        select(Relation.id).where(
            Relation.type_key == rt.key, Relation.from_id == src.id, Relation.to_id == dst.id
        )
    )
    if duplicate:
        raise Conflict("this relation already exists", relation_id=duplicate)
    await _check_cardinality(session, rt, src.id, dst.id)
    rel = Relation(
        type_key=rt.key,
        from_id=src.id,
        to_id=dst.id,
        attributes=attributes,
        valid_from=valid_from,
        valid_to=valid_to,
        created_at=utcnow(),
        created_by=ctx.principal_id,
        origin=origin,
    )
    session.add(rel)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="relation",
        entity_id=rel.id,
        asset_id=rel.from_id,
        action="created",
        diff=relation_event_diff(rel),
        reason=data.get("reason"),
        context=context,
    )
    events.stage(
        session,
        _event(
            "relation.added",
            ctx,
            {"relation_id": rel.id, "type_key": rt.key, "from_id": src.id, "to_id": dst.id},
        ),
    )
    return rel, other


async def delete_relation(
    session: AsyncSession,
    ctx: AuthContext,
    relation_id: str,
    *,
    reason: str | None,
    context: dict[str, Any] | None = None,
) -> None:
    reg = await get_registry(session)
    rel = await session.get(Relation, relation_id)
    if rel is None:
        raise NotFound(f"relation {relation_id} not found")
    ends = []
    for end_id in (rel.from_id, rel.to_id):
        try:
            ends.append(await load_asset(session, ctx, end_id, reg=reg))
        except NotFound:
            raise NotFound(f"relation {relation_id} not found") from None
    if not any(can_on_state(ctx, reg, "assets:write", a.type_key, AssetState.of(a)) for a in ends):
        raise Forbidden("assets:write does not cover either end of this relation", missing=["assets:write"])
    diff = relation_event_diff(rel)
    await session.delete(rel)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="relation",
        entity_id=relation_id,
        asset_id=diff["from_id"],
        action="deleted",
        diff=diff,
        reason=reason,
        context=context,
    )
    events.stage(
        session,
        _event(
            "relation.removed",
            ctx,
            {
                "relation_id": relation_id,
                "type_key": diff["type_key"],
                "from_id": diff["from_id"],
                "to_id": diff["to_id"],
            },
        ),
    )


# ---------------------------------------------------------------------------
# Impact
# ---------------------------------------------------------------------------


@dataclass
class _Node:
    asset: Asset
    side: str
    depth: int


async def impact(session: AsyncSession, ctx: AuthContext, asset_id: str, depth: int = 3) -> dict[str, Any]:
    """Dependencies (outgoing edges) and dependents (incoming edges) up to ``depth`` hops.

    Deleted assets, assets outside the caller's scope and relations whose ``valid_to`` lies in the past
    are left out; traversal does not continue through them.
    """
    if not 1 <= depth <= MAX_DEPTH:
        raise ValidationFailed(
            "invalid depth", errors=[{"field": "depth", "message": f"must be between 1 and {MAX_DEPTH}"}]
        )
    reg = await get_registry(session)
    root = await load_asset(session, ctx, asset_id, reg=reg)
    nodes: dict[str, _Node] = {root.id: _Node(root, "root", 0)}
    edges: dict[str, Relation] = {}
    scope = read_filter(ctx, reg)
    now = utcnow()

    for side, outgoing in (("dependency", True), ("dependent", False)):
        frontier = [root.id]
        for level in range(1, depth + 1):
            if not frontier:
                break
            found: list[Relation] = []
            for i in range(0, len(frontier), _CHUNK):
                chunk = frontier[i : i + _CHUNK]
                col = Relation.from_id if outgoing else Relation.to_id
                found.extend(
                    (
                        await session.scalars(
                            select(Relation).where(
                                col.in_(chunk), or_(Relation.valid_to.is_(None), Relation.valid_to >= now)
                            )
                        )
                    ).all()
                )
            next_ids = {r.to_id if outgoing else r.from_id for r in found}
            new_ids = [i for i in next_ids if i not in nodes]
            visible: dict[str, Asset] = {}
            for i in range(0, len(new_ids), _CHUNK):
                stmt = select(Asset).where(Asset.id.in_(new_ids[i : i + _CHUNK]), Asset.deleted_at.is_(None))
                if scope is not None:
                    stmt = stmt.where(scope)
                visible.update({a.id: a for a in (await session.scalars(stmt)).all()})
            frontier = []
            for aid, a in visible.items():
                nodes[aid] = _Node(a, side, level)
                frontier.append(aid)
            for r in found:
                if r.from_id in nodes and r.to_id in nodes:
                    edges[r.id] = r

    def label(rel: Relation) -> str:
        rt = reg.relation_types.get(rel.type_key)
        return rt.name if rt else rel.type_key

    return {
        "nodes": [
            {
                "id": n.asset.id,
                "name": n.asset.name,
                "type_key": n.asset.type_key,
                "status": n.asset.status,
                "criticality": n.asset.criticality,
                "side": n.side,
                "depth": n.depth,
            }
            for n in sorted(nodes.values(), key=lambda n: (n.depth, n.side, n.asset.name.lower()))
        ],
        "edges": [
            {"id": r.id, "type_key": r.type_key, "from_id": r.from_id, "to_id": r.to_id, "label": label(r)}
            for r in sorted(edges.values(), key=lambda r: r.id)
        ],
    }


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


@dataclass
class HistoryPage:
    items: list[dict[str, Any]]
    next_cursor: str | None
    total: int


def _redact_diff(diff: dict[str, Any], confidential: set[str]) -> dict[str, Any]:
    out = {}
    for k, v in diff.items():
        if k.startswith("attributes.") and k[len("attributes.") :] in confidential:
            out[k] = {"old": None, "new": None, "redacted": True}
        else:
            out[k] = v
    return out


def _confidential_anywhere(reg: TypeRegistry) -> set[str]:
    return {name for key in reg.types for name in reg.confidential_fields(key)}


async def audit_diffs(
    session: AsyncSession, ctx: AuthContext, rows: Sequence[ChangeEvent]
) -> list[dict[str, Any]]:
    """Diffs of ``rows`` as ``ctx`` may see them (audit log list and export).

    Confidential attribute values of asset events are redacted exactly like in the asset history for callers
    without ``assets.confidential:read`` on that asset. When the asset or its type no longer exists, every
    attribute that is confidential in any type is redacted. Stored rows (and the hash chain) are untouched.
    """
    if ctx.has_unscoped(CONFIDENTIAL_READ):
        return [ev.diff or {} for ev in rows]
    reg = await get_registry(session)
    ids = {ev.asset_id for ev in rows if ev.entity_type == "asset" and ev.asset_id}
    assets = (
        {a.id: a for a in (await session.scalars(select(Asset).where(Asset.id.in_(ids)))).all()}
        if ids
        else {}
    )
    fallback: set[str] | None = None
    out: list[dict[str, Any]] = []
    for ev in rows:
        diff = ev.diff or {}
        if ev.entity_type != "asset":
            out.append(diff)
            continue
        asset = assets.get(ev.asset_id or "")
        if asset is not None and asset.type_key in reg.types:
            confidential = (
                set() if can_read_confidential(ctx, reg, asset) else reg.confidential_fields(asset.type_key)
            )
        else:
            fallback = _confidential_anywhere(reg) if fallback is None else fallback
            confidential = fallback
        out.append(_redact_diff(diff, confidential))
    return out


async def asset_history(
    session: AsyncSession, ctx: AuthContext, asset_id: str, *, limit: int = 50, cursor: str | None = None
) -> HistoryPage:
    """Events of the asset and of relations touching it, newest first.

    ``history:read`` (within the asset's scope) shows all events, ``history.own:read`` only the caller's.
    Confidential attribute values in diffs are redacted for callers without confidential read access.
    """
    reg = await get_registry(session)
    row = await load_asset(session, ctx, asset_id, reg=reg)
    state = AssetState.of(row)
    if can_on_state(ctx, reg, "history:read", row.type_key, state):
        own_only = False
    elif can_on_state(ctx, reg, "history.own:read", row.type_key, state):
        own_only = True
    else:
        raise Forbidden("missing permission: history:read", missing=["history:read"])
    if not 1 <= limit <= 500:
        raise ValidationFailed(
            "invalid limit", errors=[{"field": "limit", "message": "must be between 1 and 500"}]
        )
    conds: list[Any] = [
        or_(
            ChangeEvent.asset_id == asset_id,
            and_(ChangeEvent.entity_type == "relation", ChangeEvent.diff["to_id"].as_string() == asset_id),
        )
    ]
    if own_only:
        conds.append(
            ChangeEvent.actor_id == ctx.principal_id if ctx.principal_id else ChangeEvent.id.is_(None)
        )
    total = int(await session.scalar(select(func.count()).select_from(ChangeEvent).where(*conds)) or 0)
    stmt = select(ChangeEvent).where(*conds)
    if cursor:
        try:
            before_id = int(cursor)
        except ValueError:
            raise ValidationFailed(
                "invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}]
            ) from None
        stmt = stmt.where(ChangeEvent.id < before_id)
    rows = list((await session.scalars(stmt.order_by(ChangeEvent.id.desc()).limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = str(rows[-1].id)
    confidential = set() if can_read_confidential(ctx, reg, row) else reg.confidential_fields(row.type_key)
    items = []
    for ev in rows:
        items.append(
            {
                "id": ev.id,
                "entity_type": ev.entity_type,
                "entity_id": ev.entity_id,
                "asset_id": ev.asset_id,
                "actor_id": ev.actor_id,
                "actor_name": ev.actor_name,
                "source": ev.source,
                "action": ev.action,
                "severity": "high" if ev.severity == "high" else "info",
                "diff": _redact_diff(ev.diff or {}, confidential)
                if ev.entity_type == "asset"
                else ev.diff or {},
                "reason": ev.reason,
                "at": ev.at,
                "context": ev.context,
            }
        )
    return HistoryPage(items=items, next_cursor=next_cursor, total=total)
