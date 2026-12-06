"""The runner loop: ticks schedules, reaps lost leases, dispatches the outbox and executes claimed jobs.

One loop runs in every app process with ``ASSETRA_JOBS_ENABLED=true`` and in every ``assetra worker``. Each
step is a short transaction; a step that finds nothing costs one indexed read and takes no write lock, so an
idle runner neither blocks SQLite writers nor logs anything.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import secrets
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.dialects import postgresql, sqlite

from assetra import __version__
from assetra.core import clock, events
from assetra.core.jobs import cron
from assetra.core.jobs.context import JobContext
from assetra.core.jobs.errors import JobError
from assetra.core.jobs.outbox import Outbox
from assetra.core.jobs.queue import (
    AlreadyQueued,
    claim,
    enqueue,
    expired_leases,
    finish_run,
    has_due,
    heartbeat,
    register_waker,
    release_run,
    unregister_waker,
)
from assetra.core.jobs.spec import JobRunInfo, JobSpec
from assetra.core.models import JobRun, JobSchedule, JobWorker

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from assetra.core.runtime import Runtime

log = logging.getLogger("assetra.jobs")

WORKER_BEAT_SECONDS = 15
# Owner kinds of schedules other than plain jobs register a starter (connectors: start a connector run).
ScheduleStarter = Callable[["AsyncSession", JobSchedule], Awaitable[str | None]]
_schedule_starters: dict[str, ScheduleStarter] = {}
_schedule_available: dict[str, Callable[[Runtime, JobSchedule], Awaitable[bool]]] = {}


def register_schedule_owner(
    kind: str, starter: ScheduleStarter, available: Callable[[Runtime, JobSchedule], Awaitable[bool]]
) -> None:
    """``starter`` enqueues the run of a due schedule (returns the job run id, ``None`` when skipped)."""
    _schedule_starters[kind] = starter
    _schedule_available[kind] = available


def make_worker_id(settings_id: str | None = None) -> str:
    if settings_id:
        return settings_id[:120]
    return f"{socket.gethostname()[:80]}:{os.getpid()}:{secrets.token_hex(3)}"


@dataclass
class _Running:
    run: JobRun
    spec: JobSpec
    task: asyncio.Task[None] | None = None
    reason: str | None = None  # cancel, lost, shutdown
    beat: asyncio.Task[None] | None = field(default=None, repr=False)


class JobRunner:
    def __init__(
        self,
        rt: Runtime,
        *,
        worker_id: str | None = None,
        in_process: bool = True,
        concurrency: int | None = None,
        poll_seconds: float | None = None,
        lease_seconds: int | None = None,
        shutdown_grace: float | None = None,
    ) -> None:
        s = rt.settings
        self.rt = rt
        self.worker_id = make_worker_id(worker_id or s.worker_id)
        self.in_process = in_process
        self.concurrency = concurrency or s.jobs_concurrency
        self.poll_seconds = poll_seconds or s.jobs_poll_seconds
        self.lease_seconds = lease_seconds or s.jobs_lease_seconds
        self.shutdown_grace = s.jobs_shutdown_grace_seconds if shutdown_grace is None else shutdown_grace
        self.outbox = Outbox(rt, self.worker_id)
        self.running: dict[str, _Running] = {}
        self.stopping = False
        self._wake = asyncio.Event()
        self._loop_task: asyncio.Task[None] | None = None
        self._last_worker_beat = 0.0

    # -- lifecycle ------------------------------------------------------------------------

    def start(self) -> None:
        register_waker(self._wake)
        self._loop_task = asyncio.create_task(self.run_forever(), name="assetra-job-runner")

    async def stop(self) -> None:
        """Stop claiming, give running jobs the grace period, then release them to the queue."""
        self.stopping = True
        self._wake.set()
        if self._loop_task is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._loop_task
        tasks = [r.task for r in self.running.values() if r.task is not None]
        if tasks:
            _done, pending = await asyncio.wait(tasks, timeout=self.shutdown_grace)
            for r in list(self.running.values()):
                if r.task in pending:
                    r.reason = "shutdown"
                    r.task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        await self.outbox.stop()
        unregister_waker(self._wake)

    async def run_forever(self) -> None:
        await self._register_worker()
        while not self.stopping:
            try:
                await self.step()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("job runner step failed; retrying after the poll interval")
            await self._wait()

    async def _wait(self) -> None:
        if self.stopping:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), timeout=self.poll_seconds)
        self._wake.clear()

    async def step(self) -> bool:
        """One loop iteration; True if it found any work."""
        busy = False
        await self._worker_beat()
        busy |= await self.tick_schedules() > 0
        busy |= await self.reap_expired_leases() > 0
        busy |= await self.outbox.fan_out() > 0
        busy |= await self.outbox.deliver_due() > 0
        if not self.stopping:
            busy |= await self._claim_and_start() > 0
        return busy

    async def run_until_idle(self, max_iterations: int = 200) -> None:
        """Test helper: claim and execute (awaiting every task) until nothing is due."""
        register_waker(self._wake)
        try:
            for _ in range(max_iterations):
                busy = await self.step()
                tasks = [r.task for r in self.running.values() if r.task is not None]
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
                    busy = True
                if self.outbox.tasks:
                    await self.outbox.wait_idle()
                    busy = True
                if not busy:
                    return
            raise RuntimeError("run_until_idle: still busy after max_iterations")
        finally:
            unregister_waker(self._wake)

    # -- worker registration ---------------------------------------------------------------

    async def _register_worker(self) -> None:
        now = clock.now()
        async with self.rt.db.writing() as s:
            values = {
                "id": self.worker_id,
                "hostname": socket.gethostname()[:200],
                "pid": os.getpid(),
                "version": __version__,
                "in_process": self.in_process,
                "concurrency": self.concurrency,
                "running": 0,
                "started_at": now,
                "last_seen_at": now,
            }
            insert = postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert
            stmt = insert(JobWorker).values(values)
            stmt = stmt.on_conflict_do_update(
                index_elements=["id"],
                set_={k: stmt.excluded[k] for k in values if k != "id"},
            )
            await s.execute(stmt)
            await s.commit()
        self._last_worker_beat = asyncio.get_running_loop().time()

    async def _worker_beat(self) -> None:
        loop_time = asyncio.get_running_loop().time()
        if loop_time - self._last_worker_beat < WORKER_BEAT_SECONDS:
            return
        self._last_worker_beat = loop_time
        async with self.rt.db.writing() as s:
            res = await s.execute(
                update(JobWorker)
                .where(JobWorker.id == self.worker_id)
                .values(last_seen_at=clock.now(), running=len(self.running))
                .execution_options(synchronize_session=False)
            )
            await s.commit()
        if not getattr(res, "rowcount", 0):  # removed by retention (clock jump): register again
            await self._register_worker()

    # -- schedules -------------------------------------------------------------------------

    async def tick_schedules(self) -> int:
        now = clock.now()
        async with self.rt.db.sessionmaker() as s:
            keys = list(
                (
                    await s.scalars(
                        select(JobSchedule.key)
                        .where(JobSchedule.enabled.is_(True), JobSchedule.next_run_at <= now)
                        .order_by(JobSchedule.next_run_at)
                        .limit(50)
                    )
                ).all()
            )
        for key in keys:
            try:
                await self._tick_one(key)
            except Exception:
                log.exception("schedule %s could not be processed", key)
        return len(keys)

    async def _tick_one(self, key: str) -> None:
        now = clock.now()
        async with self.rt.db.writing() as s:
            sch = (
                await s.scalars(
                    select(JobSchedule)
                    .where(
                        JobSchedule.key == key, JobSchedule.enabled.is_(True), JobSchedule.next_run_at <= now
                    )
                    .with_for_update(skip_locked=True)
                )
            ).first()
            if sch is None:
                return
            old = sch.next_run_at
            try:
                nxt = cron.next_after(sch.cron, sch.timezone, now)
            except cron.CronError as exc:
                log.error("schedule %s has an invalid cron expression (%s); disabling its next run", key, exc)
                nxt = None
            res = await s.execute(
                update(JobSchedule)
                .where(JobSchedule.key == key, JobSchedule.next_run_at == old)
                .values(next_run_at=nxt)
                .execution_options(synchronize_session=False)
            )
            if not getattr(res, "rowcount", 0):
                await s.rollback()
                return  # another runner processed this tick
            if await self._schedule_available(sch):
                run_id = await self._start_scheduled(s, sch)
                values: dict[str, Any] = (
                    {"last_enqueued_at": now, "last_run_id": run_id} if run_id else {"last_skipped_at": now}
                )
                await s.execute(
                    update(JobSchedule)
                    .where(JobSchedule.key == key)
                    .values(**values)
                    .execution_options(synchronize_session=False)
                )
            await events.commit(s)

    async def _schedule_available(self, sch: JobSchedule) -> bool:
        if sch.owner_kind == "job":
            spec = self.rt.modules.jobs.get(sch.job_id)
            return spec is not None and self.rt.modules.owner_enabled(spec.module_id)
        check = _schedule_available.get(sch.owner_kind)
        return check is not None and await check(self.rt, sch)

    async def _start_scheduled(self, s: AsyncSession, sch: JobSchedule) -> str | None:
        if sch.owner_kind != "job":
            return await _schedule_starters[sch.owner_kind](s, sch)
        try:
            run = await enqueue(
                s, sch.job_id, sch.payload, trigger="schedule", schedule_key=sch.key, modules=self.rt.modules
            )
        except AlreadyQueued:
            return None
        return run.id

    # -- leases ----------------------------------------------------------------------------

    async def reap_expired_leases(self) -> int:
        now = clock.now()
        async with self.rt.db.sessionmaker() as s:
            found = await s.scalar(
                select(JobRun.id).where(JobRun.status == "running", JobRun.lease_expires_at < now).limit(1)
            )
        if found is None:
            return 0
        abandoned: list[tuple[JobSpec, JobRunInfo]] = []
        async with self.rt.db.writing() as s:
            rows = await expired_leases(s)
            for run in rows:
                if run.id in self.running:  # our own task: the heartbeat is late, not lost
                    continue
                spec = self.rt.modules.jobs.get(run.job_id)
                message = "lease expired (runner lost)"
                outcome = await finish_run(
                    s, run, spec, worker_id=None, status="failed", error=message, retry=True
                )
                log.warning("job run %s (%s): %s", run.id, run.job_id, message)
                if outcome.final_failure and spec is not None and spec.on_abandon is not None:
                    abandoned.append((spec, JobRunInfo(run.id, run.job_id, dict(run.payload or {}), message)))
            await events.commit(s)
        for spec, info in abandoned:
            await self._abandon(spec, info)
        return len(rows)

    # -- executing -------------------------------------------------------------------------

    def runnable_jobs(self) -> list[str]:
        mm = self.rt.modules
        return sorted(j.id for j in mm.jobs.values() if mm.owner_enabled(j.module_id))

    async def _claim_and_start(self) -> int:
        free = self.concurrency - len(self.running)
        runnable = self.runnable_jobs()
        if free <= 0 or not runnable:
            return 0
        async with self.rt.db.sessionmaker() as s:
            if not await has_due(s, runnable):
                return 0
        async with self.rt.db.writing() as s:
            runs = await claim(s, self.worker_id, runnable, free, self.lease_seconds)
        for run in runs:
            spec = self.rt.modules.jobs[run.job_id]
            entry = _Running(run=run, spec=spec)
            self.running[run.id] = entry
            entry.task = asyncio.create_task(self._execute(entry), name=f"job {run.job_id} {run.id}")
        return len(runs)

    async def _execute(self, entry: _Running) -> None:
        run, spec = entry.run, entry.spec
        ctx = JobContext(
            run_id=run.id,
            job_id=run.job_id,
            attempt=run.attempt,
            trigger=run.trigger,
            payload=dict(run.payload or {}),
            runtime=self.rt,
            triggered_by=run.triggered_by,
            _cancelled=lambda: entry.reason == "cancel",
        )
        entry.beat = asyncio.create_task(self._heartbeat(entry))
        try:
            try:
                async with asyncio.timeout(run.timeout_seconds):
                    result = await spec.fn(ctx)
            except TimeoutError:
                await self._fail(entry, f"timed out after {run.timeout_seconds}s", retry=True)
            except JobError as exc:
                await self._fail(entry, str(exc) or type(exc).__name__, retry=exc.retry)
            except asyncio.CancelledError:
                await self._after_cancel(entry)
            except Exception as exc:
                log.exception("job run %s (%s) failed", run.id, run.job_id)
                await self._fail(entry, f"{type(exc).__name__}: {exc}", retry=True)
            else:
                await self._finish(entry, result)
        finally:
            if entry.beat is not None:
                entry.beat.cancel()
            self.running.pop(run.id, None)
            self._wake.set()

    async def _heartbeat(self, entry: _Running) -> None:
        interval = max(1.0, self.lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                async with self.rt.db.writing() as s:
                    state = await heartbeat(s, entry.run.id, self.worker_id, self.lease_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("heartbeat of job run %s failed", entry.run.id, exc_info=True)
                continue
            if state is None:
                log.warning("job run %s lost its lease; cancelling the task", entry.run.id)
                entry.reason = "lost"
            elif state:
                entry.reason = "cancel"
            else:
                continue
            if entry.task is not None:
                entry.task.cancel()
            return

    async def check_cancel(self, run_id: str) -> None:
        """Test helper: process a cancel request of a running job right away (instead of at the heartbeat)."""
        entry = self.running.get(run_id)
        if entry is None:
            return
        async with self.rt.db.writing() as s:
            state = await heartbeat(s, run_id, self.worker_id, self.lease_seconds)
        if state and entry.task is not None:
            entry.reason = "cancel"
            entry.task.cancel()

    async def _finish(self, entry: _Running, result: Any) -> None:
        async with self.rt.db.writing() as s:
            await finish_run(
                s, entry.run, entry.spec, worker_id=self.worker_id, status="succeeded", result=result
            )
            await events.commit(s)

    async def _fail(self, entry: _Running, error: str, *, retry: bool) -> None:
        async with self.rt.db.writing() as s:
            outcome = await finish_run(
                s, entry.run, entry.spec, worker_id=self.worker_id, status="failed", error=error, retry=retry
            )
            await events.commit(s)
        if outcome.updated:
            log.warning(
                "job run %s (%s) attempt %d failed%s: %s",
                entry.run.id,
                entry.run.job_id,
                entry.run.attempt,
                "" if outcome.final_failure else ", retry queued",
                error[:300],
            )
        if outcome.final_failure and entry.spec.on_abandon is not None:
            await self._abandon(
                entry.spec, JobRunInfo(entry.run.id, entry.run.job_id, dict(entry.run.payload or {}), error)
            )

    async def _after_cancel(self, entry: _Running) -> None:
        run = entry.run
        if entry.reason == "shutdown":
            async with self.rt.db.writing() as s:
                await release_run(s, run.id, self.worker_id)
                await s.commit()
            log.info("job run %s (%s) released for another runner (shutdown)", run.id, run.job_id)
            return
        if entry.reason == "lost" or entry.reason is None:
            return  # reaped by another runner, or the loop itself is being cancelled
        async with self.rt.db.writing() as s:
            outcome = await finish_run(
                s, run, entry.spec, worker_id=self.worker_id, status="cancelled", error="cancelled on request"
            )
            await events.commit(s)
        if outcome.updated and entry.spec.on_abandon is not None:
            await self._abandon(
                entry.spec,
                JobRunInfo(
                    run.id, run.job_id, dict(run.payload or {}), "cancelled on request", cancelled=True
                ),
            )

    async def _abandon(self, spec: JobSpec, info: JobRunInfo) -> None:
        if spec.on_abandon is None:
            return
        try:
            await spec.on_abandon(info)
        except Exception:
            log.exception("on_abandon of %s failed for run %s", spec.id, info.run_id)


async def execute_inline(rt: Runtime, run: JobRun) -> JobRun:
    """Run one queued attempt in the calling process (``assetra jobs run --inline``)."""
    runner = JobRunner(rt, in_process=False, concurrency=1)
    async with rt.db.writing() as s:
        now = clock.now()
        res = await s.execute(
            update(JobRun)
            .where(JobRun.id == run.id, JobRun.status == "queued")
            .values(
                status="running",
                lease_owner=runner.worker_id,
                lease_expires_at=now + timedelta(seconds=runner.lease_seconds),
                heartbeat_at=now,
                started_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        await s.commit()
        if not getattr(res, "rowcount", 0):
            raise JobError("the run is no longer queued (a runner took it)", retry=False)
        claimed = await s.get(JobRun, run.id, populate_existing=True)
        if not (claimed is not None):
            raise RuntimeError("internal invariant violated")
    entry = _Running(run=claimed, spec=rt.modules.jobs[claimed.job_id])
    runner.running[claimed.id] = entry
    entry.task = asyncio.create_task(runner._execute(entry))
    await entry.task
    async with rt.db.sessionmaker() as s:
        final = await s.get(JobRun, run.id)
        if not (final is not None):
            raise RuntimeError("internal invariant violated")
        return final
