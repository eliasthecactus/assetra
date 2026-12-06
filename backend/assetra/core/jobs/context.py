"""What a job function receives."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.rbac import AuthContext

if TYPE_CHECKING:
    from assetra.core.runtime import Runtime

log = logging.getLogger("assetra.jobs")


class _RunAdapter(logging.LoggerAdapter[logging.Logger]):
    def process(self, msg: Any, kwargs: Any) -> tuple[Any, Any]:
        extra = dict(self.extra or {})
        kwargs.setdefault("extra", {}).update(extra)
        return f"[{extra.get('job_id')} {extra.get('run_id')}] {msg}", kwargs


@dataclass
class JobContext:
    run_id: str
    job_id: str
    attempt: int
    trigger: str
    payload: Mapping[str, Any]
    runtime: Runtime
    triggered_by: str | None = None
    _cancelled: Callable[[], bool] = field(default=lambda: False, repr=False)

    @property
    def log(self) -> logging.LoggerAdapter[logging.Logger]:
        return _RunAdapter(log, {"job_id": self.job_id, "run_id": self.run_id})

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        async with self.runtime.db.sessionmaker() as s:
            yield s

    @asynccontextmanager
    async def write_session(self) -> AsyncIterator[AsyncSession]:
        async with self.runtime.db.writing() as s:
            yield s

    def actor(self) -> AuthContext:
        return AuthContext.system(source="job", name=f"job {self.job_id}")

    def cancelled(self) -> bool:
        return self._cancelled()
