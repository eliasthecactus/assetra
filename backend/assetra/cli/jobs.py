"""CLI commands since 1.2: ``worker``, ``jobs``, ``events`` and ``connectors``."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import signal
from typing import Any

from assetra.config import Settings


def _main() -> Any:
    from assetra.cli import main

    return main


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if hasattr(value, "isoformat"):
        return str(value.isoformat(timespec="seconds"))
    return str(value)


def _table(rows: list[list[Any]], header: list[str]) -> None:
    out = _main()._out
    cells = [header, *[[_fmt(c) for c in r] for r in rows]]
    widths = [max(len(r[i]) for r in cells) for i in range(len(header))]
    for r in cells:
        out("  ".join(c.ljust(w) for c, w in zip(r, widths, strict=True)).rstrip())


# ---------------------------------------------------------------------------
# worker
# ---------------------------------------------------------------------------


async def run_worker(settings: Settings, concurrency: int | None) -> None:
    from assetra.core.jobs.runner import JobRunner

    async with _main().runtime(settings) as rt:
        runner = JobRunner(rt, in_process=False, concurrency=concurrency)
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)
        runner.start()
        _main().log.info("worker %s started (concurrency %s)", runner.worker_id, runner.concurrency)
        await stop.wait()
        await runner.stop()


def cmd_worker(args: argparse.Namespace, settings: Settings) -> int:
    if settings.is_sqlite:
        raise _main().CliError(
            "a dedicated worker needs PostgreSQL; with SQLite the server runs jobs itself "
            "(ASSETRA_JOBS_ENABLED)"
        )
    asyncio.run(run_worker(settings, args.concurrency))
    return 0


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------


async def _jobs(settings: Settings, args: argparse.Namespace) -> None:
    from assetra.core import events
    from assetra.core.jobs import service
    from assetra.core.jobs.runner import execute_inline

    m = _main()
    ctx = m._cli_ctx()
    async with m.runtime(settings) as rt:
        if args.action == "list":
            async with rt.db.sessionmaker() as s:
                defs = await service.definitions(rt, s)
            _table(
                [
                    [
                        d["id"],
                        "yes" if d["enabled"] else "no",
                        (d.get("schedule") or {}).get("cron"),
                        (d.get("schedule") or {}).get("next_run_at"),
                        (d.get("last_run") or {}).get("status"),
                    ]
                    for d in defs
                ],
                ["JOB", "ENABLED", "SCHEDULE", "NEXT RUN", "LAST RUN"],
            )
            return
        if args.action == "runs":
            async with rt.db.sessionmaker() as s:
                items = (await service.list_runs(s, job_id=args.job, status=args.status, limit=args.limit))[
                    "items"
                ]
            _table(
                [
                    [
                        r["id"],
                        r["job_id"],
                        r["status"],
                        r["trigger"],
                        r["attempt"],
                        r["started_at"],
                        r["error"],
                    ]
                    for r in items
                ],
                ["RUN", "JOB", "STATUS", "TRIGGER", "ATTEMPT", "STARTED", "ERROR"],
            )
            return
        async with m.write_session(rt) as s:
            if args.action == "run":
                payload = json.loads(args.payload) if args.payload else None
                run = await service.trigger(rt, s, ctx, args.job_id, payload, trigger_name="cli")
            elif args.action == "retry":
                run = await service.retry_run(rt, s, ctx, args.run_id)
            else:
                run, abandon = await service.cancel_run(rt, s, ctx, args.run_id)
                await events.commit(s)
                await service.abandon_after_commit(rt, abandon)
                m._out(f"{run.id} {run.status}{' (cancel requested)' if run.cancel_requested else ''}")
                return
            await events.commit(s)
        if args.action == "run" and args.inline:
            final = await execute_inline(rt, run)
            m._out(f"{final.id} {final.status}" + (f": {final.error}" if final.error else ""))
            if final.result:
                m._out(json.dumps(final.result, default=str))
            return
        m._out(f"{run.id} queued")


def cmd_jobs(args: argparse.Namespace, settings: Settings) -> int:
    asyncio.run(_jobs(settings, args))
    return 0


# ---------------------------------------------------------------------------
# events
# ---------------------------------------------------------------------------


async def _events(settings: Settings, args: argparse.Namespace) -> None:
    from assetra.core import events
    from assetra.core.jobs import service

    m = _main()
    async with m.runtime(settings) as rt:
        if args.action == "deliveries":
            async with rt.db.sessionmaker() as s:
                page = await service.list_deliveries(s, status=args.status, limit=args.limit)
            _table(
                [
                    [d["id"], d["event_name"], d["subscriber"], d["status"], d["attempts"], d["last_error"]]
                    for d in page["items"]
                ],
                ["ID", "EVENT", "SUBSCRIBER", "STATUS", "ATTEMPTS", "LAST ERROR"],
            )
            return
        async with m.write_session(rt) as s:
            out = await service.retry_delivery(s, m._cli_ctx(), args.delivery_id)
            await events.commit(s)
        m._out(f"delivery {out['id']} queued again")


def cmd_events(args: argparse.Namespace, settings: Settings) -> int:
    asyncio.run(_events(settings, args))
    return 0


# ---------------------------------------------------------------------------
# connectors
# ---------------------------------------------------------------------------


async def _connectors(settings: Settings, args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from assetra.core import events
    from assetra.core.connectors import instances, runs
    from assetra.core.jobs.runner import execute_inline
    from assetra.core.models import ConnectorInstance, ConnectorRun, JobRun

    m = _main()
    ctx = m._cli_ctx()
    async with m.runtime(settings) as rt:
        if args.action == "list":
            async with rt.db.sessionmaker() as s:
                rows = sorted(
                    (await s.scalars(select(ConnectorInstance))).all(), key=lambda r: r.name.lower()
                )
                out = await instances.instances_out(rt, s, rows)
            _table(
                [
                    [
                        i["id"],
                        i["kind"],
                        i["name"],
                        "yes" if i["enabled"] else "no",
                        i["mode"],
                        i["schedule"],
                        (i["last_run"] or {}).get("status"),
                        i["stats"]["links"],
                    ]
                    for i in out
                ],
                ["ID", "KIND", "NAME", "ENABLED", "MODE", "SCHEDULE", "LAST RUN", "LINKS"],
            )
            return 0
        if args.action == "test":
            async with m.write_session(rt) as s:
                inst = await instances.get_instance(s, args.instance_id)
                result = await instances.test_connection(
                    rt, s, ctx, inst.kind, dict(inst.config or {}), None, inst=inst
                )
                await events.commit(s)
            m._out(("ok: " if result["ok"] else "failed: ") + result["message"])
            for d in result["details"]:
                m._out(f"  {d['label']}: {d['value']}")
            return 0 if result["ok"] else 1
        async with m.write_session(rt) as s:
            inst = await instances.get_instance(s, args.instance_id, for_update=True)
            scope = {"asset_ids": args.asset} if args.asset else None
            run = await runs.start_run(
                s, rt.modules, inst, ctx=ctx, trigger="cli", dry_run=args.dry_run, scope=scope
            )
            run_id, job_id = run.id, run.job_run_id
            await events.commit(s)
        if not args.inline:
            m._out(f"connector run {run_id} queued")
            return 0
        async with rt.db.sessionmaker() as s:
            job = await s.get(JobRun, job_id)
        if not (job is not None):
            raise RuntimeError("internal invariant violated")
        await execute_inline(rt, job)
        async with rt.db.sessionmaker() as s:
            final = await s.get(ConnectorRun, run_id)
            if not (final is not None):
                raise RuntimeError("internal invariant violated")
            m._out(f"connector run {final.id}: {final.status}" + (f" ({final.error})" if final.error else ""))
            m._out(json.dumps(final.counts, sort_keys=True))
        return 0 if final.status in ("succeeded", "completed_with_errors") else 1


def cmd_connectors(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(_connectors(settings, args))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def register(sub: Any) -> None:
    p = sub.add_parser("worker", help="run jobs and event deliveries in a dedicated process (PostgreSQL)")
    p.add_argument("--concurrency", type=int, default=None, help="default: ASSETRA_JOBS_CONCURRENCY")
    p.set_defaults(handler=cmd_worker)

    p = sub.add_parser("jobs", help="background jobs: list, runs, run, retry, cancel")
    jsub = p.add_subparsers(dest="action", required=True, metavar="action")
    jsub.add_parser("list", help="registered jobs and schedules").set_defaults(handler=cmd_jobs)
    jp = jsub.add_parser("runs", help="recent runs")
    jp.add_argument("--job")
    jp.add_argument("--status")
    jp.add_argument("--limit", type=int, default=50)
    jp.set_defaults(handler=cmd_jobs)
    jp = jsub.add_parser("run", help="queue a run (or run it in this process with --inline)")
    jp.add_argument("job_id")
    jp.add_argument("--payload", help="JSON object")
    jp.add_argument("--inline", action="store_true", help="run now in this process and wait")
    jp.set_defaults(handler=cmd_jobs)
    for action in ("retry", "cancel"):
        jp = jsub.add_parser(action, help=f"{action} a run")
        jp.add_argument("run_id")
        jp.set_defaults(handler=cmd_jobs)

    p = sub.add_parser("events", help="durable event deliveries: deliveries, retry")
    esub = p.add_subparsers(dest="action", required=True, metavar="action")
    ep = esub.add_parser("deliveries", help="list deliveries")
    ep.add_argument("--status", help="pending, delivered or dead (comma separated)")
    ep.add_argument("--limit", type=int, default=50)
    ep.set_defaults(handler=cmd_events)
    ep = esub.add_parser("retry", help="retry a dead delivery")
    ep.add_argument("delivery_id", type=int)
    ep.set_defaults(handler=cmd_events)

    p = sub.add_parser("connectors", help="connector instances: list, run, test")
    csub = p.add_subparsers(dest="action", required=True, metavar="action")
    csub.add_parser("list", help="configured instances").set_defaults(handler=cmd_connectors)
    cp = csub.add_parser("run", help="start a run (or run it in this process with --inline)")
    cp.add_argument("instance_id")
    cp.add_argument("--dry-run", action="store_true")
    cp.add_argument("--inline", action="store_true", help="run now in this process and wait")
    cp.add_argument("--asset", action="append", help="partial run for this asset id (repeatable)")
    cp.set_defaults(handler=cmd_connectors)
    cp = csub.add_parser("test", help="test the connection of an instance")
    cp.add_argument("instance_id")
    cp.set_defaults(handler=cmd_connectors)
