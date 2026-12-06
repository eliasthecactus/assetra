"""Exceptions a job function or a durable event handler may raise."""

from __future__ import annotations


class JobError(Exception):
    """Expected job failure: ``retry=False`` ends the run at once, otherwise the retry rule applies."""

    def __init__(self, message: str, *, retry: bool = True) -> None:
        super().__init__(message)
        self.retry = retry


class RetryLater(Exception):
    """Raised by a durable handler: try the delivery again after ``seconds`` (counts as an attempt)."""

    def __init__(self, seconds: float = 60, message: str = "retry requested") -> None:
        super().__init__(message)
        self.seconds = max(1.0, float(seconds))
