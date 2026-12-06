"""Enable and disable modules at runtime: dependency checks, migrations, type sync, history.

Shared by the admin API, the setup wizard and the CLI.
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history, migrate
from assetra.core.errors import Conflict, NotFound
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime
from assetra.core.types.service import sync_definitions


def module_infos(rt: Runtime, *, admin: bool = False) -> list[dict[str, Any]]:
    mm = rt.modules
    out = []
    for mid in mm.dependency_order():
        lm = mm.modules[mid]
        info = lm.info(mm.is_enabled(mid))
        info["ui"] = {"menu": info["ui"].get("menu", []), "asset_tabs": info["ui"].get("asset_tabs", [])}
        if admin:
            info["dependants"] = mm.dependants(mid, mm.enabled)
            info["missing"] = mm.missing_dependencies(mid, mm.enabled | {mid})
        out.append(info)
    return out


def check_module_change(rt: Runtime, module_id: str, enabled: bool) -> bool:
    """Validate enabling/disabling ``module_id`` against the current state. False when nothing changes."""
    mm = rt.modules
    if module_id not in mm.modules:
        raise NotFound(f"module {module_id!r} is not installed")
    if mm.is_enabled(module_id) == enabled:
        return False
    if enabled:
        missing = mm.missing_dependencies(module_id, mm.enabled | {module_id})
        if missing:
            raise Conflict(f"enable required modules first: {', '.join(missing)}", missing=missing)
    else:
        dependants = mm.dependants(module_id, mm.enabled)
        if dependants:
            raise Conflict(f"disable dependent modules first: {', '.join(dependants)}", dependants=dependants)
    return True


async def record_module_change(
    rt: Runtime, db: AsyncSession, ctx: AuthContext, module_id: str, enabled: bool
) -> bool:
    """Flag, type sync, history and staged event in the caller's transaction; no migrations, no commit.

    The module's migrations must have run before enabling it. ``rt.modules.enabled`` changes in memory at
    once; a caller that rolls back must restore it (and the type registry reloads by generation).
    """
    if not check_module_change(rt, module_id, enabled):
        return False
    await rt.modules.set_enabled(db, module_id, enabled)
    await sync_definitions(db, rt.modules)
    if not enabled:
        from assetra.core.jobs.queue import cancel_queued_of_module

        await cancel_queued_of_module(db, rt.modules, module_id)
    action = "enabled" if enabled else "disabled"
    await history.record(
        db,
        ctx,
        entity_type="module",
        entity_id=module_id,
        action=action,
        diff={"enabled": {"old": not enabled, "new": enabled}},
    )
    events.stage(
        db,
        events.DomainEvent(
            name=f"module.{action}",
            payload={"module_id": module_id},
            actor_id=ctx.principal_id,
            source=ctx.source,
        ),
    )
    return True


async def set_module_enabled(
    rt: Runtime, db: AsyncSession, ctx: AuthContext, module_id: str, enabled: bool
) -> bool:
    """Enable/disable ``module_id`` and commit. Returns False when nothing changed.

    Migrations run in a worker thread on their own connection before this session writes, so the
    SQLite writer never sees a stale snapshot.
    """
    mm = rt.modules
    if not check_module_change(rt, module_id, enabled):
        return False
    previous = set(mm.enabled)
    await db.rollback()  # end any read snapshot before the migration commits schema changes
    if enabled:
        await asyncio.to_thread(migrate.upgrade, rt.settings, [module_id], mm)
    try:
        await record_module_change(rt, db, ctx, module_id, enabled)
        await events.commit(db)
    except BaseException:
        mm.enabled = previous
        events.discard(db)
        await db.rollback()
        raise
    return True


async def apply_module_selection(rt: Runtime, db: AsyncSession, ctx: AuthContext, wanted: set[str]) -> None:
    """Make exactly ``wanted`` enabled: validate the whole set, then enable/disable in dependency order."""
    mm = rt.modules
    unknown = sorted(wanted - set(mm.modules))
    if unknown:
        raise NotFound(f"modules not installed: {', '.join(unknown)}")
    missing = sorted({m for mid in wanted for m in mm.missing_dependencies(mid, wanted)})
    if missing:
        raise Conflict(f"selection lacks required modules: {', '.join(missing)}", missing=missing)
    order = mm.dependency_order()
    for mid in reversed(order):
        if mid not in wanted and mm.is_enabled(mid):
            await set_module_enabled(rt, db, ctx, mid, False)
    for mid in order:
        if mid in wanted and not mm.is_enabled(mid):
            await set_module_enabled(rt, db, ctx, mid, True)
