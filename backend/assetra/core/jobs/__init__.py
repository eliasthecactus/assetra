"""Database-backed job runner and durable event outbox (ADR 0007).

Public interface for modules: ``Registry.job()`` / ``Registry.subscribe(durable=True)`` to register,
``JobContext`` and ``JobError`` inside job functions, ``RetryLater`` inside durable handlers, and
``assetra.core.jobs.queue.enqueue`` to queue a run in the caller's transaction.
"""

from assetra.core.jobs.errors import JobError, RetryLater
from assetra.core.jobs.spec import Backoff, JobRunInfo, JobSpec, SubscriberSpec

__all__ = ["Backoff", "JobError", "JobRunInfo", "JobSpec", "RetryLater", "SubscriberSpec"]
