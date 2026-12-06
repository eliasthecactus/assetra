"""Connector runs: start (queue), cancel, read; run items, run log and links."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, history
from assetra.core.connectors import kinds
from assetra.core.errors import Conflict, NotFound, ValidationFailed
from assetra.core.jobs.core_jobs import CONNECTOR_RUN_JOB
from assetra.core.jobs.queue import AlreadyQueued, enqueue
from assetra.core.models import (
    Asset,
    ConnectorInstance,
    ConnectorLink,
    ConnectorRun,
    ConnectorRunItem,
    ConnectorRunLog,
    JobRun,
    JobSchedule,
)
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import get_registry

if TYPE_CHECKING:
    from assetra.core.modules import ModuleManager

ACTIVE = ("queued", "running")
COUNT_KEYS = (
    "seen",
    "matched",
    "created",
    "updated",
    "unchanged",
    "proposed",
    "skipped",
    "errors",
    "warnings",
    "stale",
    "unstale",
    "relations_created",
    "relations_removed",
    "fields_locked",
    "fields_conflicting",
)
LEVEL_ORDER = {"debug": 0, "info": 1, "warning": 2, "error": 3}
MAX_SCOPE_IDS = 100


def like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def zero_counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


def counts_of(run: ConnectorRun) -> dict[str, int]:
    out = zero_counts()
    for k, v in (run.counts or {}).items():
        if k in out and isinstance(v, int):
            out[k] = v
    return out


def dedupe_key(instance_id: str) -> str:
    return f"connector:{instance_id}"


def run_summary(run: ConnectorRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "status": run.status,
        "dry_run": run.dry_run,
        "partial": run.partial,
        "queued_at": run.queued_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "counts": counts_of(run),
    }


def _duration_ms(run: ConnectorRun) -> int | None:
    if run.started_at is None or run.finished_at is None:
        return None
    return max(0, int((run.finished_at - run.started_at).total_seconds() * 1000))


async def runs_out(session: AsyncSession, rows: Sequence[ConnectorRun]) -> list[dict[str, Any]]:
    from assetra.core.jobs.service import principal_refs

    if not rows:
        return []
    names = {
        i: (n, k)
        for i, n, k in (
            await session.execute(
                select(ConnectorInstance.id, ConnectorInstance.name, ConnectorInstance.kind).where(
                    ConnectorInstance.id.in_({r.instance_id for r in rows})
                )
            )
        ).all()
    }
    refs = await principal_refs(session, (r.triggered_by for r in rows))
    out = []
    for r in rows:
        name, kind = names.get(r.instance_id, (r.instance_id, ""))
        out.append(
            {
                "id": r.id,
                "connector_id": r.instance_id,
                "connector_name": name,
                "kind": kind,
                "status": r.status,
                "dry_run": r.dry_run,
                "partial": r.partial,
                "scope": r.scope,
                "trigger": r.trigger,
                "triggered_by": refs.get(r.triggered_by) if r.triggered_by else None,
                "job_run_id": r.job_run_id,
                "queued_at": r.queued_at,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "duration_ms": _duration_ms(r),
                "counts": counts_of(r),
                "stale_phase": r.stale_phase,
                "failed_scopes": list(r.failed_scopes or [])[:200],
                "error": r.error,
                "items_total": r.items_total,
                "items_truncated": r.items_truncated,
                "log_total": r.log_total,
                "log_truncated": r.log_truncated,
            }
        )
    return out


async def get_run(session: AsyncSession, run_id: str) -> ConnectorRun:
    run = await session.get(ConnectorRun, run_id)
    if run is None:
        raise NotFound(f"connector run {run_id!r} not found")
    return run


async def active_run(session: AsyncSession, instance_id: str) -> ConnectorRun | None:
    return (
        await session.scalars(
            select(ConnectorRun)
            .where(ConnectorRun.instance_id == instance_id, ConnectorRun.status.in_(ACTIVE))
            .order_by(ConnectorRun.queued_at.desc())
            .limit(1)
        )
    ).first()


# ---------------------------------------------------------------------------
# Start and cancel
# ---------------------------------------------------------------------------


async def _check_scope(
    session: AsyncSession,
    ctx: AuthContext | None,
    mm: ModuleManager,
    inst: ConnectorInstance,
    ids: Sequence[str],
) -> list[str]:
    from assetra.core.assets.service import read_filter

    kind = kinds.require_kind(mm, inst.kind)
    clean = list(dict.fromkeys(str(i) for i in ids))
    if not 1 <= len(clean) <= MAX_SCOPE_IDS:
        raise ValidationFailed(
            "invalid scope",
            errors=[{"field": "scope.asset_ids", "message": f"1 to {MAX_SCOPE_IDS} asset ids"}],
        )
    reg = await get_registry(session)
    types = reg.expand_types([t.type_key for t in kind.targets if t.type_key in reg.types])
    stmt = select(Asset.id).where(Asset.id.in_(clean), Asset.deleted_at.is_(None), Asset.type_key.in_(types))
    if ctx is not None:
        pred = read_filter(ctx, reg)
        if pred is not None:
            stmt = stmt.where(pred)
    found = set((await session.scalars(stmt)).all())
    errors = [
        {"field": f"scope.asset_ids.{i}", "message": "unknown or unreadable asset, or not a target type"}
        for i, aid in enumerate(clean)
        if aid not in found
    ]
    if errors:
        raise ValidationFailed("invalid scope", errors=errors)
    return clean


async def start_run(
    session: AsyncSession,
    mm: ModuleManager,
    inst: ConnectorInstance,
    *,
    ctx: AuthContext | None,
    trigger: str,
    dry_run: bool = False,
    scope: Mapping[str, Any] | None = None,
) -> ConnectorRun:
    """Insert a queued run and its job in the caller's transaction. 409 while a run is active."""
    kind = kinds.get_kind(mm, inst.kind)
    if kind is None or not kinds.available(mm, inst.kind):
        raise Conflict(f"connector kind {inst.kind!r} is not available", code="kind_unavailable")
    if not inst.enabled and not dry_run:
        raise Conflict("the connector is disabled (dry runs are allowed)", code="connector_disabled")
    asset_ids: list[str] | None = None
    if scope is not None and scope.get("asset_ids") is not None:
        if not kind.supports_partial:
            raise Conflict(
                f"connector kind {inst.kind!r} does not support partial runs", code="partial_unsupported"
            )
        asset_ids = await _check_scope(session, ctx, mm, inst, list(scope["asset_ids"]))
    current = await active_run(session, inst.id)
    if current is not None:
        raise Conflict(
            f"a run of this connector is already {current.status}", run_id=current.id, code="run_active"
        )
    triggered_by = ctx.principal_id if ctx is not None else None
    run = ConnectorRun(
        instance_id=inst.id,
        status="queued",
        dry_run=dry_run,
        partial=asset_ids is not None,
        scope={"asset_ids": asset_ids} if asset_ids is not None else None,
        trigger=trigger,
        triggered_by=triggered_by,
        queued_at=clock.now(),
        counts=zero_counts(),
        failed_scopes=[],
        kind_version=kind.version[:20],
    )
    session.add(run)
    await session.flush()
    try:
        job = await enqueue(
            session,
            CONNECTOR_RUN_JOB,
            {"run_id": run.id},
            trigger=trigger if trigger in ("schedule", "manual", "event", "cli") else "system",
            triggered_by=triggered_by,
            dedupe_key=dedupe_key(inst.id),
            modules=mm,
        )
    except AlreadyQueued as exc:
        other = (exc.run.payload or {}).get("run_id")
        raise Conflict(
            "a run of this connector is already queued or running",
            run_id=other or exc.run.id,
            code="run_active",
        ) from None
    run.job_run_id = job.id
    if ctx is not None:
        await history.record(
            session,
            ctx,
            entity_type="connector",
            entity_id=inst.id,
            action="run_requested",
            diff={"run_id": run.id, "dry_run": dry_run, "partial": run.partial, "trigger": trigger},
            context={"connector_id": inst.id, "connector_name": inst.name, "run_id": run.id},
        )
    await session.flush()
    return run


async def start_scheduled(session: AsyncSession, sch: JobSchedule) -> str | None:
    from assetra.core.runtime import get_runtime

    inst = await session.get(ConnectorInstance, sch.owner_id)
    if inst is None:
        return None
    try:
        async with session.begin_nested():
            run = await start_run(session, get_runtime().modules, inst, ctx=None, trigger="schedule")
    except Conflict:
        return None
    return run.job_run_id


async def cancel(session: AsyncSession, ctx: AuthContext, run: ConnectorRun) -> ConnectorRun:
    """Queued: cancelled now. Running: cancel requested (the job ends it). Finished: 409."""
    if run.status not in ACTIVE:
        raise Conflict(f"the run is already {run.status}")
    now = clock.now()
    job = await session.get(JobRun, run.job_run_id) if run.job_run_id else None
    if run.status == "queued":
        run.status = "cancelled"
        run.finished_at = now
        run.error = "cancelled before it started"
        run.stale_phase = "skipped_failed"
        if job is not None and job.status == "queued":
            await session.execute(
                update(JobRun)
                .where(JobRun.id == job.id, JobRun.status == "queued")
                .values(status="cancelled", finished_at=now, error="cancelled before it started")
                .execution_options(synchronize_session=False)
            )
    elif job is not None:
        await session.execute(
            update(JobRun)
            .where(JobRun.id == job.id, JobRun.status.in_(ACTIVE))
            .values(cancel_requested=True)
            .execution_options(synchronize_session=False)
        )
    await history.record(
        session,
        ctx,
        entity_type="connector_run",
        entity_id=run.id,
        action="cancelled",
        diff={"connector_id": run.instance_id, "status": run.status},
        context={"connector_id": run.instance_id, "run_id": run.id},
    )
    await session.flush()
    return run


# ---------------------------------------------------------------------------
# Paging helpers
# ---------------------------------------------------------------------------


def encode_cursor(value: str) -> str:
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def decode_cursor(cursor: str | None, prefix: str) -> str | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (binascii.Error, UnicodeDecodeError):
        raw = ""
    if not raw.startswith(prefix):
        raise ValidationFailed("invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}])
    return raw[len(prefix) :]


async def list_runs(
    session: AsyncSession,
    instance_id: str,
    *,
    status: str | None,
    dry_run: bool | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    conds: list[Any] = [ConnectorRun.instance_id == instance_id]
    if status:
        conds.append(ConnectorRun.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    if dry_run is not None:
        conds.append(ConnectorRun.dry_run.is_(dry_run))
    total = int(await session.scalar(select(func.count()).select_from(ConnectorRun).where(*conds)) or 0)
    after = decode_cursor(cursor, "r:")
    stmt = select(ConnectorRun).where(*conds)
    if after:
        stmt = stmt.where(ConnectorRun.id < after)
    rows = list((await session.scalars(stmt.order_by(ConnectorRun.id.desc()).limit(limit + 1))).all())
    nxt = encode_cursor(f"r:{rows[limit - 1].id}") if len(rows) > limit else None
    return {"items": await runs_out(session, rows[:limit]), "next_cursor": nxt, "total": total}


async def _confidential_keys(
    session: AsyncSession, ctx: AuthContext, type_keys: set[str]
) -> dict[str, set[str]]:
    from assetra.core.assets.service import CONFIDENTIAL_READ

    if ctx.has_unscoped(CONFIDENTIAL_READ):
        return {}
    reg = await get_registry(session)
    return {t: reg.confidential_fields(t) for t in type_keys if t in reg.types}


def redact_changes(changes: Mapping[str, Any], confidential: set[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, change in changes.items():
        attr = key[len("attributes.") :] if key.startswith("attributes.") else None
        if attr is not None and attr in confidential:
            out[key] = {"old": None, "new": None, "redacted": True}
        else:
            out[key] = change
    return out


async def list_items(
    session: AsyncSession,
    ctx: AuthContext,
    run_id: str,
    *,
    action: str | None,
    type_key: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    conds: list[Any] = [ConnectorRunItem.run_id == run_id]
    if action:
        conds.append(ConnectorRunItem.action.in_([a.strip() for a in action.split(",") if a.strip()]))
    if type_key:
        conds.append(ConnectorRunItem.type_key == type_key)
    total = int(await session.scalar(select(func.count()).select_from(ConnectorRunItem).where(*conds)) or 0)
    after = decode_cursor(cursor, "i:")
    stmt = select(ConnectorRunItem).where(*conds)
    if after:
        stmt = stmt.where(ConnectorRunItem.seq > int(after) if after.isdigit() else ConnectorRunItem.seq > 0)
    rows = list((await session.scalars(stmt.order_by(ConnectorRunItem.seq).limit(limit + 1))).all())
    nxt = encode_cursor(f"i:{rows[limit - 1].seq}") if len(rows) > limit else None
    rows = rows[:limit]
    conf = await _confidential_keys(session, ctx, {r.type_key for r in rows})
    asset_names = {
        a: n
        for a, n in (
            await session.execute(
                select(Asset.id, Asset.name).where(Asset.id.in_({r.asset_id for r in rows if r.asset_id}))
            )
        ).all()
    }
    items = []
    for r in rows:
        items.append(
            {
                "seq": r.seq,
                "action": r.action,
                "type_key": r.type_key,
                "external_id": r.external_id,
                "asset": {"id": r.asset_id, "name": asset_names[r.asset_id]}
                if r.asset_id and r.asset_id in asset_names
                else None,
                "name": r.name,
                "changes": redact_changes(r.changes or {}, conf.get(r.type_key, set())),
                "relation": r.relation,
                "message": r.message,
            }
        )
    return {"items": items, "next_cursor": nxt, "total": total}


async def list_log(
    session: AsyncSession, run_id: str, *, level: str | None, limit: int, cursor: str | None
) -> dict[str, Any]:
    minimum = LEVEL_ORDER.get(level or "info")
    if minimum is None:
        raise ValidationFailed(
            "invalid level", errors=[{"field": "level", "message": "debug, info, warning or error"}]
        )
    levels = [lv for lv, o in LEVEL_ORDER.items() if o >= minimum]
    conds: list[Any] = [ConnectorRunLog.run_id == run_id, ConnectorRunLog.level.in_(levels)]
    total = int(await session.scalar(select(func.count()).select_from(ConnectorRunLog).where(*conds)) or 0)
    after = decode_cursor(cursor, "l:")
    stmt = select(ConnectorRunLog).where(*conds)
    if after and after.isdigit():
        stmt = stmt.where(ConnectorRunLog.seq > int(after))
    rows = list((await session.scalars(stmt.order_by(ConnectorRunLog.seq).limit(limit + 1))).all())
    nxt = encode_cursor(f"l:{rows[limit - 1].seq}") if len(rows) > limit else None
    return {
        "items": [
            {"seq": r.seq, "at": r.at, "level": r.level, "message": r.message, "external_id": r.external_id}
            for r in rows[:limit]
        ],
        "next_cursor": nxt,
        "total": total,
    }


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


def link_out(link: ConnectorLink, inst: ConnectorInstance, mm: ModuleManager) -> dict[str, Any]:
    kind = kinds.get_kind(mm, inst.kind)
    return {
        "connector": {
            "id": inst.id,
            "name": inst.name,
            "kind": inst.kind,
            "enabled": inst.enabled,
            "kind_available": kinds.available(mm, inst.kind),
        },
        "type_key": link.type_key,
        "external_id": link.external_id,
        "first_seen_at": link.first_seen_at,
        "last_seen_at": link.last_seen_at,
        "last_seen_run_id": link.last_seen_run_id,
        "missed_runs": link.missed_runs,
        "stale": link.stale,
        "stale_since": link.stale_since,
        "scope_keys": list(link.scope_keys or []),
        "context": dict(link.context or {}),
        "supports_refresh": bool(
            kind is not None and kind.supports_partial and kinds.available(mm, inst.kind)
        ),
    }


async def list_links(
    session: AsyncSession,
    ctx: AuthContext,
    mm: ModuleManager,
    inst: ConnectorInstance,
    *,
    type_key: str | None,
    stale: bool | None,
    q: str | None,
    limit: int,
    cursor: str | None,
) -> dict[str, Any]:
    from assetra.core.assets.service import read_filter

    reg = await get_registry(session)
    conds: list[Any] = [ConnectorLink.instance_id == inst.id]
    if type_key:
        conds.append(ConnectorLink.type_key == type_key)
    if stale is not None:
        conds.append(ConnectorLink.stale.is_(stale))
    if q:
        pattern = "%" + like_escape(q.lower()) + "%"
        conds.append(
            or_(
                func.lower(ConnectorLink.external_id).like(pattern, escape="\\"),
                func.lower(Asset.name).like(pattern, escape="\\"),
            )
        )
    pred = read_filter(ctx, reg)
    if pred is not None:
        conds.append(pred)
    base = select(ConnectorLink, Asset).join(Asset, Asset.id == ConnectorLink.asset_id).where(*conds)
    total = int(await session.scalar(select(func.count()).select_from(base.subquery())) or 0)
    after = decode_cursor(cursor, "k:")
    stmt = base
    if after and "\x00" in after:
        t, e = after.split("\x00", 1)
        stmt = stmt.where(
            or_(ConnectorLink.type_key > t, (ConnectorLink.type_key == t) & (ConnectorLink.external_id > e))
        )
    rows = list(
        (
            await session.execute(
                stmt.order_by(ConnectorLink.type_key, ConnectorLink.external_id).limit(limit + 1)
            )
        ).all()
    )
    nxt = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        nxt = encode_cursor(f"k:{last.type_key}\x00{last.external_id}")
    items = []
    for link, asset in rows[:limit]:
        out = link_out(link, inst, mm)
        out["asset"] = {
            "id": asset.id,
            "name": asset.name,
            "type_key": asset.type_key,
            "status": asset.status,
            "deleted": asset.deleted_at is not None,
        }
        items.append(out)
    return {"items": items, "next_cursor": nxt, "total": total}
