"""Domain events: durable outbox plus in-process publish/subscribe.

Services stage events on the session with ``stage()``. Since 1.2 every staged event is also written to
``event_outbox`` in the same transaction, so durable subscribers (``Registry.subscribe(durable=True)``) get
it at least once, delivered by the job runner (``assetra.core.jobs.outbox``). ``commit()`` publishes to the
in-process subscribers only after the transaction committed, so they never see rolled-back changes.
"""

from __future__ import annotations

import fnmatch
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.db import utcnow

log = logging.getLogger(__name__)


@dataclass
class DomainEvent:
    name: str  # "asset.created", "relation.removed", ...
    payload: dict[str, Any]
    actor_id: str | None = None
    source: str = "system"
    at: datetime = field(default_factory=utcnow)
    id: int | None = None  # outbox id, set at commit; durable handlers deduplicate on it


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
_ROWS = "assetra_outbox_rows"


def stage(session: AsyncSession, event: DomainEvent) -> None:
    """Queue ``event`` for publication after the commit and write it to the outbox in this transaction."""
    from assetra.core.models import EventOutbox

    session.info.setdefault(_PENDING, []).append(event)
    row = EventOutbox(
        name=event.name,
        payload=json.loads(json.dumps(event.payload, default=str)),
        actor_id=event.actor_id,
        source=event.source,
        occurred_at=event.at,
        created_at=event.at,
    )
    session.add(row)
    session.info.setdefault(_ROWS, []).append((event, row))


async def commit(session: AsyncSession) -> None:
    """Commit the session, then publish staged events."""
    await session.commit()
    events: list[DomainEvent] = session.info.pop(_PENDING, [])
    for event, row in session.info.pop(_ROWS, []):
        event.id = row.id
    if events:
        from assetra.core.jobs.queue import wake

        wake()  # the outbox has new rows for durable subscribers
    for event in events:
        await bus.publish(event)


def discard(session: AsyncSession) -> None:
    session.info.pop(_PENDING, None)
    session.info.pop(_ROWS, None)


@asynccontextmanager
async def savepoint(session: AsyncSession) -> AsyncIterator[None]:
    """``begin_nested()`` that also rolls back what services stored on the session: the cached history chain
    head and the events and outbox rows staged inside the savepoint."""
    from assetra.core.history import _HEAD

    head = session.info.get(_HEAD)
    pending = len(session.info.get(_PENDING, []))
    rows = len(session.info.get(_ROWS, []))
    try:
        async with session.begin_nested():
            yield
    except BaseException:
        if head is None:
            session.info.pop(_HEAD, None)
        else:
            session.info[_HEAD] = head
        if _PENDING in session.info:
            del session.info[_PENDING][pending:]
        if _ROWS in session.info:
            del session.info[_ROWS][rows:]
        raise
