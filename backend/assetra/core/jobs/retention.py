"""``core.retention``: removes old job runs, outbox rows, connector runs and dead runner registrations."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import and_, delete, exists, or_, select, update

from assetra.core import clock
from assetra.core.jobs.queue import FINISHED
from assetra.core.models import ConnectorRun, EventDelivery, EventOutbox, JobRun, JobWorker

if TYPE_CHECKING:
    from assetra.core.runtime import Runtime

WORKER_KEEP = timedelta(hours=24)


async def run_retention(rt: Runtime) -> dict[str, Any]:
    s = rt.settings
    now = clock.now()
    jobs_cutoff = now - timedelta(days=s.jobs_retention_days)
    events_cutoff = now - timedelta(days=s.events_retention_days)
    dead_cutoff = now - timedelta(days=2 * s.events_retention_days)
    runs_cutoff = now - timedelta(days=s.connector_run_retention_days)
    out: dict[str, Any] = {}
    async with rt.db.writing() as db:
        res = await db.execute(
            update(EventDelivery)
            .where(EventDelivery.status == "pending", EventDelivery.created_at < events_cutoff)
            .values(
                status="dead", last_error="expired (older than the event retention)", next_attempt_at=None
            )
            .execution_options(synchronize_session=False)
        )
        out["deliveries_expired"] = getattr(res, "rowcount", 0) or 0
        keep = exists(
            select(EventDelivery.id).where(
                EventDelivery.event_id == EventOutbox.id,
                or_(
                    EventDelivery.status == "pending",
                    and_(EventDelivery.status == "dead", EventDelivery.created_at >= dead_cutoff),
                ),
            )
        )
        res = await db.execute(
            delete(EventOutbox)
            .where(EventOutbox.dispatched_at.is_not(None), EventOutbox.created_at < events_cutoff, ~keep)
            .execution_options(synchronize_session=False)
        )
        out["events_deleted"] = getattr(res, "rowcount", 0) or 0
        res = await db.execute(
            delete(JobRun)
            .where(JobRun.status.in_(FINISHED), JobRun.finished_at < jobs_cutoff)
            .execution_options(synchronize_session=False)
        )
        out["job_runs_deleted"] = getattr(res, "rowcount", 0) or 0
        res = await db.execute(
            delete(ConnectorRun)
            .where(ConnectorRun.finished_at.is_not(None), ConnectorRun.finished_at < runs_cutoff)
            .execution_options(synchronize_session=False)
        )
        out["connector_runs_deleted"] = getattr(res, "rowcount", 0) or 0
        res = await db.execute(
            delete(JobWorker)
            .where(JobWorker.last_seen_at < now - WORKER_KEEP)
            .execution_options(synchronize_session=False)
        )
        out["workers_deleted"] = getattr(res, "rowcount", 0) or 0
        await db.commit()
    return out
