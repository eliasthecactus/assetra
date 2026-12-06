"""Admin operations on jobs, schedules, runs and event deliveries (shared by the admin API and the CLI)."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, history
from assetra.core.errors import Conflict, NotFound, ValidationFailed
from assetra.core.jobs import cron
from assetra.core.jobs.core_jobs import CONNECTOR_RUN_JOB
from assetra.core.jobs.queue import ACTIVE, enqueue
from assetra.core.jobs.schedules import compute_next, job_schedule_key
from assetra.core.jobs.spec import JobRunInfo, JobSpec
from assetra.core.models import (
    ConnectorInstance,
    EventDelivery,
    EventOutbox,
    JobRun,
    JobSchedule,
    JobWorker,
    Principal,
)
from assetra.core.rbac import AuthContext

if TYPE_CHECKING:
    from assetra.core.runtime import Runtime

WORKER_ALIVE = timedelta(seconds=60)
WORKER_LISTED = timedelta(hours=24)

# ---------------------------------------------------------------------------
# Output helpers
# ---------------------------------------------------------------------------


async def principal_refs(session: AsyncSession, ids: Iterable[str | None]) -> dict[str, dict[str, Any]]:
    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = (await session.scalars(select(Principal).where(Principal.id.in_(wanted)))).all()
    return {
        p.id: {"id": p.id, "display_name": p.display_name, "email": p.email, "kind": p.kind} for p in rows
    }


def run_summary(run: JobRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "id": run.id,
        "status": run.status,
        "trigger": run.trigger,
        "attempt": run.attempt,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
        "error": run.error,
    }


def run_out(run: JobRun, refs: Mapping[str, dict[str, Any]]) -> dict[str, Any]:
    links: dict[str, Any] = {}
    if run.job_id == CONNECTOR_RUN_JOB and isinstance((run.payload or {}).get("run_id"), str):
        links["connector_run_id"] = run.payload["run_id"]
    return {
        "id": run.id,
        "job_id": run.job_id,
        "schedule_key": run.schedule_key,
        "status": run.status,
        "trigger": run.trigger,
        "triggered_by": refs.get(run.triggered_by) if run.triggered_by else None,
        "attempt": run.attempt,
        "max_attempts": run.max_attempts,
        "retry_of": run.retry_of,
        "payload": dict(run.payload or {}),
        "result": run.result,
        "error": run.error,
        "run_after": run.run_after,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_ms": run.duration_ms,
        "worker_id": run.lease_owner,
        "cancel_requested": run.cancel_requested,
        "created_at": run.created_at,
        "links": links,
    }


async def runs_out(session: AsyncSession, runs: Sequence[JobRun]) -> list[dict[str, Any]]:
    refs = await principal_refs(session, (r.triggered_by for r in runs))
    return [run_out(r, refs) for r in runs]


async def _latest_runs(session: AsyncSession, *, by: str, keys: Iterable[str]) -> dict[str, tuple[Any, Any]]:
    """{key: (last finished run, active run)} by ``job_id`` or ``schedule_key``."""
    col = JobRun.job_id if by == "job" else JobRun.schedule_key
    keys = list(keys)
    if not keys:
        return {}
    out: dict[str, tuple[Any, Any]] = {k: (None, None) for k in keys}
    last_ids = (
        await session.execute(
            select(col, func.max(JobRun.id)).where(col.in_(keys), JobRun.status.not_in(ACTIVE)).group_by(col)
        )
    ).all()
    active_ids = (
        await session.execute(
            select(col, func.max(JobRun.id)).where(col.in_(keys), JobRun.status.in_(ACTIVE)).group_by(col)
        )
    ).all()
    ids = [i for _, i in (*last_ids, *active_ids) if i]
    rows = (
        {r.id: r for r in (await session.scalars(select(JobRun).where(JobRun.id.in_(ids)))).all()}
        if ids
        else {}
    )
    for key, rid in last_ids:
        if key is not None:
            out[key] = (rows.get(rid), out[key][1])
    for key, rid in active_ids:
        if key is not None:
            out[key] = (out[key][0], rows.get(rid))
    return out


# ---------------------------------------------------------------------------
# Definitions and schedules
# ---------------------------------------------------------------------------


def _payload_schema(spec: JobSpec) -> dict[str, Any] | None:
    if spec.payload is None:
        return None
    from assetra.core.connectors.schema import normalise_model

    return normalise_model(spec.payload)


async def schedules(
    rt: Runtime, session: AsyncSession, keys: Iterable[str] | None = None
) -> list[dict[str, Any]]:
    stmt = select(JobSchedule).order_by(JobSchedule.key)
    if keys is not None:
        stmt = stmt.where(JobSchedule.key.in_(list(keys)))
    rows = list((await session.scalars(stmt)).all())
    connector_ids = [r.owner_id for r in rows if r.owner_kind == "connector"]
    names: dict[str, str] = {}
    if connector_ids:
        names = dict(
            (
                await session.execute(
                    select(ConnectorInstance.id, ConnectorInstance.name).where(
                        ConnectorInstance.id.in_(connector_ids)
                    )
                )
            ).all()
        )
    latest = await _latest_runs(session, by="schedule", keys=[r.key for r in rows])
    return [
        {
            "key": r.key,
            "job_id": r.job_id,
            "owner": {
                "kind": r.owner_kind,
                "id": r.owner_id,
                "name": names.get(r.owner_id, r.owner_id) if r.owner_kind == "connector" else r.owner_id,
            },
            "cron": r.cron,
            "default_cron": r.default_cron,
            "timezone": r.timezone,
            "enabled": r.enabled,
            "editable": r.owner_kind == "job",
            "next_run_at": r.next_run_at,
            "last_enqueued_at": r.last_enqueued_at,
            "last_skipped_at": r.last_skipped_at,
            "last_run": run_summary(latest.get(r.key, (None, None))[0]),
        }
        for r in rows
    ]


async def definitions(rt: Runtime, session: AsyncSession) -> list[dict[str, Any]]:
    mm = rt.modules
    specs = sorted(mm.jobs.values(), key=lambda j: j.id)
    sched = {s["key"]: s for s in await schedules(rt, session, [job_schedule_key(j.id) for j in specs])}
    latest = await _latest_runs(session, by="job", keys=[j.id for j in specs])
    out = []
    for spec in specs:
        last, active = latest.get(spec.id, (None, None))
        out.append(
            {
                "id": spec.id,
                "module": spec.module_id,
                "description": spec.description,
                "enabled": mm.owner_enabled(spec.module_id),
                "manual": spec.manual,
                "payload_schema": _payload_schema(spec),
                "timeout_seconds": int(spec.timeout),
                "max_attempts": spec.max_attempts,
                "default_cron": spec.cron,
                "schedule": sched.get(job_schedule_key(spec.id)),
                "last_run": run_summary(last),
                "active_run": run_summary(active),
            }
        )
    return out


async def patch_schedule(
    rt: Runtime, session: AsyncSession, ctx: AuthContext, key: str, data: Mapping[str, Any]
) -> JobSchedule:
    sch = await session.get(JobSchedule, key)
    if sch is None:
        raise NotFound(f"schedule {key!r} not found")
    if sch.owner_kind != "job":
        raise Conflict("connector schedules are changed on the connector")
    before = {"cron": sch.cron, "timezone": sch.timezone, "enabled": sch.enabled}
    errors = []
    if "cron" in data:
        value = data["cron"]
        if value is None:
            if sch.default_cron is None:
                errors.append({"field": "cron", "message": "this job has no default schedule"})
            else:
                sch.cron = sch.default_cron
        else:
            try:
                sch.cron = cron.validate(str(value))
            except cron.CronError as exc:
                errors.append({"field": "cron", "message": str(exc)})
    if "timezone" in data and data["timezone"] is not None:
        try:
            cron.zone(str(data["timezone"]))
            sch.timezone = str(data["timezone"])
        except cron.CronError as exc:
            errors.append({"field": "timezone", "message": str(exc)})
    if "enabled" in data and data["enabled"] is not None:
        sch.enabled = bool(data["enabled"])
    if errors:
        raise ValidationFailed("invalid schedule", errors=errors)
    after = {"cron": sch.cron, "timezone": sch.timezone, "enabled": sch.enabled}
    diff = history.diff_dicts(before, after)
    if diff:
        compute_next(sch)
        sch.updated_at = clock.now()
        sch.updated_by = ctx.principal_id
        await history.record(
            session, ctx, entity_type="job_schedule", entity_id=key, action="updated", diff=diff
        )
    await session.flush()
    return sch


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------


def validate_payload(spec: JobSpec, payload: Mapping[str, Any] | None) -> dict[str, Any]:
    data = dict(payload or {})
    if spec.payload is None:
        return data
    try:
        model = spec.payload.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"field": ".".join(["payload", *(str(p) for p in e.get("loc", ()))]), "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        raise ValidationFailed("invalid payload", errors=errors) from None
    dumped: dict[str, Any] = model.model_dump(mode="json")
    return dumped


async def trigger(
    rt: Runtime,
    session: AsyncSession,
    ctx: AuthContext,
    job_id: str,
    payload: Mapping[str, Any] | None,
    *,
    trigger_name: str = "manual",
) -> JobRun:
    mm = rt.modules
    spec = mm.jobs.get(job_id)
    if spec is None or not mm.owner_enabled(spec.module_id):
        raise NotFound(f"job {job_id!r} not found")
    if not spec.manual:
        raise Conflict(f"job {job_id} cannot be triggered manually")
    data = validate_payload(spec, payload)
    run = await enqueue(
        session, job_id, data, trigger=trigger_name, triggered_by=ctx.principal_id, modules=mm
    )
    await history.record(
        session,
        ctx,
        entity_type="job_run",
        entity_id=run.id,
        action="triggered",
        diff={"job_id": job_id, "payload": data},
    )
    return run


def _decode_cursor(cursor: str | None) -> str | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raw = ""
    if not raw.startswith("r:"):
        raise ValidationFailed("invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}])
    return raw[2:]


def _encode_cursor(last_id: str) -> str:
    return base64.urlsafe_b64encode(f"r:{last_id}".encode()).decode().rstrip("=")


async def list_runs(
    session: AsyncSession,
    *,
    job_id: str | None = None,
    status: str | None = None,
    trigger_name: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    conds: list[Any] = []
    if job_id:
        conds.append(JobRun.job_id == job_id)
    if status:
        conds.append(JobRun.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    if trigger_name:
        conds.append(JobRun.trigger == trigger_name)
    if start:
        conds.append(JobRun.created_at >= start)
    if end:
        conds.append(JobRun.created_at < end)
    total = int(await session.scalar(select(func.count()).select_from(JobRun).where(*conds)) or 0)
    stmt = select(JobRun).where(*conds)
    before = _decode_cursor(cursor)
    if before:
        stmt = stmt.where(JobRun.id < before)
    rows = list((await session.scalars(stmt.order_by(JobRun.id.desc()).limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = _encode_cursor(rows[-1].id)
    return {"items": await runs_out(session, rows), "next_cursor": next_cursor, "total": total}


async def get_run(session: AsyncSession, run_id: str) -> JobRun:
    run = await session.get(JobRun, run_id)
    if run is None:
        raise NotFound(f"job run {run_id} not found")
    return run


async def retry_run(rt: Runtime, session: AsyncSession, ctx: AuthContext, run_id: str) -> JobRun:
    old = await get_run(session, run_id)
    if old.job_id == CONNECTOR_RUN_JOB:
        raise Conflict("connector runs cannot be retried here; start a new run on the connector")
    if old.status not in ("failed", "cancelled"):
        raise Conflict(f"only failed or cancelled runs can be retried (this one is {old.status})")
    spec = rt.modules.jobs.get(old.job_id)
    if spec is None or not rt.modules.owner_enabled(spec.module_id):
        raise NotFound(f"job {old.job_id!r} not found")
    run = await enqueue(
        session,
        old.job_id,
        old.payload,
        trigger="retry",
        triggered_by=ctx.principal_id,
        retry_of=old.id,
        modules=rt.modules,
    )
    await history.record(
        session,
        ctx,
        entity_type="job_run",
        entity_id=run.id,
        action="retried",
        diff={"job_id": old.job_id, "payload": dict(old.payload or {}), "retry_of": old.id},
    )
    return run


async def cancel_run(
    rt: Runtime, session: AsyncSession, ctx: AuthContext, run_id: str
) -> tuple[JobRun, JobRunInfo | None]:
    """Cancel a queued run or request cancellation of a running one. Returns the info for ``on_abandon``
    (queued runs only; the caller calls it after the commit)."""
    run = await get_run(session, run_id)
    abandon: JobRunInfo | None = None
    now = clock.now()
    if run.status == "queued":
        await session.execute(
            update(JobRun)
            .where(JobRun.id == run.id, JobRun.status == "queued")
            .values(status="cancelled", finished_at=now, error="cancelled before it started")
            .execution_options(synchronize_session=False)
        )
        abandon = JobRunInfo(run.id, run.job_id, dict(run.payload or {}), "cancelled", cancelled=True)
    elif run.status == "running":
        await session.execute(
            update(JobRun)
            .where(JobRun.id == run.id, JobRun.status == "running")
            .values(cancel_requested=True)
            .execution_options(synchronize_session=False)
        )
    else:
        raise Conflict(f"the run is already {run.status}")
    await history.record(
        session,
        ctx,
        entity_type="job_run",
        entity_id=run.id,
        action="cancelled",
        diff={"job_id": run.job_id, "payload": dict(run.payload or {})},
    )
    await session.flush()
    await session.refresh(run)
    return run, abandon


async def abandon_after_commit(rt: Runtime, info: JobRunInfo | None) -> None:
    if info is None:
        return
    spec = rt.modules.jobs.get(info.job_id)
    if spec is not None and spec.on_abandon is not None:
        await spec.on_abandon(info)


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


async def runner_status(rt: Runtime, session: AsyncSession) -> dict[str, Any]:
    now = clock.now()
    workers = (
        await session.scalars(
            select(JobWorker)
            .where(JobWorker.last_seen_at >= now - WORKER_LISTED)
            .order_by(JobWorker.started_at)
        )
    ).all()
    counts = dict((await session.execute(select(JobRun.status, func.count()).group_by(JobRun.status))).all())
    due = int(
        await session.scalar(
            select(func.count()).select_from(JobRun).where(JobRun.status == "queued", JobRun.run_after <= now)
        )
        or 0
    )
    oldest_due = await session.scalar(
        select(func.min(JobRun.run_after)).where(JobRun.status == "queued", JobRun.run_after <= now)
    )
    failed_24h = int(
        await session.scalar(
            select(func.count())
            .select_from(JobRun)
            .where(JobRun.status == "failed", JobRun.finished_at >= now - timedelta(hours=24))
        )
        or 0
    )
    undispatched = int(
        await session.scalar(
            select(func.count()).select_from(EventOutbox).where(EventOutbox.dispatched_at.is_(None))
        )
        or 0
    )
    pending_fresh = int(
        await session.scalar(
            select(func.count())
            .select_from(EventDelivery)
            .where(EventDelivery.status == "pending", EventDelivery.attempts == 0)
        )
        or 0
    )
    retrying = int(
        await session.scalar(
            select(func.count())
            .select_from(EventDelivery)
            .where(EventDelivery.status == "pending", EventDelivery.attempts > 0)
        )
        or 0
    )
    dead = int(
        await session.scalar(
            select(func.count()).select_from(EventDelivery).where(EventDelivery.status == "dead")
        )
        or 0
    )
    oldest_event = await session.scalar(
        select(func.min(EventOutbox.created_at)).where(EventOutbox.dispatched_at.is_(None))
    )
    oldest_delivery = await session.scalar(
        select(func.min(EventDelivery.created_at)).where(EventDelivery.status == "pending")
    )
    oldest = min((t for t in (oldest_event, oldest_delivery) if t is not None), default=None)
    return {
        "in_process": rt.settings.jobs_enabled,
        "workers": [
            {
                "id": w.id,
                "hostname": w.hostname,
                "pid": w.pid,
                "version": w.version,
                "in_process": w.in_process,
                "started_at": w.started_at,
                "last_seen_at": w.last_seen_at,
                "concurrency": w.concurrency,
                "running": w.running,
                "alive": w.last_seen_at >= now - WORKER_ALIVE,
            }
            for w in workers
        ],
        "queue": {
            "queued": int(counts.get("queued", 0)),
            "due": due,
            "running": int(counts.get("running", 0)),
            "failed_24h": failed_24h,
            "oldest_due_at": oldest_due,
        },
        "outbox": {
            "pending": undispatched + pending_fresh,
            "retrying": retrying,
            "dead": dead,
            "oldest_pending_at": oldest,
        },
    }


# ---------------------------------------------------------------------------
# Event deliveries
# ---------------------------------------------------------------------------


def subscribers(rt: Runtime) -> list[dict[str, Any]]:
    mm = rt.modules
    return [
        {"id": s.id, "module": s.module_id, "pattern": s.pattern, "enabled": mm.owner_enabled(s.module_id)}
        for s in sorted(mm.subscribers.values(), key=lambda s: s.id)
    ]


def delivery_out(d: EventDelivery, ev: EventOutbox) -> dict[str, Any]:
    return {
        "id": d.id,
        "event_id": d.event_id,
        "event_name": ev.name,
        "event_at": ev.occurred_at,
        "payload": dict(ev.payload or {}),
        "subscriber": d.subscriber_id,
        "status": d.status,
        "attempts": d.attempts,
        "next_attempt_at": d.next_attempt_at if d.status == "pending" else None,
        "last_error": d.last_error,
        "delivered_at": d.delivered_at,
    }


async def list_deliveries(
    session: AsyncSession,
    *,
    status: str | None = None,
    subscriber: str | None = None,
    event: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    conds: list[Any] = [EventDelivery.event_id == EventOutbox.id]
    if status:
        conds.append(EventDelivery.status.in_([s.strip() for s in status.split(",") if s.strip()]))
    if subscriber:
        conds.append(EventDelivery.subscriber_id == subscriber)
    if event:
        conds.append(EventOutbox.name == event)
    total = int(
        await session.scalar(
            select(func.count()).select_from(EventDelivery).join(EventOutbox, conds[0]).where(*conds[1:])
        )
        or 0
    )
    stmt = select(EventDelivery, EventOutbox).join(EventOutbox, conds[0]).where(*conds[1:])
    if cursor:
        try:
            before = int(cursor)
        except ValueError:
            raise ValidationFailed(
                "invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}]
            ) from None
        stmt = stmt.where(EventDelivery.id < before)
    rows = list((await session.execute(stmt.order_by(EventDelivery.id.desc()).limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = str(rows[-1][0].id)
    return {"items": [delivery_out(d, ev) for d, ev in rows], "next_cursor": next_cursor, "total": total}


async def retry_delivery(session: AsyncSession, ctx: AuthContext, delivery_id: int) -> dict[str, Any]:
    d = await session.get(EventDelivery, delivery_id)
    if d is None:
        raise NotFound(f"event delivery {delivery_id} not found")
    if d.status != "dead":
        raise Conflict(f"only dead deliveries can be retried (this one is {d.status})")
    d.status = "pending"
    d.attempts = 0
    d.next_attempt_at = clock.now()
    d.lease_owner = None
    d.lease_expires_at = None
    await history.record(
        session,
        ctx,
        entity_type="event_delivery",
        entity_id=str(d.id),
        action="retried",
        diff={"event_id": d.event_id, "subscriber": d.subscriber_id},
    )
    await session.flush()
    ev = await session.get(EventOutbox, d.event_id)
    if not (ev is not None):
        raise RuntimeError("internal invariant violated")
    from assetra.core.jobs.queue import wake_after_commit

    wake_after_commit(session)
    return delivery_out(d, ev)
