"""Durable delivery of outbox events to durable subscribers (a duty of the runner loop, not a job).

1. Fan-out: undispatched ``event_outbox`` rows get one ``event_delivery`` row per matching durable subscriber
   of an enabled module, then ``dispatched_at`` is set.
2. Delivery: due deliveries are claimed with a short lease and handed to the handler outside the claim
   transaction; success marks them ``delivered``, failures retry with backoff (10 s x 2^n, at most 1 h;
   ``RetryLater`` sets its own delay) and end ``dead`` after ``max_attempts``.

Delivery is at least once and unordered; handlers deduplicate on ``DomainEvent.id``.
"""

from __future__ import annotations

import asyncio
import fnmatch
import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select, update
from sqlalchemy.dialects import postgresql, sqlite

from assetra.core import clock
from assetra.core.events import DomainEvent
from assetra.core.jobs.errors import RetryLater
from assetra.core.jobs.spec import SubscriberSpec
from assetra.core.models import EventDelivery, EventOutbox

if TYPE_CHECKING:
    from assetra.core.runtime import Runtime

log = logging.getLogger("assetra.outbox")

FANOUT_BATCH = 500
PARALLEL = 4
LEASE_SECONDS = 120
ERROR_MAX = 4000


def retry_delay(attempts: int) -> float:
    """Delay after ``attempts`` failed attempts: 10 s, 20 s, 40 s, ... at most one hour."""
    return float(min(3600, 10 * 2 ** max(0, attempts - 1)))


class Outbox:
    def __init__(self, rt: Runtime, worker_id: str, *, parallel: int = PARALLEL) -> None:
        self.rt = rt
        self.worker_id = worker_id
        self.parallel = parallel
        self.tasks: set[asyncio.Task[None]] = set()

    def _subscribers(self) -> list[SubscriberSpec]:
        mm = self.rt.modules
        return [s for s in mm.subscribers.values() if mm.owner_enabled(s.module_id)]

    async def fan_out(self) -> int:
        """Create deliveries for undispatched events; returns the number of events processed."""
        db = self.rt.db
        async with db.sessionmaker() as s:
            pending = await s.scalar(
                select(EventOutbox.id).where(EventOutbox.dispatched_at.is_(None)).limit(1)
            )
        if pending is None:
            return 0
        subs = self._subscribers()
        async with db.writing() as s:
            rows = (
                await s.execute(
                    select(EventOutbox.id, EventOutbox.name)
                    .where(EventOutbox.dispatched_at.is_(None))
                    .order_by(EventOutbox.id)
                    .limit(FANOUT_BATCH)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            if not rows:
                return 0
            now = clock.now()
            values = [
                {
                    "event_id": event_id,
                    "subscriber_id": sub.id,
                    "status": "pending",
                    "attempts": 0,
                    "next_attempt_at": now,
                    "created_at": now,
                }
                for event_id, name in rows
                for sub in subs
                if fnmatch.fnmatchcase(name, sub.pattern)
            ]
            if values:
                insert = postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert
                await s.execute(
                    insert(EventDelivery)
                    .values(values)
                    .on_conflict_do_nothing(index_elements=["event_id", "subscriber_id"])
                )
            await s.execute(
                update(EventOutbox)
                .where(EventOutbox.id.in_([r[0] for r in rows]))
                .values(dispatched_at=now)
                .execution_options(synchronize_session=False)
            )
            await s.commit()
        return len(rows)

    async def deliver_due(self) -> int:
        """Claim due deliveries (up to the free parallel slots) and start them; returns how many."""
        free = self.parallel - len(self.tasks)
        subs = {s.id: s for s in self._subscribers()}
        if free <= 0 or not subs:
            return 0
        db = self.rt.db
        now = clock.now()
        due = (
            EventDelivery.status == "pending",
            EventDelivery.next_attempt_at <= now,
            or_(EventDelivery.lease_expires_at.is_(None), EventDelivery.lease_expires_at < now),
            EventDelivery.subscriber_id.in_(list(subs)),
        )
        async with db.sessionmaker() as s:
            if await s.scalar(select(EventDelivery.id).where(*due).limit(1)) is None:
                return 0
        async with db.writing() as s:
            ids = (
                select(EventDelivery.id)
                .where(*due)
                .order_by(EventDelivery.next_attempt_at, EventDelivery.id)
                .limit(free)
                .with_for_update(skip_locked=True)
            )
            claimed = list(
                (
                    await s.scalars(
                        update(EventDelivery)
                        .where(EventDelivery.id.in_(ids))
                        .values(
                            lease_owner=self.worker_id,
                            lease_expires_at=now + timedelta(seconds=LEASE_SECONDS),
                        )
                        .returning(EventDelivery)
                        .execution_options(synchronize_session=False)
                    )
                ).all()
            )
            await s.commit()
        for d in claimed:
            task = asyncio.create_task(self._deliver(d, subs[d.subscriber_id]))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
        return len(claimed)

    async def _deliver(self, d: EventDelivery, sub: SubscriberSpec) -> None:
        db = self.rt.db
        async with db.sessionmaker() as s:
            row = await s.get(EventOutbox, d.event_id)
        if row is None:  # removed by retention meanwhile
            return
        event = DomainEvent(
            name=row.name,
            payload=dict(row.payload or {}),
            actor_id=row.actor_id,
            source=row.source,
            at=row.occurred_at,
            id=row.id,
        )
        values: dict[str, Any]
        try:
            async with asyncio.timeout(sub.timeout):
                await sub.handler(event)
        except asyncio.CancelledError:
            await self._release(d)
            raise
        except RetryLater as exc:
            values = self._failure(d, sub, f"retry later: {exc}", exc.seconds)
        except TimeoutError:
            values = self._failure(d, sub, f"timed out after {sub.timeout:g}s", None)
        except Exception as exc:
            log.exception("durable subscriber %s failed for event %s (%s)", sub.id, row.id, row.name)
            values = self._failure(d, sub, f"{type(exc).__name__}: {exc}", None)
        else:
            values = {"status": "delivered", "delivered_at": clock.now(), "attempts": d.attempts + 1}
        values.update(lease_owner=None, lease_expires_at=None)
        async with db.writing() as s:
            await s.execute(
                update(EventDelivery)
                .where(EventDelivery.id == d.id, EventDelivery.lease_owner == self.worker_id)
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            await s.commit()

    def _failure(
        self, d: EventDelivery, sub: SubscriberSpec, error: str, delay: float | None
    ) -> dict[str, Any]:
        attempts = d.attempts + 1
        if attempts >= sub.max_attempts:
            log.warning(
                "delivery %s to %s is dead after %d attempts: %s", d.id, sub.id, attempts, error[:200]
            )
            return {
                "status": "dead",
                "attempts": attempts,
                "last_error": error[:ERROR_MAX],
                "next_attempt_at": None,
            }
        wait = delay if delay is not None else retry_delay(attempts)
        return {
            "attempts": attempts,
            "last_error": error[:ERROR_MAX],
            "next_attempt_at": clock.now() + timedelta(seconds=wait),
        }

    async def _release(self, d: EventDelivery) -> None:
        try:
            async with self.rt.db.writing() as s:
                await s.execute(
                    update(EventDelivery)
                    .where(EventDelivery.id == d.id, EventDelivery.lease_owner == self.worker_id)
                    .values(lease_owner=None, lease_expires_at=None)
                    .execution_options(synchronize_session=False)
                )
                await s.commit()
        except Exception:  # shutting down; the lease expires on its own
            log.debug("could not release delivery %s", d.id, exc_info=True)

    async def wait_idle(self) -> None:
        while self.tasks:
            await asyncio.gather(*list(self.tasks), return_exceptions=True)

    async def stop(self) -> None:
        for t in list(self.tasks):
            t.cancel()
        await asyncio.gather(*list(self.tasks), return_exceptions=True)
