"""Jobs of the core itself, registered under module id ``core`` like module jobs."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from assetra.core.jobs.spec import JobRunInfo

if TYPE_CHECKING:
    from assetra.core.jobs.context import JobContext
    from assetra.core.modules import Registry

CONNECTOR_RUN_JOB = "core.connector-run"
RETENTION_JOB = "core.retention"


async def _retention(ctx: JobContext) -> Mapping[str, Any]:
    from assetra.core.jobs.retention import run_retention

    return await run_retention(ctx.runtime)


async def _connector_run(ctx: JobContext) -> Mapping[str, Any] | None:
    from assetra.core.connectors.engine.run import run_job

    return await run_job(ctx)


async def _connector_abandon(info: JobRunInfo) -> None:
    from assetra.core.connectors.engine.run import abandon_run

    await abandon_run(info)


def register_core_jobs(reg: Registry) -> None:
    reg.job(
        "retention",
        fn=_retention,
        cron="17 3 * * *",
        description="Deletes finished job runs, delivered events and old connector runs (retention settings)",
        timeout=1800,
    )
    reg.job(
        "connector-run",
        fn=_connector_run,
        description="Runs a connector instance (queued by schedules, the connector API, events and the CLI)",
        # The instance's own timeout (at most 24 h) is enforced by the engine; this is a safety net.
        timeout=86400 + 600,
        max_attempts=1,
        manual=False,
        dedupe="none",  # the caller passes "connector:<instance id>"
        on_abandon=_connector_abandon,
    )
