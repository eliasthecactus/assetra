"""Job and durable-subscriber specifications, as modules register them through ``Registry``.

Plain data without database or runtime imports, so ``assetra.core.modules`` can use it.
"""

from __future__ import annotations

import random
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel

if TYPE_CHECKING:
    from assetra.core.events import DomainEvent
    from assetra.core.jobs.context import JobContext

JOB_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")

JobFn = Callable[["JobContext"], Awaitable[Mapping[str, Any] | None]]
DurableHandler = Callable[["DomainEvent"], Awaitable[None]]
Dedupe = Literal["job", "none"] | Callable[[Mapping[str, Any]], str | None]


@dataclass(frozen=True)
class Backoff:
    """Delay after failed attempt ``n``: ``min(max, base * factor ** (n - 1))`` with ± jitter."""

    base_seconds: float = 30
    factor: float = 4
    max_seconds: float = 3600
    jitter: float = 0.2

    def delay(self, attempt: int) -> float:
        raw = min(self.max_seconds, self.base_seconds * self.factor ** max(0, attempt - 1))
        if self.jitter <= 0:
            return raw
        # Jitter spreads retries; it is not security relevant.
        return raw * random.uniform(1 - self.jitter, 1 + self.jitter)  # noqa: S311  # nosec B311


@dataclass(frozen=True)
class JobRunInfo:
    """Passed to ``on_abandon``: a run that ended without its function finishing successfully."""

    run_id: str
    job_id: str
    payload: Mapping[str, Any]
    error: str
    cancelled: bool = False


@dataclass(frozen=True)
class JobSpec:
    id: str  # "<module id>.<name>"
    module_id: str
    fn: JobFn
    cron: str | None = None
    timezone: str | None = None
    description: str = ""
    timeout: float = 300
    max_attempts: int = 3
    backoff: Backoff = field(default_factory=Backoff)
    payload: type[BaseModel] | None = None
    manual: bool = True
    dedupe: Dedupe = "job"
    on_abandon: Callable[[JobRunInfo], Awaitable[None]] | None = None

    def dedupe_key(self, payload: Mapping[str, Any]) -> str | None:
        if self.dedupe == "job":
            return f"job:{self.id}"
        if self.dedupe == "none":
            return None
        return self.dedupe(payload)


@dataclass(frozen=True)
class SubscriberSpec:
    id: str  # "<module id>.<name>"
    module_id: str
    pattern: str
    handler: DurableHandler
    max_attempts: int = 10
    timeout: float = 60


def full_id(module_id: str, name: str, what: str) -> str:
    if not JOB_NAME.match(name):
        raise ValueError(f"invalid {what} id {name!r} in module {module_id} (^[a-z][a-z0-9_-]{{0,62}}$)")
    return f"{module_id}.{name}"
