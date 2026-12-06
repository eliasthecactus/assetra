"""Connector framework: kinds from modules, instances, runs, the reconciliation engine and the review queue.

See ADR 0008 and docs/development/phase-2-design.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from assetra.core.connectors import kinds

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from assetra.core.models import JobSchedule
    from assetra.core.modules import ModuleManager
    from assetra.core.runtime import Runtime


async def _start_scheduled(session: AsyncSession, sch: JobSchedule) -> str | None:
    from assetra.core.connectors import runs

    return await runs.start_scheduled(session, sch)


async def _schedule_available(rt: Runtime, sch: JobSchedule) -> bool:
    from assetra.core.models import ConnectorInstance

    async with rt.db.sessionmaker() as s:
        inst = await s.get(ConnectorInstance, sch.owner_id)
        return inst is not None and inst.enabled and kinds.available(rt.modules, inst.kind)


def install(modules: ModuleManager) -> None:
    """Check the kinds' schemas (a module error stops the start) and register the schedule owner."""
    from assetra.core.jobs.runner import register_schedule_owner

    kinds.check_kinds(modules)
    register_schedule_owner("connector", _start_scheduled, _schedule_available)
