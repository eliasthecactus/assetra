"""PostgreSQL only: runners claim with SKIP LOCKED; each run executes once, a schedule tick enqueues once."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Mapping
from typing import Any

import pytest
from sqlalchemy import func, select

from assetra.core import clock, events
from assetra.core.jobs.context import JobContext
from assetra.core.jobs.queue import enqueue
from assetra.core.jobs.runner import JobRunner
from assetra.core.jobs.schedules import sync_schedules
from assetra.core.jobs.spec import JobSpec
from assetra.core.models import JobRun
from assetra.core.runtime import Runtime

EXECUTED: Counter[str] = Counter()


async def _work(ctx: JobContext) -> Mapping[str, Any] | None:
    EXECUTED[ctx.run_id] += 1
    await asyncio.sleep(0.005)
    return None


@pytest.fixture(autouse=True)
def _postgres_only(database_url: str) -> None:
    if not database_url.startswith("postgresql"):
        pytest.skip("concurrency of several runners needs PostgreSQL")


async def test_two_runners_execute_every_run_once(runtime: Runtime) -> None:
    EXECUTED.clear()
    spec = JobSpec(id="core.work", module_id="core", fn=_work, dedupe="none", max_attempts=1)
    runtime.modules.jobs[spec.id] = spec
    async with runtime.db.writing() as s:
        for i in range(200):
            await enqueue(s, spec.id, {"n": i}, trigger="manual", modules=runtime.modules)
        await events.commit(s)
    runners = [JobRunner(runtime, worker_id=f"w{i}", concurrency=8) for i in range(2)]
    await asyncio.gather(*(r.run_until_idle(max_iterations=500) for r in runners))
    async with runtime.db.sessionmaker() as s:
        statuses = Counter((await s.scalars(select(JobRun.status).where(JobRun.job_id == spec.id))).all())
    assert statuses == {"succeeded": 200}
    assert len(EXECUTED) == 200 and set(EXECUTED.values()) == {1}


async def test_one_schedule_tick_is_enqueued_once(runtime: Runtime) -> None:
    spec = JobSpec(id="core.tick", module_id="core", fn=_work, cron="* * * * *", timezone="UTC")
    runtime.modules.jobs[spec.id] = spec
    async with runtime.db.writing() as s:
        await sync_schedules(s, runtime.modules, runtime.settings)
        await s.commit()
    fake = clock.FakeClock()
    clock.set_clock(fake)
    try:
        fake.advance(120)
        runners = [JobRunner(runtime, worker_id=f"t{i}") for i in range(4)]
        await asyncio.gather(*(r.tick_schedules() for r in runners))
        async with runtime.db.sessionmaker() as s:
            count = await s.scalar(select(func.count()).select_from(JobRun).where(JobRun.job_id == spec.id))
        assert count == 1
    finally:
        clock.set_clock(None)
