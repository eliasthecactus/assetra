"""The application clock: the only time source of the job runner, the outbox and connector runs.

Tests replace it with ``set_clock()`` (a fixed or advancing fake clock) to drive schedules, leases, backoff
and expiry without sleeping. Request code keeps using ``assetra.core.db.utcnow`` for timestamps that tests do
not need to control.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

_clock: Callable[[], datetime] | None = None


def now() -> datetime:
    """Current time, timezone-aware UTC."""
    if _clock is not None:
        return _clock()
    return datetime.now(UTC)


def set_clock(fn: Callable[[], datetime] | None) -> None:
    """Install a clock function (``None`` restores the system clock)."""
    global _clock
    _clock = fn


class FakeClock:
    """Manually advanced test clock: ``clock = FakeClock(start); set_clock(clock); clock.advance(60)``."""

    def __init__(self, start: datetime | None = None) -> None:
        self.current = (start or datetime.now(UTC)).astimezone(UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> datetime:
        self.current += timedelta(seconds=seconds)
        return self.current

    def set(self, value: datetime) -> None:
        self.current = value.astimezone(UTC)
