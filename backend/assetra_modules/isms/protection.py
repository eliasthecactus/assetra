"""Protection requirements: manual ratings of primary assets, inheritance by the maximum principle.

A supporting asset inherits, per dimension, the maximum rating of every primary asset that reaches it
through relations whose type has ``propagates_protection``, following from → to edges (a process *uses*
an application, the application *runs on* a VM: the VM inherits). Paths may pass through any live asset.
Overrides of supporting assets need a justification; they do not propagate further.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.assets.query import decode_cursor, encode_cursor
from assetra.core.assets.service import AssetState, can_on_state, load_asset, read_filter
from assetra.core.db import utcnow
from assetra.core.errors import Conflict, Forbidden, ValidationFailed
from assetra.core.models import Asset, Relation
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import TypeRegistry, get_registry
from assetra_modules.isms import approval
from assetra_modules.isms.models import Protection

DIMENSIONS = ("confidentiality", "integrity", "availability")
# Every type below the abstract ``primary_asset`` (built in: business_process, information_asset; custom
# types anywhere below it count too).
PRIMARY_ROOTS = ("primary_asset",)
SCALE = (
    {"value": 1, "key": "low", "label": "Low"},
    {"value": 2, "key": "medium", "label": "Medium"},
    {"value": 3, "key": "high", "label": "High"},
    {"value": 4, "key": "very_high", "label": "Very high"},
)
CROWN_JEWEL = 4
_CHUNK = 500

CIA = dict[str, int | None]


def empty() -> CIA:
    return dict.fromkeys(DIMENSIONS)


def cia_of(row: Protection | None) -> CIA:
    if row is None:
        return empty()
    return {d: getattr(row, d) for d in DIMENSIONS}


def has_values(cia: Mapping[str, int | None]) -> bool:
    return any(cia.get(d) is not None for d in DIMENSIONS)


def cia_max(a: Mapping[str, int | None], b: Mapping[str, int | None]) -> CIA:
    out = empty()
    for d in DIMENSIONS:
        values = [v for v in (a.get(d), b.get(d)) if v is not None]
        out[d] = max(values) if values else None
    return out


def is_primary(reg: TypeRegistry, type_key: str) -> bool:
    return reg.is_a(type_key, PRIMARY_ROOTS)


def manual_values(row: Protection | None, primary: bool) -> CIA | None:
    """Ratings that apply from the asset's own row: always for primaries, only overrides otherwise."""
    if row is None or not (primary or row.override):
        return None
    cia = cia_of(row)
    return cia if has_values(cia) else None


def effective(manual: CIA | None, inherited: Mapping[str, int | None]) -> CIA:
    out = empty()
    for d in DIMENSIONS:
        own = manual.get(d) if manual else None
        out[d] = own if own is not None else inherited.get(d)
    return out


def _propagating(reg: TypeRegistry) -> list[str]:
    return sorted(k for k, r in reg.relation_types.items() if r.propagates_protection)


def _live_relation() -> Any:
    now = utcnow()
    return or_(Relation.valid_to.is_(None), Relation.valid_to >= now)


# ---------------------------------------------------------------------------
# Single asset
# ---------------------------------------------------------------------------


@dataclass
class Upstream:
    sources: list[tuple[Asset, CIA]]  # primary assets reaching the asset, with their manual ratings
    inherited: CIA


async def upstream(session: AsyncSession, reg: TypeRegistry, asset_id: str) -> Upstream:
    """Primary assets reaching ``asset_id`` (reverse walk over propagating relations, live assets only)."""
    types = _propagating(reg)
    seen = {asset_id}
    frontier = [asset_id]
    reached: dict[str, Asset] = {}
    while frontier and types:
        from_ids: set[str] = set()
        for i in range(0, len(frontier), _CHUNK):
            rows = await session.execute(
                select(Relation.from_id).where(
                    Relation.to_id.in_(frontier[i : i + _CHUNK]),
                    Relation.type_key.in_(types),
                    _live_relation(),
                )
            )
            from_ids.update(r[0] for r in rows.all())
        new = sorted(from_ids - seen)
        seen.update(new)
        frontier = []
        for i in range(0, len(new), _CHUNK):
            assets = (
                await session.scalars(
                    select(Asset).where(Asset.id.in_(new[i : i + _CHUNK]), Asset.deleted_at.is_(None))
                )
            ).all()
            for a in assets:
                reached[a.id] = a
                frontier.append(a.id)
    primaries = [a for a in reached.values() if is_primary(reg, a.type_key)]
    prot_rows = await _protections(session, [a.id for a in primaries])
    sources: list[tuple[Asset, CIA]] = []
    inherited = empty()
    for a in sorted(primaries, key=lambda a: a.name.lower()):
        manual = manual_values(prot_rows.get(a.id), True) or empty()
        sources.append((a, manual))
        inherited = cia_max(inherited, manual)
    return Upstream(sources=sources, inherited=inherited)


async def _protections(session: AsyncSession, ids: Iterable[str]) -> dict[str, Protection]:
    out: dict[str, Protection] = {}
    id_list = list(ids)
    for i in range(0, len(id_list), _CHUNK):
        rows = (
            await session.scalars(select(Protection).where(Protection.asset_id.in_(id_list[i : i + _CHUNK])))
        ).all()
        out.update({r.asset_id: r for r in rows})
    return out


async def protection_out(session: AsyncSession, ctx: AuthContext, asset: Asset) -> dict[str, Any]:
    reg = await get_registry(session)
    primary = is_primary(reg, asset.type_key)
    row = await session.get(Protection, asset.id)
    up = await upstream(session, reg, asset.id)
    manual = manual_values(row, primary)
    visible = await _visible_ids(session, ctx, reg, [a.id for a, _ in up.sources])
    pending = await approval.pending_for(session, asset.id)
    return {
        "asset_id": asset.id,
        "is_primary": primary,
        "manual": manual,
        "inherited": {
            **up.inherited,
            "sources": [
                {"asset_id": a.id, "name": a.name, **cia} for a, cia in up.sources if a.id in visible
            ],
        },
        "effective": effective(manual, up.inherited),
        "override": bool(row and row.override),
        "justification": row.justification if row else None,
        "updated_at": row.updated_at if row else None,
        "updated_by": row.updated_by if row else None,
        "pending_request": approval.serialize(pending, asset) if pending else None,
    }


async def _visible_ids(
    session: AsyncSession, ctx: AuthContext, reg: TypeRegistry, ids: list[str]
) -> set[str]:
    if not ids:
        return set()
    pred = read_filter(ctx, reg)
    if pred is None:
        return set(ids)
    return set((await session.scalars(select(Asset.id).where(Asset.id.in_(ids), pred))).all())


def _row_state(row: Protection | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {**cia_of(row), "override": bool(row.override), "justification": row.justification}


def is_crown_jewel(eff: Mapping[str, int | None]) -> bool:
    return any(eff.get(d) == CROWN_JEWEL for d in DIMENSIONS)


@dataclass
class Outcome:
    """Result of a protection PUT: applied directly (``protection``) or held back (``change_request``)."""

    protection: dict[str, Any] | None = None
    change_request: dict[str, Any] | None = None


async def set_protection(
    session: AsyncSession, ctx: AuthContext, asset_id: str, data: Mapping[str, Any]
) -> Outcome:
    """PUT semantics: the given ratings replace the stored ones.

    Lowering any effective value of a crown jewel is never applied directly: it becomes a pending change
    request that a second person must approve (``approval``).
    """
    reg = await get_registry(session)
    asset = await load_asset(session, ctx, asset_id, reg=reg, include_deleted=False)
    if not can_on_state(ctx, reg, "isms:write", asset.type_key, AssetState.of(asset)):
        raise Forbidden("isms:write does not cover this asset", missing=["isms:write"])
    primary = is_primary(reg, asset.type_key)
    values: CIA = {d: data.get(d) for d in DIMENSIONS}
    override = bool(data.get("override"))
    justification = (data.get("justification") or "").strip() or None
    comment = (data.get("comment") or "").strip() or None
    errors: list[dict[str, Any]] = []
    if primary and override:
        errors.append({"field": "override", "message": "primary assets are rated directly, without override"})
    if not primary:
        if override and not has_values(values):
            errors.append({"field": "override", "message": "an override needs at least one value"})
        if has_values(values) and not override:
            errors.append(
                {"field": "override", "message": "supporting assets inherit their rating; set override=true"}
            )
        if override and not justification:
            errors.append({"field": "justification", "message": "an override needs a justification"})
    if errors:
        raise ValidationFailed("invalid protection requirement", errors=errors)

    row = await session.get(Protection, asset.id)
    up = await upstream(session, reg, asset.id)
    before_eff = effective(manual_values(row, primary), up.inherited)
    after_eff = effective(values if has_values(values) else None, up.inherited)
    if is_crown_jewel(before_eff) and approval.lowered(before_eff, after_eff):
        if ctx.kind != "user":
            raise Forbidden(approval.HUMAN_REQUESTER, missing=[])
        req = await approval.create(
            session,
            ctx,
            asset,
            values=values,
            override=override and not primary,
            justification=justification,
            comment=comment,
            before=before_eff,
            after=after_eff,
            base_state={"asset_version": asset.version, "protection": _row_state(row)},
        )
        return Outcome(change_request=approval.serialize(req, asset))
    await _apply(
        session,
        ctx,
        asset,
        row,
        primary=primary,
        values=values,
        override=override,
        justification=justification,
        reason=justification or comment,
        before_eff=before_eff,
        after_eff=after_eff,
    )
    return Outcome(protection=await protection_out(session, ctx, asset))


async def _apply(
    session: AsyncSession,
    ctx: AuthContext,
    asset: Asset,
    row: Protection | None,
    *,
    primary: bool,
    values: CIA,
    override: bool,
    justification: str | None,
    reason: str | None,
    before_eff: CIA,
    after_eff: CIA,
) -> None:
    """Write the protection row, history and domain event (direct PUT or approved change request)."""
    before = _row_state(row) or {**empty(), "override": False, "justification": None}
    if row is None:
        row = Protection(asset_id=asset.id)
        session.add(row)
    for d in DIMENSIONS:
        setattr(row, d, values[d])
    row.override = override and not primary
    row.justification = justification
    after = _row_state(row) or {}
    diff = history.diff_dicts(before, after)
    if not diff:
        await session.flush()
        return
    row.updated_at = utcnow()
    row.updated_by = ctx.principal_id
    await session.flush()
    crown_lowered = is_crown_jewel(before_eff) and bool(approval.lowered(before_eff, after_eff))
    await history.record(
        session,
        ctx,
        entity_type="isms_protection",
        entity_id=asset.id,
        asset_id=asset.id,
        action="updated",
        diff=diff,
        reason=reason,
        severity="high" if crown_lowered else "info",
    )
    events.stage(
        session,
        events.DomainEvent(
            "isms.protection.updated",
            {"asset_id": asset.id, "effective": after_eff, "changes": sorted(diff)},
            ctx.principal_id,
            ctx.source,
        ),
    )


async def approve_request(
    session: AsyncSession, ctx: AuthContext, request_id: str, comment: str | None
) -> dict[str, Any]:
    """Second person approves: re-check that nothing changed since the request, then apply it."""
    reg = await get_registry(session)
    req, asset = await approval.load_request(session, ctx, request_id, reg)
    approval.check_decider(ctx, reg, req, asset)
    approval.check_pending(req)
    stale = Conflict(
        "the asset or its protection changed since this change request was made; "
        "reject or withdraw it and request the change again"
    )
    if asset.deleted_at is not None or asset.version != (req.base_state or {}).get("asset_version"):
        raise stale
    primary = is_primary(reg, asset.type_key)
    row = await session.get(Protection, asset.id)
    up = await upstream(session, reg, asset.id)
    before_eff = effective(manual_values(row, primary), up.inherited)
    expected_before = {d: (req.before or {}).get(d) for d in DIMENSIONS}
    if _row_state(row) != (req.base_state or {}).get("protection") or before_eff != expected_before:
        raise stale
    values: CIA = {d: getattr(req, d) for d in DIMENSIONS}
    after_eff = effective(values if has_values(values) else None, up.inherited)
    text = approval.clean_comment(comment)
    old = approval.decide(req, ctx, "approved", text)
    await _apply(
        session,
        ctx,
        asset,
        row,
        primary=primary,
        values=values,
        override=req.override,
        justification=req.justification,
        reason=req.justification or req.comment,
        before_eff=before_eff,
        after_eff=after_eff,
    )
    await approval.finish_decision(session, ctx, req, action="approved", old_status=old)
    return approval.serialize(req, asset)


async def unclassified_primary(
    session: AsyncSession, ctx: AuthContext, *, limit: int, cursor: str | None
) -> dict[str, Any]:
    """Live primary assets without any rating (the ones counted in ``overview.unclassified_primary``)."""
    reg = await get_registry(session)
    rated = exists(
        select(Protection.asset_id).where(
            Protection.asset_id == Asset.id,
            or_(*(getattr(Protection, d).is_not(None) for d in DIMENSIONS)),
        )
    )
    conds: list[Any] = [
        Asset.deleted_at.is_(None),
        Asset.type_key.in_(sorted(reg.expand_types(PRIMARY_ROOTS))),
        ~rated,
    ]
    pred = read_filter(ctx, reg)
    if pred is not None:
        conds.append(pred)
    total = await session.scalar(select(func.count()).select_from(Asset).where(*conds)) or 0
    sort_key = func.lower(Asset.name)
    stmt = select(Asset.id, Asset.name, Asset.type_key, sort_key).where(*conds)
    if cursor:
        last_name, last_id = decode_cursor(cursor)
        if not isinstance(last_name, str):
            raise ValidationFailed(
                "invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}]
            )
        stmt = stmt.where(or_(sort_key > last_name, and_(sort_key == last_name, Asset.id > last_id)))
    rows = (await session.execute(stmt.order_by(sort_key, Asset.id).limit(limit + 1))).all()
    items = [{"id": aid, "name": name, "type_key": tk} for aid, name, tk, _ in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last_id, _, _, last_key = rows[limit - 1]
        next_cursor = encode_cursor(last_key, last_id)
    return {"items": items, "next_cursor": next_cursor, "total": total}


# ---------------------------------------------------------------------------
# Whole inventory
# ---------------------------------------------------------------------------


async def effective_all(session: AsyncSession, reg: TypeRegistry) -> dict[str, CIA]:
    """Effective protection of every live asset that has one (fixpoint over the propagation graph)."""
    assets = {
        aid: tk
        for aid, tk in (
            await session.execute(select(Asset.id, Asset.type_key).where(Asset.deleted_at.is_(None)))
        ).all()
    }
    types = _propagating(reg)
    edges: dict[str, list[str]] = {}
    if types:
        rows = await session.execute(
            select(Relation.from_id, Relation.to_id).where(Relation.type_key.in_(types), _live_relation())
        )
        for f, t in rows.all():
            if f in assets and t in assets:
                edges.setdefault(f, []).append(t)
    prot = {r.asset_id: r for r in (await session.scalars(select(Protection))).all()}
    primary = {aid for aid, tk in assets.items() if is_primary(reg, tk)}
    inherited: dict[str, CIA] = {}
    # Each primary pushes its manual rating downstream; values only grow, so the walk terminates.
    work: list[tuple[str, CIA]] = []
    for pid in primary:
        manual = manual_values(prot.get(pid), True)
        if manual:
            work.extend((t, manual) for t in edges.get(pid, []))
    while work:
        node, value = work.pop()
        current = inherited.get(node, empty())
        merged = cia_max(current, value)
        if merged == current and node in inherited:
            continue
        inherited[node] = merged
        work.extend((t, merged) for t in edges.get(node, []))
    out: dict[str, CIA] = {}
    for aid in assets:
        eff = effective(manual_values(prot.get(aid), aid in primary), inherited.get(aid, empty()))
        if has_values(eff):
            out[aid] = eff
    return out


async def overview(
    session: AsyncSession, ctx: AuthContext, *, crown_jewel_limit: int = 100
) -> dict[str, Any]:
    reg = await get_registry(session)
    stmt = select(Asset.id, Asset.name, Asset.type_key, Asset.owner_id).where(Asset.deleted_at.is_(None))
    pred = read_filter(ctx, reg)
    if pred is not None:
        stmt = stmt.where(pred)
    visible = (await session.execute(stmt)).all()
    eff = await effective_all(session, reg)
    prot = {r.asset_id: r for r in (await session.scalars(select(Protection))).all()}
    crown = sorted(
        (
            {"id": aid, "name": name, "type_key": tk, "effective": eff[aid]}
            for aid, name, tk, _ in visible
            if aid in eff and any(v == CROWN_JEWEL for v in eff[aid].values())
        ),
        key=lambda c: str(c["name"]).lower(),
    )
    return {
        "assets_total": len(visible),
        "with_owner": sum(1 for *_, owner in visible if owner),
        "with_classification": sum(1 for aid, *_ in visible if aid in eff),
        "crown_jewels": crown[:crown_jewel_limit],
        "unclassified_primary": sum(
            1
            for aid, _, tk, _ in visible
            if is_primary(reg, tk) and manual_values(prot.get(aid), True) is None
        ),
    }
