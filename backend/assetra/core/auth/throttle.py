"""In-memory failure tracking with exponential backoff (login per IP and per username, setup token).

Persistent per-account lockout lives on ``principal.failed_logins/locked_until``; this tracker also
covers unknown usernames, so lockout behaviour does not reveal which accounts exist.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from threading import Lock


@dataclass
class _Entry:
    failures: int = 0
    locked_until: float = 0.0
    last_failure: float = 0.0


@dataclass(frozen=True)
class BackoffPolicy:
    free_attempts: int  # failures allowed before the first lock
    base_seconds: float  # first lock duration, doubled per further failure
    max_seconds: float
    reset_after: float  # forget failures after this long without a new one

    def lock_seconds(self, failures: int) -> float:
        if failures < self.free_attempts:
            return 0.0
        return min(self.base_seconds * 2 ** (failures - self.free_attempts), self.max_seconds)


USER_POLICY = BackoffPolicy(free_attempts=5, base_seconds=30, max_seconds=3600, reset_after=3600)
IP_POLICY = BackoffPolicy(free_attempts=20, base_seconds=60, max_seconds=3600, reset_after=3600)


class FailureTracker:
    def __init__(self, policy: BackoffPolicy, max_entries: int = 100_000) -> None:
        self.policy = policy
        self._entries: dict[str, _Entry] = {}
        self._lock = Lock()
        self._max = max_entries

    def retry_after(self, key: str) -> int:
        """Seconds until ``key`` may try again (0 = allowed)."""
        now = time.monotonic()
        with self._lock:
            e = self._entries.get(key)
            if e is None:
                return 0
            if now - e.last_failure > self.policy.reset_after and now >= e.locked_until:
                del self._entries[key]
                return 0
            return max(0, math.ceil(e.locked_until - now))

    def fail(self, key: str) -> int:
        """Record a failure; returns the resulting lock duration in seconds."""
        now = time.monotonic()
        with self._lock:
            if len(self._entries) >= self._max:
                self._evict(now)
            e = self._entries.setdefault(key, _Entry())
            if now - e.last_failure > self.policy.reset_after:
                e.failures = 0
            e.failures += 1
            e.last_failure = now
            seconds = self.policy.lock_seconds(e.failures)
            e.locked_until = now + seconds
            return math.ceil(seconds)

    def reset(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def _evict(self, now: float) -> None:
        stale = [k for k, e in self._entries.items() if now >= e.locked_until]
        for k in stale[: max(1, len(stale) // 2)] or list(self._entries)[:1]:
            del self._entries[k]


login_users = FailureTracker(USER_POLICY)
login_ips = FailureTracker(IP_POLICY)
setup_ips = FailureTracker(
    BackoffPolicy(free_attempts=10, base_seconds=60, max_seconds=3600, reset_after=3600)
)


def reset_all() -> None:
    for t in (login_users, login_ips, setup_ips):
        t.clear()
