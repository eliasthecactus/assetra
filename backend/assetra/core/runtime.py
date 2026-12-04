"""Process-wide runtime objects, set once by the app factory or the CLI.

Event handlers and jobs run outside a request and use these to open their own sessions.
Request code receives the same objects through ``request.app.state`` / API dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass

from assetra.config import Settings
from assetra.core.db import Database
from assetra.core.modules import ModuleManager


@dataclass
class Runtime:
    settings: Settings
    db: Database
    modules: ModuleManager


_runtime: Runtime | None = None


def set_runtime(rt: Runtime) -> None:
    global _runtime
    _runtime = rt


def get_runtime() -> Runtime:
    if _runtime is None:
        raise RuntimeError("Assetra runtime not initialised")
    return _runtime
