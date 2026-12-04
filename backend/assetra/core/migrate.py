"""Schema migrations: Alembic with one version branch per module.

Branch ``core`` lives in ``assetra/core/migrations/versions``; a module registers its own directory with
``Registry.migrations("migrations")``. The base revision of a module branch sets
``branch_labels = ("<module id>",)`` and ``down_revision = None``, so every module is migrated (and can be
removed) independently. All installed modules' directories are always on the version path, so the
version table stays resolvable while a module is disabled.

The functions here are synchronous: the app calls them through ``asyncio.to_thread``; internally they
open their own async engine and run Alembic on a sync connection facade (``run_sync``).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from assetra.config import Settings
from assetra.core.modules import ModuleManager

log = logging.getLogger(__name__)

CORE_BRANCH = "core"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_PG_LOCK_ID = 0x41534D47  # "ASMG": serialises migrations of several replicas


def _branch_dirs(modules: ModuleManager) -> dict[str, Path]:
    dirs = {CORE_BRANCH: MIGRATIONS_DIR / "versions"}
    for mid, lm in modules.modules.items():
        d = lm.registry.migrations_dir
        if d is not None and d.is_dir():
            dirs[mid] = d
    return dirs


def make_config(modules: ModuleManager) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("path_separator", "os")
    cfg.set_main_option("version_locations", os.pathsep.join(str(p) for p in _branch_dirs(modules).values()))
    return cfg


def _run[T](factory: Callable[[], Coroutine[Any, Any, T]]) -> T:
    """Run a coroutine to completion from sync code, also when the caller's thread has a running loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(factory())
    result: list[T] = []
    error: list[BaseException] = []

    def target() -> None:
        try:
            result.append(asyncio.run(factory()))
        except BaseException as exc:
            error.append(exc)

    t = threading.Thread(target=target, name="assetra-migrate")
    t.start()
    t.join()
    if error:
        raise error[0]
    return result[0]


async def _with_connection[T](settings: Settings, fn: Callable[[Connection], T]) -> T:
    engine = create_async_engine(settings.effective_database_url())
    try:
        async with engine.connect() as conn:
            return await conn.run_sync(fn)
    finally:
        await engine.dispose()


def upgrade(settings: Settings, branches: list[str], modules: ModuleManager) -> None:
    """Upgrade each named branch (``core`` or a module id) to its head.

    Branches without migrations are skipped.

    Each branch commits on its own; a failing migration raises and leaves earlier branches applied and
    the failing branch at its previous revision (DDL is transactional on PostgreSQL and, through batch
    mode, effectively per-statement on SQLite).
    """
    dirs = _branch_dirs(modules)
    wanted = [b for b in branches if b in dirs]
    if not wanted:
        return
    cfg = make_config(modules)

    def run(conn: Connection) -> None:
        is_pg = conn.dialect.name == "postgresql"
        if is_pg:
            conn.execute(text("SELECT pg_advisory_lock(:id)"), {"id": _PG_LOCK_ID})
            conn.commit()
        try:
            cfg.attributes["connection"] = conn
            for branch in wanted:
                log.info("migrating branch %s", branch)
                command.upgrade(cfg, f"{branch}@head")
                conn.commit()
        finally:
            cfg.attributes.pop("connection", None)
            if is_pg:
                conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": _PG_LOCK_ID})
                conn.commit()

    _run(lambda: _with_connection(settings, run))


def pending(settings: Settings, modules: ModuleManager) -> list[str]:
    """Branches (core and enabled modules) whose head revision is not applied yet."""
    dirs = _branch_dirs(modules)
    branches = [CORE_BRANCH, *(lm.id for lm in modules.enabled_modules() if lm.id in dirs)]
    script = ScriptDirectory.from_config(make_config(modules))

    def check(conn: Connection) -> list[str]:
        current = MigrationContext.configure(conn).get_current_heads()
        applied: set[str] = set()
        for head in current:
            for rev in script.iterate_revisions(head, "base"):
                applied.add(rev.revision)
        out = []
        for branch in branches:
            rev = script.get_revision(f"{branch}@head")
            if rev is None or rev.revision not in applied:
                out.append(branch)
        return out

    return _run(lambda: _with_connection(settings, check))
