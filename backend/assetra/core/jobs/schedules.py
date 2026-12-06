"""Schedule rows for registered jobs (synced at every start) and their admin changes."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core import clock
from assetra.core.jobs import cron
from assetra.core.models import JobSchedule
from assetra.core.modules import ModuleManager

_CONFIG_LOCK_ID = 0x41535943  # same lock as assetra.yaml: one process syncs at a time


def job_schedule_key(job_id: str) -> str:
    return f"job:{job_id}"


def compute_next(sch: JobSchedule) -> None:
    sch.next_run_at = cron.next_after(sch.cron, sch.timezone, clock.now()) if sch.enabled else None


async def sync_schedules(session: AsyncSession, modules: ModuleManager, settings: Settings) -> None:
    """Rows for every registered job with a default schedule; admin overrides are kept (caller commits)."""
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _CONFIG_LOCK_ID})
    rows = {
        r.key: r
        for r in (await session.scalars(select(JobSchedule).where(JobSchedule.owner_kind == "job"))).all()
    }
    wanted: set[str] = set()
    for spec in modules.jobs.values():
        if spec.cron is None:
            continue
        key = job_schedule_key(spec.id)
        wanted.add(key)
        row = rows.get(key)
        if row is None:
            row = JobSchedule(
                key=key,
                job_id=spec.id,
                owner_kind="job",
                owner_id=spec.id,
                cron=spec.cron,
                default_cron=spec.cron,
                timezone=spec.timezone or settings.timezone,
                payload={},
                enabled=True,
                updated_at=clock.now(),
            )
            compute_next(row)
            session.add(row)
            continue
        if row.default_cron != spec.cron:
            if row.cron == row.default_cron:  # not overridden: follow the new default
                row.cron = spec.cron
                compute_next(row)
            row.default_cron = spec.cron
        if row.enabled and row.next_run_at is None:
            compute_next(row)
    orphans = [k for k, r in rows.items() if k not in wanted and r.job_id not in modules.jobs]
    if orphans:
        await session.execute(delete(JobSchedule).where(JobSchedule.key.in_(orphans)))
    await session.flush()


def schedule_values(sch: JobSchedule) -> dict[str, Any]:
    return {"cron": sch.cron, "timezone": sch.timezone, "enabled": sch.enabled}
