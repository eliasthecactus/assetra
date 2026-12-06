"""Review queue: proposals of instances in ``propose`` mode (list, read, accept, reject, bulk)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, events, history
from assetra.core.assets import relations as relation_service
from assetra.core.assets import service as asset_service
from assetra.core.connectors import kinds
from assetra.core.connectors.engine.planner import Normalised, Planner, Snap
from assetra.core.connectors.engine.run import relation_from_json
from assetra.core.connectors.runs import decode_cursor, encode_cursor, like_escape
from assetra.core.connectors.sdk import AssetRef, ExternalObject, MatchRef, ObjectRef
from assetra.core.errors import AssetraError, Conflict, NotFound, ValidationFailed
from assetra.core.models import (
    Asset,
    ConnectorInstance,
    ConnectorLink,
    ConnectorProposal,
    Relation,
    RelationSource,
)
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import TypeRegistry, get_registry

if TYPE_CHECKING:
    from assetra.core.modules import ModuleManager

OVERRIDE_KEYS = (
    "name",
    "status",
    "owner_id",
    "org_unit_id",
    "location_id",
    "criticality",
    "attributes",
    "tags",
)


# ---------------------------------------------------------------------------
# Visibility
# ---------------------------------------------------------------------------


def _readable_types(ctx: AuthContext, reg: TypeRegistry) -> list[str]:
    """Types whose assets the caller can read without further scope conditions (create proposals)."""
    return [
        t
        for t in reg.types
        if ctx.can_on_asset(
            "assets:read", type_lineage=reg.lineage(t), org_unit_id=None, location_id=None, tag_names=()
        )
    ]


def visibility(ctx: AuthContext, reg: TypeRegistry) -> Any:
    types = _readable_types(ctx, reg)
    pred = asset_service.read_filter(ctx, reg)
    target_ids = select(Asset.id)
    if pred is not None:
        target_ids = target_ids.where(pred)
    create = (
        and_(ConnectorProposal.kind == "create", ConnectorProposal.type_key.in_(types)) if types else false()
    )
    link = and_(ConnectorProposal.kind == "link", ConnectorProposal.target_asset_id.in_(target_ids))
    return or_(create, link)


async def get_visible(
    session: AsyncSession, ctx: AuthContext, proposal_id: str, *, for_update: bool = False
) -> ConnectorProposal:
    reg = await get_registry(session)
    stmt = select(ConnectorProposal).where(ConnectorProposal.id == proposal_id, visibility(ctx, reg))
    if for_update:
        stmt = stmt.with_for_update()
    row = (await session.scalars(stmt)).first()
    if row is None:
        raise NotFound(f"proposal {proposal_id!r} not found")
    return row


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


def _planner(
    mm: ModuleManager, reg: TypeRegistry, inst: ConnectorInstance, instances: Mapping[str, tuple[bool, str]]
) -> Planner | None:
    kind = kinds.get_kind(mm, inst.kind)
    if kind is None:
        return None
    return Planner(reg=reg, kind=kind, inst=inst, instances=instances)


def _norm(planner: Planner, p: ConnectorProposal) -> Normalised | None:
    target = planner.kind.target(p.type_key)
    if target is None:
        return None
    payload = p.payload or {}
    obj = ExternalObject(
        type_key=p.type_key,
        external_id=p.external_id,
        fields=dict(payload.get("fields") or {}),
        asset_id=payload.get("asset_id"),
        match=dict(payload.get("match") or {}),
    )
    return Normalised(obj, target, dict(obj.fields), dict(obj.match), p.payload_hash)


async def _instances(session: AsyncSession) -> dict[str, tuple[bool, str]]:
    return {
        i: (bool(e), k)
        for i, e, k in (
            await session.execute(
                select(ConnectorInstance.id, ConnectorInstance.enabled, ConnectorInstance.kind)
            )
        ).all()
    }


async def _resolve_other(
    session: AsyncSession, reg: TypeRegistry, inst_id: str, target: ObjectRef | AssetRef | MatchRef
) -> Asset | None:
    if isinstance(target, ObjectRef):
        asset_id = await session.scalar(
            select(ConnectorLink.asset_id).where(
                ConnectorLink.instance_id == inst_id,
                ConnectorLink.type_key == target.type_key,
                ConnectorLink.external_id == target.external_id,
            )
        )
    elif isinstance(target, AssetRef):
        asset_id = target.asset_id
    else:
        if target.type_key not in reg.types or target.value in (None, ""):
            return None
        col: Any = Asset.name if target.field == "name" else Asset.attributes[target.field].as_string()
        ids = (
            await session.scalars(
                select(Asset.id)
                .where(
                    Asset.type_key.in_(reg.expand_types([target.type_key])),
                    Asset.deleted_at.is_(None),
                    func.lower(col) == str(target.value).lower(),
                )
                .limit(2)
            )
        ).all()
        asset_id = ids[0] if len(ids) == 1 else None
    if asset_id is None:
        return None
    row = await session.get(Asset, asset_id)
    return row if row is not None and row.deleted_at is None else None


def _other_label(target: ObjectRef | AssetRef | MatchRef) -> tuple[str, str]:
    if isinstance(target, ObjectRef):
        return target.external_id, target.type_key
    if isinstance(target, AssetRef):
        return target.asset_id, ""
    return str(target.value), target.type_key


async def proposals_out(
    session: AsyncSession, ctx: AuthContext, mm: ModuleManager, rows: Sequence[ConnectorProposal]
) -> list[dict[str, Any]]:
    from assetra.core.jobs.service import principal_refs

    if not rows:
        return []
    reg = await get_registry(session)
    insts = {
        i.id: i
        for i in (
            await session.scalars(
                select(ConnectorInstance).where(ConnectorInstance.id.in_({r.instance_id for r in rows}))
            )
        ).all()
    }
    all_instances = await _instances(session)
    planners = {i: _planner(mm, reg, inst, all_instances) for i, inst in insts.items()}
    targets = {
        a.id: a
        for a in (
            await session.scalars(
                select(Asset).where(Asset.id.in_({r.target_asset_id for r in rows if r.target_asset_id}))
            )
        ).all()
    }
    refs = await principal_refs(session, (r.decided_by for r in rows))
    confidential_all = ctx.has_unscoped(asset_service.CONFIDENTIAL_READ)
    out = []
    for p in rows:
        inst = insts.get(p.instance_id)
        planner = planners.get(p.instance_id)
        target = targets.get(p.target_asset_id) if p.target_asset_id else None
        payload = p.payload or {}
        values = dict(payload.get("fields") or {})
        changes: dict[str, Any] = {}
        norm = _norm(planner, p) if planner is not None else None
        if planner is not None and norm is not None:
            if p.kind == "create":
                _, changes, _ = planner.create_data(norm)
            elif target is not None and target.deleted_at is None:
                sources = await planner.sources_of(session, target.id)
                others = await planner.live_others(session, target.id, sources.values())
                _, changes, _, _ = planner.merge(norm, Snap.of(target), sources, others)
        confidential = reg.confidential_fields(p.type_key) if p.type_key in reg.types else set()
        if confidential_all:
            hidden: set[str] = set()
        elif p.kind == "link" and target is not None:
            hidden = set() if asset_service.can_read_confidential(ctx, reg, target) else confidential
        else:
            hidden = confidential
        redacted = sorted(k for k in hidden if k in values)
        for k in redacted:
            values[k] = None
        for key in list(changes):
            attr = key[len("attributes.") :] if key.startswith("attributes.") else None
            if attr is not None and attr in hidden:
                changes[key] = {"old": None, "new": None, "redacted": True}
        rels = []
        for raw in payload.get("relations") or []:
            rel = relation_from_json(raw)
            other = await _resolve_other(session, reg, p.instance_id, rel.target)
            label, tkey = _other_label(rel.target)
            rels.append(
                {
                    "type_key": rel.type_key,
                    "direction": rel.direction,
                    "other": {
                        "id": other.id if other else None,
                        "name": other.name if other else label,
                        "type_key": other.type_key if other else tkey,
                    },
                    "resolvable": other is not None,
                }
            )
        info = reg.types.get(p.type_key)
        out.append(
            {
                "id": p.id,
                "connector": {
                    "id": p.instance_id,
                    "name": inst.name if inst else p.instance_id,
                    "kind": inst.kind if inst else "",
                },
                "kind": p.kind,
                "status": p.status,
                "type_key": p.type_key,
                "type_name": info.name if info else p.type_key,
                "external_id": p.external_id,
                "name": target.name if p.kind == "link" and target is not None else p.name,
                "target": {
                    "id": target.id,
                    "name": target.name,
                    "type_key": target.type_key,
                    "status": target.status,
                }
                if p.kind == "link" and target is not None
                else None,
                "matched_by": list(p.matched_by) if p.matched_by is not None else None,
                "values": values,
                "changes": changes,
                "relations": rels,
                "redacted_fields": redacted,
                "context": dict(payload.get("context") or {}),
                "first_run_id": p.first_run_id,
                "last_run_id": p.last_run_id,
                "created_at": p.created_at,
                "updated_at": p.updated_at,
                "decided_by": refs.get(p.decided_by) if p.decided_by else None,
                "decided_at": p.decided_at,
                "decision_comment": p.decision_comment,
                "result_asset_id": p.result_asset_id,
            }
        )
    return out


async def list_proposals(
    session: AsyncSession,
    ctx: AuthContext,
    mm: ModuleManager,
    *,
    status: str | None,
    connector_id: str | None,
    type_key: str | None,
    kind: str | None,
    q: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    reg = await get_registry(session)
    conds: list[Any] = [visibility(ctx, reg)]
    status = status or "open"
    if status != "all":
        conds.append(ConnectorProposal.status == status)
    if connector_id:
        conds.append(ConnectorProposal.instance_id == connector_id)
    if type_key:
        conds.append(ConnectorProposal.type_key == type_key)
    if kind:
        conds.append(ConnectorProposal.kind == kind)
    if q:
        pattern = "%" + like_escape(q.lower()) + "%"
        conds.append(
            or_(
                func.lower(ConnectorProposal.name).like(pattern, escape="\\"),
                func.lower(ConnectorProposal.external_id).like(pattern, escape="\\"),
            )
        )
    total = int(await session.scalar(select(func.count()).select_from(ConnectorProposal).where(*conds)) or 0)
    after = decode_cursor(cursor, "p:")
    stmt = select(ConnectorProposal).where(*conds)
    if after:
        stmt = stmt.where(ConnectorProposal.id < after)
    rows = list((await session.scalars(stmt.order_by(ConnectorProposal.id.desc()).limit(limit + 1))).all())
    nxt = encode_cursor(f"p:{rows[limit - 1].id}") if len(rows) > limit else None
    return {"items": await proposals_out(session, ctx, mm, rows[:limit]), "next_cursor": nxt, "total": total}


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------


def _decision_history_diff(p: ConnectorProposal, old: str) -> dict[str, Any]:
    return {
        "status": {"old": old, "new": p.status},
        "kind": p.kind,
        "type_key": p.type_key,
        "external_id": p.external_id,
    }


async def accept(
    session: AsyncSession,
    ctx: AuthContext,
    mm: ModuleManager,
    proposal_id: str,
    *,
    overrides: Mapping[str, Any] | None = None,
    reason: str | None = None,
) -> tuple[ConnectorProposal, Asset]:
    p = await get_visible(session, ctx, proposal_id, for_update=True)
    if p.status != "open":
        raise Conflict(f"the proposal is already {p.status}")
    inst = await session.get(ConnectorInstance, p.instance_id)
    if inst is None:
        raise NotFound(f"proposal {proposal_id!r} not found")
    reg = await get_registry(session)
    planner = _planner(mm, reg, inst, await _instances(session))
    norm = _norm(planner, p) if planner is not None else None
    if planner is None or norm is None:
        raise Conflict(f"connector kind {inst.kind!r} is not available", code="kind_unavailable")
    if p.kind == "link" and overrides:
        raise ValidationFailed(
            "overrides are for create proposals",
            errors=[{"field": "overrides", "message": "only for create proposals"}],
        )
    existing = await session.scalar(
        select(ConnectorLink.asset_id).where(
            ConnectorLink.instance_id == inst.id,
            ConnectorLink.type_key == p.type_key,
            ConnectorLink.external_id == p.external_id,
        )
    )
    if existing is not None:
        raise Conflict("the object is already linked to an asset", asset_id=existing)
    source = f"connector:{inst.id}"
    context = {
        "connector_id": inst.id,
        "connector_name": inst.name,
        "connector_kind": inst.kind,
        "run_id": p.last_run_id,
        "proposal_id": p.id,
    }
    if p.kind == "create":
        data, _, _ = planner.create_data(norm)
        connector_keys = {k for k in data if k in asset_service.CORE_KEYS} | set(data.get("attributes") or {})
        overridden: set[str] = set()
        for key, value in (overrides or {}).items():
            if key not in OVERRIDE_KEYS:
                continue
            if key == "attributes":
                data.setdefault("attributes", {}).update(value or {})
                overridden |= set(value or {})
            else:
                data[key] = value
                overridden.add(key)
        opts = asset_service.WriteOptions(
            reason=reason,
            context=context,
            attribute_source=source,
            attribute_source_for=frozenset(connector_keys - overridden),
        )
        row = await asset_service.create_asset(session, ctx, data, opts)
    else:
        if p.target_asset_id is None:
            raise Conflict("the target asset no longer exists")
        row = await asset_service.load_asset(session, ctx, p.target_asset_id, reg=reg, for_update=True)
        if row.deleted_at is not None:
            raise Conflict("the target asset is deleted; restore it first")
        other = await session.scalar(
            select(ConnectorLink.external_id).where(
                ConnectorLink.instance_id == inst.id, ConnectorLink.asset_id == row.id
            )
        )
        if other is not None:
            raise Conflict(f"the target asset is already linked to {other!r} of this connector")
        sources = await planner.sources_of(session, row.id)
        others = await planner.live_others(session, row.id, sources.values())
        data, _, _, _ = planner.merge(norm, Snap.of(row), sources, others)
        if data:
            row = await asset_service.patch_asset(
                session,
                ctx,
                row.id,
                row.version,
                data,
                asset_service.WriteOptions(reason=reason, context=context, attribute_source=source),
                row=row,
            )
    payload = p.payload or {}
    now = clock.now()
    try:
        async with events.savepoint(session):
            session.add(
                ConnectorLink(
                    instance_id=inst.id,
                    type_key=p.type_key,
                    external_id=p.external_id,
                    asset_id=row.id,
                    scope_keys=list(payload.get("scope_keys") or []),
                    context=dict(payload.get("context") or {}),
                    first_seen_at=now,
                    last_seen_at=now,
                    last_seen_run_id=p.last_run_id,
                    missed_runs=0,
                    stale=False,
                    payload_hash=p.payload_hash,
                    asset_version=row.version,
                )
            )
            await session.flush()
    except IntegrityError:
        raise Conflict("the object or the asset was linked concurrently; reload the proposal") from None
    await _accept_relations(session, ctx, reg, inst, row, payload)
    old = p.status
    p.status = "accepted"
    p.decided_by = ctx.principal_id
    p.decided_at = now
    p.decision_comment = reason
    p.result_asset_id = row.id
    p.updated_at = now
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="connector_proposal",
        entity_id=p.id,
        asset_id=row.id,
        action="accepted",
        diff=_decision_history_diff(p, old),
        reason=reason,
        context=context,
    )
    return p, row


async def _accept_relations(
    session: AsyncSession,
    ctx: AuthContext,
    reg: TypeRegistry,
    inst: ConnectorInstance,
    row: Asset,
    payload: Mapping[str, Any],
) -> None:
    now = clock.now()
    for raw in payload.get("relations") or []:
        rel = relation_from_json(raw)
        other = await _resolve_other(session, reg, inst.id, rel.target)
        if other is None or other.id == row.id:
            continue
        src, dst = (row.id, other.id) if rel.direction == "out" else (other.id, row.id)
        rid = await session.scalar(
            select(Relation.id).where(
                Relation.type_key == rel.type_key, Relation.from_id == src, Relation.to_id == dst
            )
        )
        try:
            async with events.savepoint(session):
                if rid is None:
                    created, _ = await relation_service.create_relation(
                        session,
                        ctx,
                        src,
                        {"type_key": rel.type_key, "target_id": dst, "direction": "out"},
                        origin=f"connector:{inst.id}",
                    )
                    rid = created.id
                if await session.get(RelationSource, (rid, inst.id)) is None:
                    session.add(
                        RelationSource(
                            relation_id=rid,
                            instance_id=inst.id,
                            scope_keys=list(payload.get("scope_keys") or []),
                            first_seen_at=now,
                            last_seen_at=now,
                            missed_runs=0,
                        )
                    )
                    await session.flush()
        except (AssetraError, IntegrityError):
            continue  # the next run retries


async def reject(
    session: AsyncSession, ctx: AuthContext, proposal_id: str, *, comment: str | None = None
) -> ConnectorProposal:
    p = await get_visible(session, ctx, proposal_id, for_update=True)
    if p.status != "open":
        raise Conflict(f"the proposal is already {p.status}")
    old = p.status
    now = clock.now()
    p.status = "rejected"
    p.decided_by = ctx.principal_id
    p.decided_at = now
    p.decision_comment = comment
    p.updated_at = now
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="connector_proposal",
        entity_id=p.id,
        action="rejected",
        diff=_decision_history_diff(p, old),
        reason=comment,
        context={"connector_id": p.instance_id, "run_id": p.last_run_id, "proposal_id": p.id},
    )
    return p


async def bulk(
    session: AsyncSession,
    ctx: AuthContext,
    mm: ModuleManager,
    ids: Sequence[str],
    *,
    accept_: bool,
    text: str | None,
) -> list[dict[str, Any]]:
    results = []
    for pid in ids:
        try:
            async with events.savepoint(session):
                if accept_:
                    _, row = await accept(session, ctx, mm, pid, reason=text)
                    asset_id: str | None = row.id
                else:
                    await reject(session, ctx, pid, comment=text)
                    asset_id = None
            results.append({"id": pid, "ok": True, "status": 200, "error": None, "asset_id": asset_id})
        except AssetraError as exc:
            results.append(
                {"id": pid, "ok": False, "status": exc.status, "error": exc.detail, "asset_id": None}
            )
    return results
