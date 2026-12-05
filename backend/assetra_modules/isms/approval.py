"""Change requests for crown jewels (four-eyes principle, spec §9 separation of duties).

A protection change that would lower any effective value of a crown jewel is stored as a pending request
instead of being applied. A second person holding ``isms:approve`` approves (the change is applied then) or
rejects it; the requester can withdraw it. Applying an approved request lives in ``protection`` because it
reuses the normal write path; everything else is here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.assets.query import decode_cursor, encode_cursor
from assetra.core.assets.service import AssetState, can_on_state, load_asset, read_filter
from assetra.core.db import utcnow
from assetra.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from assetra.core.models import Asset
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import TypeRegistry, get_registry
from assetra_modules.isms.models import PENDING, ChangeRequest

APPROVE = "isms:approve"
STATUSES = ("pending", "approved", "rejected", "withdrawn")
DIMENSIONS = ("confidentiality", "integrity", "availability")
SEPARATION_OF_DUTIES = (
    "separation of duties: a change request cannot be approved or rejected by the person who requested it"
)
HUMAN_REQUESTER = (
    "separation of duties: lowering the protection of a crown jewel is requested by a human user; service "
    "accounts cannot file change requests because they are not tied to one person"
)
HUMAN_DECIDER = (
    "separation of duties: change requests are approved or rejected by a human user; service accounts "
    "cannot decide them because they are not tied to one person"
)


def serialize(req: ChangeRequest, asset: Asset) -> dict[str, Any]:
    return {
        "id": req.id,
        "asset_id": req.asset_id,
        "asset_name": asset.name,
        "asset_type_key": asset.type_key,
        "status": req.status,
        "requested": {
            **{d: getattr(req, d) for d in DIMENSIONS},
            "override": req.override,
            "justification": req.justification,
        },
        "before": {d: (req.before or {}).get(d) for d in DIMENSIONS},
        "after": {d: (req.after or {}).get(d) for d in DIMENSIONS},
        "lowered": lowered(req.before or {}, req.after or {}),
        "comment": req.comment,
        "requested_by": req.requested_by,
        "requested_by_name": req.requested_by_name,
        "requested_at": req.requested_at,
        "decided_by": req.decided_by,
        "decided_by_name": req.decided_by_name,
        "decided_at": req.decided_at,
        "decision_comment": req.decision_comment,
    }


def lowered(before: Mapping[str, int | None], after: Mapping[str, int | None]) -> list[str]:
    """Dimensions whose effective value goes down or disappears."""
    out = []
    for d in DIMENSIONS:
        old, new = before.get(d), after.get(d)
        if old is not None and (new is None or new < old):
            out.append(d)
    return out


async def pending_for(session: AsyncSession, asset_id: str) -> ChangeRequest | None:
    return (
        await session.scalars(
            select(ChangeRequest).where(ChangeRequest.asset_id == asset_id, ChangeRequest.status == PENDING)
        )
    ).first()


def _diff(req: ChangeRequest, old_status: str | None) -> dict[str, Any]:
    return {
        "status": {"old": old_status, "new": req.status},
        "requested": {
            **{d: getattr(req, d) for d in DIMENSIONS},
            "override": req.override,
            "justification": req.justification,
        },
        "before": dict(req.before or {}),
        "after": dict(req.after or {}),
    }


async def _record(
    session: AsyncSession,
    ctx: AuthContext,
    req: ChangeRequest,
    *,
    action: str,
    old_status: str | None,
    reason: str | None,
) -> None:
    await history.record(
        session,
        ctx,
        entity_type="isms_change_request",
        entity_id=req.id,
        asset_id=req.asset_id,
        action=action,
        diff=_diff(req, old_status),
        reason=reason,
        severity="high" if action in ("approved", "rejected") else "info",
    )
    name = "created" if action == "requested" else action
    events.stage(
        session,
        events.DomainEvent(
            f"isms.change_request.{name}",
            {"request_id": req.id, "asset_id": req.asset_id, "status": req.status},
            ctx.principal_id,
            ctx.source,
        ),
    )


async def create(
    session: AsyncSession,
    ctx: AuthContext,
    asset: Asset,
    *,
    values: Mapping[str, int | None],
    override: bool,
    justification: str | None,
    comment: str | None,
    before: Mapping[str, int | None],
    after: Mapping[str, int | None],
    base_state: dict[str, Any],
) -> ChangeRequest:
    if await pending_for(session, asset.id) is not None:
        raise Conflict(
            "this asset already has a pending change request; it must be decided or withdrawn first"
        )
    req = ChangeRequest(
        asset_id=asset.id,
        status=PENDING,
        override=override,
        justification=justification,
        comment=comment,
        before=dict(before),
        after=dict(after),
        base_state=base_state,
        requested_by=ctx.principal_id,
        requested_by_name=ctx.display_name,
        requested_at=utcnow(),
        **{d: values.get(d) for d in DIMENSIONS},
    )
    session.add(req)
    try:
        await session.flush()
    except IntegrityError:  # concurrent request for the same asset (partial unique index)
        raise Conflict("this asset already has a pending change request") from None
    await _record(session, ctx, req, action="requested", old_status=None, reason=comment or justification)
    return req


async def load_request(
    session: AsyncSession, ctx: AuthContext, request_id: str, reg: TypeRegistry
) -> tuple[ChangeRequest, Asset]:
    """The request and its asset; 404 when unknown or the asset is outside the caller's read scope."""
    req = await session.get(ChangeRequest, request_id)
    if req is None:
        raise NotFound(f"change request {request_id} not found")
    try:
        asset = await load_asset(session, ctx, req.asset_id, reg=reg)
    except NotFound:
        raise NotFound(f"change request {request_id} not found") from None
    return req, asset


def check_decider(ctx: AuthContext, reg: TypeRegistry, req: ChangeRequest, asset: Asset) -> None:
    """Approver/rejecter: a human user holding ``isms:approve`` within scope who is not the requester.

    Service accounts are refused outright: no owner or creator is recorded for them, so a requester could
    otherwise approve their own request through a service account token.
    """
    if ctx.kind != "user":
        raise Forbidden(HUMAN_DECIDER, missing=[])
    if not can_on_state(ctx, reg, APPROVE, asset.type_key, AssetState.of(asset)):
        raise Forbidden(f"{APPROVE} does not cover this asset", missing=[APPROVE])
    if req.requested_by is not None and req.requested_by == ctx.principal_id:
        raise Forbidden(SEPARATION_OF_DUTIES, missing=[])


def check_pending(req: ChangeRequest) -> None:
    if req.status != PENDING:
        raise Conflict(f"change request is {req.status}, not pending")


def decide(req: ChangeRequest, ctx: AuthContext, status: str, comment: str | None) -> str:
    old = req.status
    req.status = status
    req.decided_by = ctx.principal_id
    req.decided_by_name = ctx.display_name
    req.decided_at = utcnow()
    req.decision_comment = comment
    return old


def clean_comment(value: str | None) -> str | None:
    return (value or "").strip() or None


async def finish_decision(
    session: AsyncSession, ctx: AuthContext, req: ChangeRequest, *, action: str, old_status: str
) -> None:
    await session.flush()
    await _record(session, ctx, req, action=action, old_status=old_status, reason=req.decision_comment)


async def reject(
    session: AsyncSession, ctx: AuthContext, request_id: str, comment: str | None
) -> dict[str, Any]:
    reg = await get_registry(session)
    req, asset = await load_request(session, ctx, request_id, reg)
    check_decider(ctx, reg, req, asset)
    text = clean_comment(comment)
    if text is None:
        raise ValidationFailed(
            "a rejection needs a comment", errors=[{"field": "comment", "message": "must not be blank"}]
        )
    check_pending(req)
    old = decide(req, ctx, "rejected", text)
    await finish_decision(session, ctx, req, action="rejected", old_status=old)
    return serialize(req, asset)


async def withdraw(
    session: AsyncSession, ctx: AuthContext, request_id: str, comment: str | None
) -> dict[str, Any]:
    reg = await get_registry(session)
    req, asset = await load_request(session, ctx, request_id, reg)
    if req.requested_by is None or req.requested_by != ctx.principal_id:
        raise Forbidden("only the requester can withdraw a change request", missing=[])
    check_pending(req)
    old = decide(req, ctx, "withdrawn", clean_comment(comment))
    await finish_decision(session, ctx, req, action="withdrawn", old_status=old)
    return serialize(req, asset)


async def get_one(session: AsyncSession, ctx: AuthContext, request_id: str) -> dict[str, Any]:
    reg = await get_registry(session)
    req, asset = await load_request(session, ctx, request_id, reg)
    return serialize(req, asset)


async def list_requests(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    status: str | None,
    asset_id: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    """Newest first (ids are time-ordered UUIDv7). Requests on assets outside the read scope are left out."""
    reg = await get_registry(session)
    conds: list[Any] = []
    if status is not None:
        conds.append(ChangeRequest.status == status)
    if asset_id is not None:
        conds.append(ChangeRequest.asset_id == asset_id)
    pred = read_filter(ctx, reg)
    if pred is not None:
        conds.append(pred)
    base = select(ChangeRequest, Asset).join(Asset, Asset.id == ChangeRequest.asset_id).where(*conds)
    total = await session.scalar(select(func.count()).select_from(base.subquery())) or 0
    stmt = base
    if cursor:
        _, last_id = decode_cursor(cursor)
        stmt = stmt.where(ChangeRequest.id < last_id)
    rows = (await session.execute(stmt.order_by(ChangeRequest.id.desc()).limit(limit + 1))).all()
    items = [serialize(req, asset) for req, asset in rows[:limit]]
    next_cursor = encode_cursor(None, rows[limit - 1][0].id) if len(rows) > limit else None
    return {"items": items, "next_cursor": next_cursor, "total": total}
