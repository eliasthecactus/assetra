"""In-process publish/subscribe for domain events.

Services stage events on the session with ``stage()``; ``commit()`` publishes them only after the
transaction committed, so subscribers never see changes that were rolled back.
"""

from __future__ import annotations

import fnmatch
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.db import utcnow

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DomainEvent:
    name: str  # "asset.created", "relation.removed", ...
    payload: dict[str, Any]
    actor_id: str | None = None
    source: str = "system"
    at: datetime = field(default_factory=utcnow)


Handler = Callable[[DomainEvent], Awaitable[None]]


class EventBus:
    def __init__(self) -> None:
        self._subs: list[tuple[str, Handler]] = []

    def subscribe(self, pattern: str, handler: Handler) -> None:
        """``pattern`` is an event name or glob (``asset.*``, ``*``)."""
        self._subs.append((pattern, handler))

    def unsubscribe(self, handler: Handler) -> None:
        self._subs = [(p, h) for p, h in self._subs if h is not handler]

    def clear(self) -> None:
        self._subs.clear()

    async def publish(self, event: DomainEvent) -> None:
        for pattern, handler in list(self._subs):
            if fnmatch.fnmatchcase(event.name, pattern):
                try:
                    await handler(event)
                except Exception:
                    log.exception("event handler %r failed for %s", handler, event.name)


bus = EventBus()

_PENDING = "assetra_pending_events"


def stage(session: AsyncSession, event: DomainEvent) -> None:
    session.info.setdefault(_PENDING, []).append(event)


async def commit(session: AsyncSession) -> None:
    """Commit the session, then publish staged events."""
    await session.commit()
    events: list[DomainEvent] = session.info.pop(_PENDING, [])
    for event in events:
        await bus.publish(event)


def discard(session: AsyncSession) -> None:
    session.info.pop(_PENDING, None)
