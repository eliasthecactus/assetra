"""Helpers for connector tests (fixtures are in conftest.py)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from assetra.core import events
from assetra.core.connectors import instances, runs
from assetra.core.jobs.runner import execute_inline
from assetra.core.models import ConnectorRun, JobRun
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

ADMIN = AuthContext.system(source="api", name="test-admin")


async def make_instance(rt: Runtime, instance_id: str = "fake1", **data: Any) -> None:
    body = {"id": instance_id, "kind": "fake", "name": data.pop("name", instance_id.upper()), "config": {}}
    body.update(data)
    async with rt.db.writing() as s:
        await instances.create_instance(rt, s, ADMIN, body)
        await events.commit(s)


async def patch_instance(rt: Runtime, instance_id: str, **data: Any) -> None:
    async with rt.db.writing() as s:
        inst = await instances.get_instance(s, instance_id, for_update=True)
        await instances.patch_instance(rt, s, ADMIN, inst, None, data)
        await events.commit(s)


async def run_connector(
    rt: Runtime, instance_id: str = "fake1", *, dry_run: bool = False, scope: dict[str, Any] | None = None
) -> ConnectorRun:
    async with rt.db.writing() as s:
        inst = await instances.get_instance(s, instance_id, for_update=True)
        run = await runs.start_run(
            s, rt.modules, inst, ctx=ADMIN, trigger="manual", dry_run=dry_run, scope=scope
        )
        run_id, job_id = run.id, run.job_run_id
        await events.commit(s)
    async with rt.db.sessionmaker() as s:
        job = await s.get(JobRun, job_id)
    assert job is not None
    await execute_inline(rt, job)
    async with rt.db.sessionmaker() as s:
        final = await s.get(ConnectorRun, run_id)
        assert final is not None
        return final


async def count(rt: Runtime, model: Any) -> int:
    async with rt.db.sessionmaker() as s:
        return int(await s.scalar(select(func.count()).select_from(model)) or 0)
