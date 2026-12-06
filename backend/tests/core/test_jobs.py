"""Job queue, runner, schedules, durable outbox delivery, retention and the jobs admin API (no modules)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from assetkit import API, create, install_types, use
from fastapi import FastAPI
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from assetra.api.app import create_app
from assetra.config import Settings
from assetra.core import clock, events
from assetra.core.jobs import cron
from assetra.core.jobs.context import JobContext
from assetra.core.jobs.errors import JobError, RetryLater
from assetra.core.jobs.outbox import retry_delay
from assetra.core.jobs.queue import AlreadyQueued, enqueue
from assetra.core.jobs.retention import run_retention
from assetra.core.jobs.runner import JobRunner
from assetra.core.jobs.schedules import sync_schedules
from assetra.core.jobs.spec import Backoff, JobRunInfo, JobSpec, SubscriberSpec
from assetra.core.models import EventDelivery, EventOutbox, JobRun, JobSchedule, JobWorker
from assetra.core.modules import ModuleManager
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

ADMIN = AuthContext.system(source="api", name="test-admin")
START = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
CALLS: list[dict[str, Any]] = []
ABANDONED: list[JobRunInfo] = []


@pytest.fixture
def fake_clock() -> Iterator[clock.FakeClock]:
    c = clock.FakeClock(START)
    clock.set_clock(c)
    yield c
    clock.set_clock(None)


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    CALLS.clear()
    ABANDONED.clear()
    yield
    CALLS.clear()
    ABANDONED.clear()


class EchoPayload(BaseModel):
    text: str = Field(max_length=20)
    fail: str | None = None  # "error", "final", "slow"


async def _echo(ctx: JobContext) -> Mapping[str, Any] | None:
    CALLS.append({"attempt": ctx.attempt, "payload": dict(ctx.payload), "trigger": ctx.trigger})
    fail = ctx.payload.get("fail")
    if fail == "error":
        raise RuntimeError("boom")
    if fail == "final":
        raise JobError("cannot do that", retry=False)
    if fail == "slow":
        await asyncio.sleep(30)
    return {"echo": ctx.payload.get("text")}


async def _abandon(info: JobRunInfo) -> None:
    ABANDONED.append(info)


def add_job(rt: Runtime, name: str = "echo", **kw: Any) -> JobSpec:
    spec = JobSpec(
        id=f"core.{name}",
        module_id="core",
        fn=kw.pop("fn", _echo),
        payload=kw.pop("payload", EchoPayload),
        backoff=kw.pop("backoff", Backoff(base_seconds=30, factor=2, jitter=0)),
        on_abandon=kw.pop("on_abandon", _abandon),
        **kw,
    )
    rt.modules.jobs[spec.id] = spec
    return spec


async def queue(rt: Runtime, job_id: str = "core.echo", **payload: Any) -> JobRun:
    async with rt.db.writing() as s:
        run = await enqueue(s, job_id, payload, trigger="manual", modules=rt.modules)
        await events.commit(s)
        return run


async def run_of(rt: Runtime, run_id: str) -> JobRun:
    async with rt.db.sessionmaker() as s:
        run = await s.get(JobRun, run_id)
        assert run is not None
        return run


async def all_runs(rt: Runtime, job_id: str = "core.echo") -> list[JobRun]:
    async with rt.db.sessionmaker() as s:
        return list(
            (await s.scalars(select(JobRun).where(JobRun.job_id == job_id).order_by(JobRun.created_at))).all()
        )


@pytest.fixture
def api(app: FastAPI, client: httpx.AsyncClient) -> httpx.AsyncClient:
    use(app, ADMIN)
    return client


# -- cron ------------------------------------------------------------------------------------


def test_cron_validation_macros_and_dst() -> None:
    assert cron.validate("  */5   * * * * ") == "*/5 * * * *"
    assert cron.validate("@Daily") == "@Daily"
    for bad, msg in (
        ("", "empty"),
        ("@often", "unknown macro"),
        ("61 * * * *", "Bad minute"),
        ("x" * 130, "longer"),
    ):
        with pytest.raises(cron.CronError, match=msg):
            cron.validate(bad)
    with pytest.raises(cron.CronError, match="unknown time zone"):
        cron.next_runs("@hourly", "Mars/Olympus", START)
    assert cron.next_runs("@daily", "Europe/Zurich", datetime(2026, 1, 1, tzinfo=UTC)) == [
        datetime(2026, 1, 1, 23, 0, tzinfo=UTC)
    ]
    # spring forward (29.03.2026, 02:00 to 03:00 local): 02:30 does not exist, the run follows the gap
    spring = cron.next_runs("30 2 * * *", "Europe/Zurich", datetime(2026, 3, 28, 12, tzinfo=UTC), 2)
    assert spring == [datetime(2026, 3, 29, 1, 0, tzinfo=UTC), datetime(2026, 3, 30, 0, 30, tzinfo=UTC)]
    # fall back (25.10.2026): 02:30 local happens twice, the job runs once
    autumn = cron.next_runs("30 2 * * *", "Europe/Zurich", datetime(2026, 10, 24, 12, tzinfo=UTC), 2)
    assert autumn == [datetime(2026, 10, 25, 0, 30, tzinfo=UTC), datetime(2026, 10, 26, 1, 30, tzinfo=UTC)]


async def test_meta_cron_endpoint(api: httpx.AsyncClient, fake_clock: clock.FakeClock) -> None:
    r = await api.get(
        f"{API}/meta/cron", params={"expr": "0 6 * * 1-5", "timezone": "Europe/Zurich", "count": 3}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True and body["error"] is None
    assert body["next"][0] == "2026-06-02T04:00:00Z"
    assert len(body["next"]) == 3
    r = await api.get(f"{API}/meta/cron", params={"expr": "every day"})
    assert r.json()["valid"] is False and r.json()["error"] and r.json()["next"] == []
    for count in (0, 21):
        r = await api.get(f"{API}/meta/cron", params={"expr": "@daily", "count": count})
        assert r.status_code == 422


# -- queue and runner --------------------------------------------------------------------------


async def test_enqueue_dedupe_and_success(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime)
    run = await queue(runtime, text="hi")
    with pytest.raises(AlreadyQueued) as exc:
        await queue(runtime, text="again")
    assert exc.value.run.id == run.id
    runner = JobRunner(runtime, worker_id="w1")
    await runner.run_until_idle()
    done = await run_of(runtime, run.id)
    assert done.status == "succeeded" and done.result == {"echo": "hi"} and done.attempt == 1
    assert done.lease_owner is None and done.finished_at is not None
    assert CALLS == [{"attempt": 1, "payload": {"text": "hi"}, "trigger": "manual"}]
    await queue(runtime, text="next")  # the key is free again once the run finished


async def test_retry_backoff_final_failure_and_abandon(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime, max_attempts=3)
    await queue(runtime, text="x", fail="error")
    runner = JobRunner(runtime, worker_id="w1")
    await runner.run_until_idle()
    runs = await all_runs(runtime)
    assert [r.status for r in runs] == ["retried", "queued"]
    assert runs[1].attempt == 2 and runs[1].retry_of == runs[0].id
    assert runs[1].run_after == START + timedelta(seconds=30)
    await runner.run_until_idle()
    assert len(CALLS) == 1  # not due yet
    fake_clock.advance(30)
    await runner.run_until_idle()
    runs = await all_runs(runtime)
    assert runs[2].run_after == START + timedelta(seconds=30 + 60)
    fake_clock.advance(60)
    await runner.run_until_idle()
    runs = await all_runs(runtime)
    assert [r.status for r in runs] == ["retried", "retried", "failed"]
    assert runs[2].error == "RuntimeError: boom"
    assert [i.run_id for i in ABANDONED] == [runs[2].id]
    async with runtime.db.sessionmaker() as s:
        failed = (await s.scalars(select(EventOutbox).where(EventOutbox.name == "job.failed"))).all()
    assert [e.payload["final"] for e in failed] == [False, False, True]


async def test_job_error_without_retry_and_payload_validation(
    api: httpx.AsyncClient, runtime: Runtime, fake_clock: clock.FakeClock
) -> None:
    add_job(runtime)
    r = await api.post(f"{API}/admin/jobs/core.echo/run", json={"payload": {"text": "x" * 30}})
    assert r.status_code == 422
    assert r.json()["errors"][0]["field"] == "payload.text"
    r = await api.post(f"{API}/admin/jobs/core.echo/run", json={"payload": {"text": "a", "fail": "final"}})
    assert r.status_code == 202, r.text
    run_id = r.json()["id"]
    assert r.json()["status"] == "queued" and r.json()["trigger"] == "manual"
    await JobRunner(runtime, worker_id="w1").run_until_idle()
    run = await run_of(runtime, run_id)
    assert run.status == "failed" and run.error == "cannot do that"
    assert len(await all_runs(runtime)) == 1


async def test_timeout_counts_as_failure(runtime: Runtime) -> None:
    add_job(runtime, timeout=1, max_attempts=1)
    run = await queue(runtime, text="t", fail="slow")
    await JobRunner(runtime, worker_id="w1").run_until_idle()
    done = await run_of(runtime, run.id)
    assert done.status == "failed" and done.error == "timed out after 1s"


async def test_cancel_queued_and_running(
    api: httpx.AsyncClient, runtime: Runtime, fake_clock: clock.FakeClock
) -> None:
    add_job(runtime)
    run = await queue(runtime, text="q")
    r = await api.post(f"{API}/admin/job-runs/{run.id}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    r = await api.post(f"{API}/admin/job-runs/{run.id}/cancel")
    assert r.status_code == 409

    run = await queue(runtime, text="r", fail="slow")
    runner = JobRunner(runtime, worker_id="w1")
    await runner.step()
    assert run.id in runner.running
    r = await api.post(f"{API}/admin/job-runs/{run.id}/cancel")
    assert r.status_code == 200 and r.json()["cancel_requested"] is True and r.json()["status"] == "running"
    await runner.check_cancel(run.id)
    task = runner.running[run.id].task if run.id in runner.running else None
    if task is not None:
        await asyncio.gather(task, return_exceptions=True)
    done = await run_of(runtime, run.id)
    assert done.status == "cancelled"
    assert ABANDONED and ABANDONED[-1].cancelled is True


async def test_shutdown_releases_running_job(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime)
    run = await queue(runtime, text="s", fail="slow")
    runner = JobRunner(runtime, worker_id="w1", shutdown_grace=0)
    await runner.step()
    assert run.id in runner.running
    await runner.stop()
    back = await run_of(runtime, run.id)
    assert back.status == "queued" and back.lease_owner is None and back.attempt == 1


async def test_lost_lease_is_reaped(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime, max_attempts=1)
    run = await queue(runtime, text="l")
    async with runtime.db.writing() as s:
        await s.execute(
            update(JobRun)
            .where(JobRun.id == run.id)
            .values(status="running", lease_owner="gone", lease_expires_at=START - timedelta(seconds=1))
        )
        await s.commit()
    reaped = await JobRunner(runtime, worker_id="w1").reap_expired_leases()
    assert reaped == 1
    done = await run_of(runtime, run.id)
    assert done.status == "failed" and done.error == "lease expired (runner lost)"
    assert [i.run_id for i in ABANDONED] == [run.id]


async def test_retry_endpoint_and_listing(
    api: httpx.AsyncClient, runtime: Runtime, fake_clock: clock.FakeClock
) -> None:
    add_job(runtime, max_attempts=1)
    run = await queue(runtime, text="f", fail="error")
    await JobRunner(runtime, worker_id="w1").run_until_idle()
    r = await api.post(f"{API}/admin/job-runs/{run.id}/retry")
    assert r.status_code == 202, r.text
    retry = r.json()
    assert retry["retry_of"] == run.id and retry["trigger"] == "retry" and retry["status"] == "queued"
    r = await api.get(f"{API}/admin/job-runs", params={"job_id": "core.echo", "limit": 1})
    assert r.status_code == 200
    page = r.json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    r = await api.get(f"{API}/admin/job-runs", params={"cursor": page["next_cursor"], "job_id": "core.echo"})
    assert {i["id"] for i in r.json()["items"]} | {page["items"][0]["id"]} == {run.id, retry["id"]}
    r = await api.get(f"{API}/admin/job-runs", params={"status": "failed"})
    assert [i["id"] for i in r.json()["items"]] == [run.id]
    r = await api.get(f"{API}/admin/job-runs", params={"cursor": "bogus"})
    assert r.status_code == 422
    r = await api.get(f"{API}/admin/job-runs/{run.id}")
    assert r.status_code == 200 and r.json()["error"] == "RuntimeError: boom"
    r = await api.get(f"{API}/admin/job-runs/nope")
    assert r.status_code == 404
    r = await api.get(f"{API}/admin/jobs")
    echo = next(j for j in r.json()["items"] if j["id"] == "core.echo")
    assert echo["payload_schema"]["type"] == "object"
    assert echo["last_run"]["id"] in (run.id, retry["id"])
    r = await api.get(f"{API}/admin/jobs/status")
    assert r.status_code == 200 and "workers" in r.json()


async def test_jobs_api_permissions(app: FastAPI, client: httpx.AsyncClient, runtime: Runtime) -> None:
    from assetkit import make_principal, user_ctx

    pid = await make_principal(runtime, "Reader")
    use(app, user_ctx(pid, ["admin.jobs:read"]))
    assert (await client.get(f"{API}/admin/jobs")).status_code == 200
    r = await client.post(f"{API}/admin/jobs/core.retention/run")
    assert r.status_code == 403
    use(app, user_ctx(pid, []))
    assert (await client.get(f"{API}/admin/job-runs")).status_code == 403


# -- schedules -------------------------------------------------------------------------------


async def test_schedule_tick_misfire_and_override(
    api: httpx.AsyncClient, runtime: Runtime, fake_clock: clock.FakeClock
) -> None:
    add_job(runtime, "ticker", cron="*/10 * * * *", timezone="UTC", payload=None)
    async with runtime.db.writing() as s:
        await sync_schedules(s, runtime.modules, runtime.settings)
        await s.commit()
    r = await api.get(f"{API}/admin/job-schedules")
    sch = next(i for i in r.json()["items"] if i["key"] == "job:core.ticker")
    assert sch["cron"] == "*/10 * * * *" and sch["next_run_at"] == "2026-06-01T08:10:00Z"
    runner = JobRunner(runtime, worker_id="w1")
    assert await runner.tick_schedules() == 0
    fake_clock.advance(3 * 3600)  # several missed ticks: one run, not a backlog
    assert await runner.tick_schedules() == 1
    assert await runner.tick_schedules() == 0
    runs = await all_runs(runtime, "core.ticker")
    assert len(runs) == 1 and runs[0].trigger == "schedule" and runs[0].schedule_key == "job:core.ticker"
    r = await api.patch(f"{API}/admin/job-schedules/job:core.ticker", json={"cron": "every hour"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "cron"
    r = await api.patch(
        f"{API}/admin/job-schedules/job:core.ticker", json={"cron": "@hourly", "timezone": "Europe/Zurich"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["default_cron"] == "*/10 * * * *" and r.json()["next_run_at"] == "2026-06-01T12:00:00Z"
    # the next start keeps the admin override
    async with runtime.db.writing() as s:
        await sync_schedules(s, runtime.modules, runtime.settings)
        await s.commit()
    async with runtime.db.sessionmaker() as s:
        row = await s.get(JobSchedule, "job:core.ticker")
        assert row is not None and row.cron == "@hourly" and row.default_cron == "*/10 * * * *"
    r = await api.patch(f"{API}/admin/job-schedules/job:core.ticker", json={"enabled": False})
    assert r.json()["next_run_at"] is None
    r = await api.patch(f"{API}/admin/job-schedules/nope", json={"enabled": False})
    assert r.status_code == 404


async def test_schedule_skips_while_a_run_is_active(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime, "ticker", cron="@hourly", timezone="UTC", payload=None)
    async with runtime.db.writing() as s:
        await sync_schedules(s, runtime.modules, runtime.settings)
        await s.commit()
    runner = JobRunner(runtime, worker_id="w1")
    fake_clock.advance(3600)
    await runner.tick_schedules()
    fake_clock.advance(3600)
    await runner.tick_schedules()
    assert len(await all_runs(runtime, "core.ticker")) == 1
    async with runtime.db.sessionmaker() as s:
        row = await s.get(JobSchedule, "job:core.ticker")
        assert row is not None and row.last_skipped_at is not None


# -- durable outbox delivery ---------------------------------------------------------------------


async def test_durable_subscriber_retry_later_dead_and_manual_retry(
    api: httpx.AsyncClient, runtime: Runtime, fake_clock: clock.FakeClock
) -> None:
    seen: list[str] = []
    mode = {"value": "later"}

    async def handler(event: events.DomainEvent) -> None:
        seen.append(event.name)
        if mode["value"] == "later":
            raise RetryLater(120)
        if mode["value"] == "boom":
            raise RuntimeError("handler broke")

    runtime.modules.subscribers["core.watch"] = SubscriberSpec(
        id="core.watch", module_id="core", pattern="asset.created", handler=handler, max_attempts=3
    )
    await install_types(api)
    await create(api, type_key="appliance", name="S1")
    runner = JobRunner(runtime, worker_id="w1")
    await runner.run_until_idle()
    assert seen == ["asset.created"]
    r = await api.get(f"{API}/admin/event-deliveries", params={"subscriber": "core.watch"})
    (d,) = r.json()["items"]
    assert d["status"] == "pending" and d["attempts"] == 1 and "retry later" in d["last_error"]
    assert d["next_attempt_at"] == "2026-06-01T08:02:00Z"
    mode["value"] = "boom"
    fake_clock.advance(120)
    await runner.run_until_idle()
    fake_clock.advance(retry_delay(2))
    await runner.run_until_idle()
    r = await api.get(f"{API}/admin/event-deliveries", params={"status": "dead"})
    (d,) = r.json()["items"]
    assert d["attempts"] == 3 and d["last_error"] == "RuntimeError: handler broke"
    mode["value"] = "ok"
    r = await api.post(f"{API}/admin/event-deliveries/{d['id']}/retry")
    assert r.status_code == 200 and r.json()["status"] == "pending"
    await runner.run_until_idle()
    async with runtime.db.sessionmaker() as s:
        row = await s.get(EventDelivery, d["id"])
        assert row is not None and row.status == "delivered"
    r = await api.post(f"{API}/admin/event-deliveries/{d['id']}/retry")
    assert r.status_code == 409
    r = await api.get(f"{API}/admin/event-subscribers")
    assert any(i["id"] == "core.watch" for i in r.json()["items"])


# -- retention -----------------------------------------------------------------------------------


async def test_retention_removes_old_rows(runtime: Runtime, fake_clock: clock.FakeClock) -> None:
    add_job(runtime)
    old = await queue(runtime, text="old")
    await JobRunner(runtime, worker_id="w1").run_until_idle()
    async with runtime.db.writing() as s:
        s.add(
            JobWorker(
                id="ghost",
                hostname="h",
                pid=1,
                version="0",
                in_process=False,
                concurrency=1,
                running=0,
                started_at=START,
                last_seen_at=START,
            )
        )
        await s.commit()
    fake_clock.advance(31 * 86400)
    fresh = await queue(runtime, text="new")
    out = await run_retention(runtime)
    assert out["job_runs_deleted"] == 1 and out["workers_deleted"] >= 1
    async with runtime.db.sessionmaker() as s:
        assert await s.get(JobRun, old.id) is None
        assert await s.get(JobRun, fresh.id) is not None


# -- in-process runner of the app ------------------------------------------------------------------


async def test_app_with_jobs_enabled_is_quiet_when_idle(
    settings: Settings, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = 0
    original = JobRunner.step

    async def counting(self: JobRunner) -> bool:
        nonlocal steps
        steps += 1
        return await original(self)

    monkeypatch.setattr(JobRunner, "step", counting)
    on = settings.model_copy(update={"jobs_enabled": True, "jobs_poll_seconds": 0.5})
    modules = ModuleManager.discover()
    for lm in modules.modules.values():
        lm.module.default_enabled = False  # type: ignore[misc]
    application = create_app(on, modules)
    caplog.set_level(logging.DEBUG, logger="assetra.jobs")
    caplog.set_level(logging.DEBUG, logger="assetra.outbox")
    async with application.router.lifespan_context(application):
        runner = application.state.job_runner
        assert runner is not None
        await asyncio.sleep(1.6)
        rt: Runtime = application.state.runtime
        async with rt.db.sessionmaker() as s:
            worker = await s.get(JobWorker, runner.worker_id)
            assert worker is not None and worker.in_process is True
            sch = await s.get(JobSchedule, "job:core.retention")
            assert sch is not None and sch.next_run_at is not None
    assert 2 <= steps <= 6  # one step per poll interval, no busy loop
    noisy = [
        r
        for r in caplog.records
        if r.name in ("assetra.jobs", "assetra.outbox") and r.levelno >= logging.INFO
    ]
    assert noisy == []
