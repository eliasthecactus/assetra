"""Module system: manifests discovered through the ``assetra.modules`` entry point group.

The core never imports a module. Modules contribute through ``Registry``; the app mounts every
installed module's routers at start and gates them on the enabled state (disabled → 404).
"""

from __future__ import annotations

import importlib.metadata
import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

from fastapi import APIRouter
from packaging.version import InvalidVersion, Version
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra import __version__ as core_version
from assetra.core.events import Handler
from assetra.core.models import ModuleState

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "assetra.modules"

# Validator: (session, asset, type_lineage) -> list of {"field": str|None, "message": str}
Validator = Callable[[AsyncSession, Any, list[str]], Awaitable[list[dict[str, Any]]]]


@dataclass
class Registry:
    module_id: str
    base_path: Path
    asset_type_files: list[Path] = field(default_factory=list)
    relation_type_files: list[Path] = field(default_factory=list)
    permissions: dict[str, str] = field(default_factory=dict)
    routers: list[tuple[APIRouter, str]] = field(default_factory=list)
    migrations_dir: Path | None = None
    subscriptions: list[tuple[str, Handler]] = field(default_factory=list)
    validators: list[tuple[str, Validator]] = field(default_factory=list)  # (type key or "*", fn)
    ui_manifest: dict[str, Any] = field(default_factory=dict)

    def asset_types(self, pattern: str) -> None:
        self.asset_type_files.extend(sorted(self.base_path.glob(pattern)))

    def relation_types(self, pattern: str) -> None:
        self.relation_type_files.extend(sorted(self.base_path.glob(pattern)))

    def add_permissions(self, perms: dict[str, str]) -> None:
        self.permissions.update(perms)

    def router(self, router: APIRouter, prefix: str) -> None:
        self.routers.append((router, prefix))

    def migrations(self, rel_dir: str) -> None:
        self.migrations_dir = self.base_path / rel_dir

    def subscribe(self, pattern: str, handler: Handler) -> None:
        self.subscriptions.append((pattern, handler))

    def validator(self, type_key: str, fn: Validator) -> None:
        self.validators.append((type_key, fn))

    def ui(self, manifest: dict[str, Any]) -> None:
        self.ui_manifest = manifest


class AssetraModule:
    id: ClassVar[str]
    version: ClassVar[str]
    name: ClassVar[str]
    description: ClassVar[str] = ""
    depends_on: ClassVar[list[str]] = []  # "core>=1.0", "assets_it>=1.0"
    default_enabled: ClassVar[bool] = False

    def register(self, r: Registry) -> None:
        raise NotImplementedError


@dataclass
class LoadedModule:
    module: AssetraModule
    registry: Registry

    @property
    def id(self) -> str:
        return self.module.id

    def dependencies(self) -> list[tuple[str, str | None]]:
        """[(module_id, min_version)] excluding core."""
        out: list[tuple[str, str | None]] = []
        for spec in self.module.depends_on:
            name, _, minimum = spec.partition(">=")
            if name.strip() != "core":
                out.append((name.strip(), minimum.strip() or None))
        return out

    def info(self, enabled: bool) -> dict[str, Any]:
        return {
            "id": self.module.id,
            "name": self.module.name,
            "version": self.module.version,
            "description": self.module.description,
            "depends_on": list(self.module.depends_on),
            "default_enabled": self.module.default_enabled,
            "enabled": enabled,
            "ui": self.registry.ui_manifest,
        }


def _version_ok(have: str, minimum: str | None) -> bool:
    if minimum is None:
        return True
    try:
        return Version(have) >= Version(minimum)
    except InvalidVersion:
        return False


class ModuleManager:
    """Installed modules and their enabled state (cached in memory, persisted in ``module_state``)."""

    def __init__(self, modules: Iterable[AssetraModule]) -> None:
        self.modules: dict[str, LoadedModule] = {}
        for mod in modules:
            pkg_path = Path(_module_file(mod)).parent
            reg = Registry(module_id=mod.id, base_path=pkg_path)
            mod.register(reg)
            self.modules[mod.id] = LoadedModule(mod, reg)
        self.enabled: set[str] = set()
        self._check_core_requirements()

    @classmethod
    def discover(cls) -> ModuleManager:
        mods: list[AssetraModule] = []
        for ep in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
            try:
                mods.append(ep.load()())
            except Exception:
                log.exception("failed to load module entry point %s", ep.name)
        return cls(mods)

    def _check_core_requirements(self) -> None:
        for lm in self.modules.values():
            for spec in lm.module.depends_on:
                name, _, minimum = spec.partition(">=")
                if name.strip() == "core" and not _version_ok(core_version, minimum.strip() or None):
                    raise RuntimeError(f"module {lm.id} requires {spec}, running core {core_version}")

    def is_enabled(self, module_id: str) -> bool:
        return module_id in self.enabled

    def enabled_modules(self) -> list[LoadedModule]:
        return [self.modules[m] for m in self.dependency_order() if m in self.enabled]

    def dependency_order(self) -> list[str]:
        order: list[str] = []
        seen: set[str] = set()

        def visit(mid: str, stack: tuple[str, ...]) -> None:
            if mid in seen:
                return
            if mid in stack:
                raise RuntimeError(f"module dependency cycle: {' -> '.join((*stack, mid))}")
            for dep, _ in self.modules[mid].dependencies():
                if dep in self.modules:
                    visit(dep, (*stack, mid))
            seen.add(mid)
            order.append(mid)

        for mid in sorted(self.modules):
            visit(mid, ())
        return order

    def missing_dependencies(self, module_id: str, enabled: set[str]) -> list[str]:
        out = []
        for dep, minimum in self.modules[module_id].dependencies():
            lm = self.modules.get(dep)
            if lm is None or dep not in enabled or not _version_ok(lm.module.version, minimum):
                out.append(f"{dep}>={minimum}" if minimum else dep)
        return out

    def dependants(self, module_id: str, enabled: set[str]) -> list[str]:
        return sorted(
            mid
            for mid in enabled
            if mid != module_id and any(dep == module_id for dep, _ in self.modules[mid].dependencies())
        )

    def all_permissions(self, core: dict[str, str]) -> dict[str, str]:
        perms = dict(core)
        for lm in self.enabled_modules():
            perms.update(lm.registry.permissions)
        return perms

    async def load_state(self, session: AsyncSession) -> None:
        """Read enabled flags; first start seeds rows from ``default_enabled``."""
        rows = {r.id: r for r in (await session.scalars(select(ModuleState))).all()}
        for mid, lm in self.modules.items():
            if mid not in rows:
                row = ModuleState(id=mid, enabled=lm.module.default_enabled, version=lm.module.version)
                session.add(row)
                rows[mid] = row
        enabled = {mid for mid, r in rows.items() if r.enabled and mid in self.modules}
        # Drop modules whose dependencies are missing (e.g. a dependency was uninstalled).
        changed = True
        while changed:
            changed = False
            for mid in sorted(enabled):
                if self.missing_dependencies(mid, enabled):
                    log.error("module %s disabled: missing %s", mid, self.missing_dependencies(mid, enabled))
                    enabled.discard(mid)
                    rows[mid].enabled = False
                    changed = True
        self.enabled = enabled
        await session.flush()

    async def set_enabled(self, session: AsyncSession, module_id: str, enabled: bool) -> None:
        """Persist the flag after dependency checks. Caller runs migrations/type sync and commits."""
        from assetra.core.errors import Conflict, NotFound

        if module_id not in self.modules:
            raise NotFound(f"module {module_id!r} is not installed")
        target = set(self.enabled)
        if enabled:
            target.add(module_id)
            missing = self.missing_dependencies(module_id, target)
            if missing:
                raise Conflict(f"enable required modules first: {', '.join(missing)}", missing=missing)
        else:
            dependants = self.dependants(module_id, self.enabled)
            if dependants:
                raise Conflict(
                    f"disable dependent modules first: {', '.join(dependants)}", dependants=dependants
                )
            target.discard(module_id)
        row = await session.get(ModuleState, module_id)
        if row is None:
            row = ModuleState(id=module_id)
            session.add(row)
        row.enabled = enabled
        row.version = self.modules[module_id].module.version
        self.enabled = target


def _module_file(mod: AssetraModule) -> str:
    import sys

    module = sys.modules[type(mod).__module__]
    file = getattr(module, "__file__", None)
    if file is None:
        raise RuntimeError(f"cannot locate package of module {mod.id}")
    return file
