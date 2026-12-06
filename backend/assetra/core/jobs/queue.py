"""Queue operations on ``job_run``: enqueue (in the caller's transaction), claim, heartbeat, finish, reap.

Claiming is one atomic ``UPDATE ... WHERE id IN (SELECT ... FOR UPDATE SKIP LOCKED) RETURNING``: on PostgreSQL
several runners skip each other's rows, on SQLite the statement runs under the single writer. Every state
change after the claim is conditional on ``lease_owner`` and ``status = 'running'``, so a runner that lost its
lease (the reaper failed the attempt) cannot overwrite the outcome.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import select, text, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, events
from assetra.core.db import uuid7
from assetra.core.errors import Conflict, NotFound
from assetra.core.jobs.spec import JobSpec
from assetra.core.models import JobRun
from assetra.core.modules import ModuleManager

log = logging.getLogger("assetra.jobs")

ACTIVE = ("queued", "running")
FINISHED = ("succeeded", "failed", "retried", "cancelled")
_ACTIVE_WHERE = text("status IN ('queued', 'running')")
RESULT_MAX_BYTES = 16 * 1024
ERROR_MAX = 4000
_UNSET: Any = object()

# ---------------------------------------------------------------------------
# Waking runners of this process after a commit that queued work
# ---------------------------------------------------------------------------

_wake_events: set[asyncio.Event] = set()


def register_waker(ev: asyncio.Event) -> None:
    _wake_events.add(ev)


def unregister_waker(ev: asyncio.Event) -> None:
    _wake_events.discard(ev)


def wake() -> None:
    """Let the runners of this process look for work now instead of at their next poll."""
    for ev in list(_wake_events):
        ev.set()


def wake_after_commit(session: AsyncSession) -> None:
    sync = session.sync_session
    if sync.info.get("assetra_jobs_wake"):
        return
    sync.info["assetra_jobs_wake"] = True

    @sa_event.listens_for(sync, "after_commit")
    def _after_commit(_s: Any) -> None:
        wake()


# ---------------------------------------------------------------------------
# Enqueue
# ---------------------------------------------------------------------------


class AlreadyQueued(Conflict):
    """A run with the same dedupe key is queued or running."""

    def __init__(self, run: JobRun) -> None:
        super().__init__(f"a run of {run.job_id} is already {run.status}", run_id=run.id, code="run_active")
        self.run = run


def _insert(session: AsyncSession) -> Any:
    return postgresql.insert if session.get_bind().dialect.name == "postgresql" else sqlite.insert


def _modules(modules: ModuleManager | None) -> ModuleManager:
    if modules is not None:
        return modules
    from assetra.core.runtime import get_runtime

    return get_runtime().modules


async def enqueue(
    session: AsyncSession,
    job_id: str,
    payload: Mapping[str, Any] | None = None,
    *,
    trigger: str,
    triggered_by: str | None = None,
    run_after: datetime | None = None,
    dedupe_key: str | None = _UNSET,
    schedule_key: str | None = None,
    retry_of: str | None = None,
    attempt: int = 1,
    modules: ModuleManager | None = None,
) -> JobRun:
    """Queue a run in the caller's transaction (rolled back with it). ``AlreadyQueued`` on a dedupe
    conflict; the runners of this process are woken after the commit."""
    spec = _modules(modules).jobs.get(job_id)
    if spec is None:
        raise NotFound(f"job {job_id!r} is not registered")
    data = dict(payload or {})
    key = spec.dedupe_key(data) if dedupe_key is _UNSET else dedupe_key
    now = clock.now()
    run_id = uuid7()
    stmt = _insert(session)(JobRun).values(
        id=run_id,
        job_id=spec.id,
        module_id=spec.module_id,
        schedule_key=schedule_key,
        payload=data,
        status="queued",
        trigger=trigger,
        triggered_by=triggered_by,
        attempt=attempt,
        max_attempts=spec.max_attempts,
        retry_of=retry_of,
        dedupe_key=key,
        run_after=run_after or now,
        timeout_seconds=max(1, int(spec.timeout)),
        cancel_requested=False,
        created_at=now,
    )
    if key is not None:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"], index_where=_ACTIVE_WHERE)
    inserted = (await session.execute(stmt.returning(JobRun.id))).scalar()
    if inserted is None:
        active = (
            await session.scalars(select(JobRun).where(JobRun.dedupe_key == key, JobRun.status.in_(ACTIVE)))
        ).first()
        if active is None:  # finished between the conflict and the read: try once more
            return await enqueue(
                session,
                job_id,
                data,
                trigger=trigger,
                triggered_by=triggered_by,
                run_after=run_after,
                dedupe_key=key,
                schedule_key=schedule_key,
                retry_of=retry_of,
                attempt=attempt,
                modules=modules,
            )
        raise AlreadyQueued(active)
    run = await session.get(JobRun, run_id)
    if not (run is not None):
        raise RuntimeError("internal invariant violated")
    wake_after_commit(session)
    return run


async def active_run(session: AsyncSession, dedupe_key: str) -> JobRun | None:
    return (
        await session.scalars(
            select(JobRun).where(JobRun.dedupe_key == dedupe_key, JobRun.status.in_(ACTIVE))
        )
    ).first()


# ---------------------------------------------------------------------------
# Runner side
# ---------------------------------------------------------------------------


async def has_due(session: AsyncSession, runnable: Sequence[str]) -> bool:
    if not runnable:
        return False
    found = await session.scalar(
        select(JobRun.id)
        .where(JobRun.status == "queued", JobRun.run_after <= clock.now(), JobRun.job_id.in_(list(runnable)))
        .limit(1)
    )
    return found is not None


async def claim(
    session: AsyncSession, worker_id: str, runnable: Sequence[str], free: int, lease_seconds: int
) -> list[JobRun]:
    if free <= 0 or not runnable:
        return []
    now = clock.now()
    due = (
        select(JobRun.id)
        .where(JobRun.status == "queued", JobRun.run_after <= now, JobRun.job_id.in_(list(runnable)))
        .order_by(JobRun.run_after, JobRun.id)
        .limit(free)
        .with_for_update(skip_locked=True)
    )
    stmt = (
        update(JobRun)
        .where(JobRun.id.in_(due))
        .values(
            status="running",
            lease_owner=worker_id,
            lease_expires_at=now + timedelta(seconds=lease_seconds),
            heartbeat_at=now,
            started_at=now,
        )
        .returning(JobRun)
        .execution_options(synchronize_session=False)
    )
    rows = list((await session.scalars(stmt)).all())
    await session.commit()
    return sorted(rows, key=lambda r: (r.run_after, r.id))


async def heartbeat(session: AsyncSession, run_id: str, worker_id: str, lease_seconds: int) -> bool | None:
    """Extend the lease. ``None``: the lease was lost; otherwise ``cancel_requested``."""
    now = clock.now()
    result = await session.execute(
        update(JobRun)
        .where(JobRun.id == run_id, JobRun.lease_owner == worker_id, JobRun.status == "running")
        .values(lease_expires_at=now + timedelta(seconds=lease_seconds), heartbeat_at=now)
        .returning(JobRun.cancel_requested)
        .execution_options(synchronize_session=False)
    )
    row = result.first()
    await session.commit()
    return None if row is None else bool(row[0])


def _bounded_result(result: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if result is None:
        return None
    try:
        data = json.loads(json.dumps(dict(result), default=str))
    except (TypeError, ValueError):
        return {"error": "result is not JSON-serialisable"}
    if len(json.dumps(data)) > RESULT_MAX_BYTES:
        return {"truncated": True}
    return data if isinstance(data, dict) else {"value": data}


@dataclass
class Outcome:
    """What ``finish_run`` did: ``final`` failure (no further attempt), ``next_run`` id of a retry."""

    updated: bool
    final_failure: bool = False
    next_run_id: str | None = None


def _duration_ms(run: JobRun, now: datetime) -> int | None:
    return int((now - run.started_at).total_seconds() * 1000) if run.started_at else None


async def finish_run(
    session: AsyncSession,
    run: JobRun,
    spec: JobSpec | None,
    *,
    worker_id: str | None,
    status: str,
    result: Mapping[str, Any] | None = None,
    error: str | None = None,
    retry: bool = False,
) -> Outcome:
    """Record the outcome of a running attempt (caller commits). ``status``: succeeded, failed, cancelled.

    A retryable failure with attempts left becomes ``retried`` plus a new queued attempt with backoff.
    """
    now = clock.now()
    attempts_left = spec is not None and run.attempt < run.max_attempts
    final_status = status
    if status == "failed" and retry and attempts_left:
        final_status = "retried"
    conds = [JobRun.id == run.id, JobRun.status == "running"]
    if worker_id is not None:
        conds.append(JobRun.lease_owner == worker_id)
    res = await session.execute(
        update(JobRun)
        .where(*conds)
        .values(
            status=final_status,
            finished_at=now,
            duration_ms=_duration_ms(run, now),
            result=_bounded_result(result),
            error=(error or None) and str(error)[:ERROR_MAX],
            lease_owner=None,
            lease_expires_at=None,
        )
        .execution_options(synchronize_session=False)
    )
    if not getattr(res, "rowcount", 0):
        return Outcome(updated=False)
    outcome = Outcome(updated=True, final_failure=final_status == "failed")
    if final_status == "retried" and spec is not None:
        nxt = await enqueue(
            session,
            run.job_id,
            run.payload,
            trigger="retry",
            triggered_by=run.triggered_by,
            run_after=now + timedelta(seconds=spec.backoff.delay(run.attempt)),
            dedupe_key=run.dedupe_key,
            schedule_key=run.schedule_key,
            retry_of=run.id,
            attempt=run.attempt + 1,
        )
        outcome.next_run_id = nxt.id
    if final_status in ("failed", "retried"):
        events.stage(
            session,
            events.DomainEvent(
                name="job.failed",
                payload={
                    "job_id": run.job_id,
                    "run_id": run.id,
                    "attempt": run.attempt,
                    "final": final_status == "failed",
                },
                source="job",
            ),
        )
    return outcome


async def release_run(session: AsyncSession, run_id: str, worker_id: str) -> None:
    """Shutdown: hand a running attempt back to the queue without counting it."""
    await session.execute(
        update(JobRun)
        .where(JobRun.id == run_id, JobRun.lease_owner == worker_id, JobRun.status == "running")
        .values(
            status="queued",
            lease_owner=None,
            lease_expires_at=None,
            heartbeat_at=None,
            started_at=None,
            run_after=clock.now(),
        )
        .execution_options(synchronize_session=False)
    )


async def expired_leases(session: AsyncSession, limit: int = 50) -> list[JobRun]:
    now = clock.now()
    stmt = (
        select(JobRun)
        .where(JobRun.status == "running", JobRun.lease_expires_at < now)
        .order_by(JobRun.lease_expires_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    return list((await session.scalars(stmt)).all())


async def cancel_queued_of_module(session: AsyncSession, modules: ModuleManager, module_id: str) -> int:
    """A module is being disabled: cancel its queued job runs and queued runs of its connector kinds."""
    from assetra.core.models import ConnectorInstance, ConnectorRun

    now = clock.now()
    message = f"module {module_id} was disabled"
    res = await session.execute(
        update(JobRun)
        .where(JobRun.module_id == module_id, JobRun.status == "queued")
        .values(status="cancelled", finished_at=now, error=message)
        .execution_options(synchronize_session=False)
    )
    count = int(getattr(res, "rowcount", 0) or 0)
    kinds = [k for k, (mid, _cls) in modules.kinds.items() if mid == module_id]
    if kinds:
        rows = (
            await session.execute(
                select(ConnectorRun.id, ConnectorRun.job_run_id)
                .join(ConnectorInstance, ConnectorInstance.id == ConnectorRun.instance_id)
                .where(ConnectorInstance.kind.in_(kinds), ConnectorRun.status == "queued")
            )
        ).all()
        run_ids = [r[0] for r in rows]
        job_ids = [r[1] for r in rows if r[1]]
        if run_ids:
            await session.execute(
                update(ConnectorRun)
                .where(ConnectorRun.id.in_(run_ids), ConnectorRun.status == "queued")
                .values(status="cancelled", finished_at=now, error=message, stale_phase="skipped_failed")
                .execution_options(synchronize_session=False)
            )
        if job_ids:
            res = await session.execute(
                update(JobRun)
                .where(JobRun.id.in_(job_ids), JobRun.status == "queued")
                .values(status="cancelled", finished_at=now, error=message)
                .execution_options(synchronize_session=False)
            )
            count += int(getattr(res, "rowcount", 0) or 0)
    return count
