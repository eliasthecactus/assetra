"""Jobs, schedules, runners and event deliveries (contract section "Jobs and events")."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from assetra.api.schemas.common import PrincipalRef, UtcDatetime

JobRunStatus = Literal["queued", "running", "succeeded", "failed", "retried", "cancelled"]
JobTrigger = Literal["schedule", "manual", "retry", "event", "cli", "system"]


class JobRunSummary(BaseModel):
    id: str
    status: JobRunStatus
    trigger: JobTrigger
    attempt: int
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    duration_ms: int | None
    error: str | None


class ScheduleOwner(BaseModel):
    kind: Literal["job", "connector"]
    id: str
    name: str


class JobSchedule(BaseModel):
    key: str
    job_id: str
    owner: ScheduleOwner
    cron: str
    default_cron: str | None
    timezone: str
    enabled: bool
    editable: bool
    next_run_at: UtcDatetime | None
    last_enqueued_at: UtcDatetime | None
    last_skipped_at: UtcDatetime | None
    last_run: JobRunSummary | None


class JobScheduleList(BaseModel):
    items: list[JobSchedule]


class JobSchedulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    cron: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)


class JobDefinition(BaseModel):
    id: str
    module: str
    description: str
    enabled: bool
    manual: bool
    payload_schema: dict[str, Any] | None
    timeout_seconds: int
    max_attempts: int
    default_cron: str | None
    schedule: JobSchedule | None
    last_run: JobRunSummary | None
    active_run: JobRunSummary | None


class JobDefinitionList(BaseModel):
    items: list[JobDefinition]


class JobRunLinks(BaseModel):
    model_config = ConfigDict(extra="allow")

    connector_run_id: str | None = None


class JobRun(BaseModel):
    id: str
    job_id: str
    schedule_key: str | None
    status: JobRunStatus
    trigger: JobTrigger
    triggered_by: PrincipalRef | None
    attempt: int
    max_attempts: int
    retry_of: str | None
    payload: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    run_after: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    duration_ms: int | None
    worker_id: str | None
    cancel_requested: bool
    created_at: UtcDatetime
    links: dict[str, str]


class JobTriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: dict[str, Any] | None = None


class RunnerWorker(BaseModel):
    id: str
    hostname: str
    pid: int
    version: str
    in_process: bool
    started_at: UtcDatetime
    last_seen_at: UtcDatetime
    concurrency: int
    running: int
    alive: bool


class RunnerQueue(BaseModel):
    queued: int
    due: int
    running: int
    failed_24h: int
    oldest_due_at: UtcDatetime | None


class RunnerOutbox(BaseModel):
    pending: int
    retrying: int
    dead: int
    oldest_pending_at: UtcDatetime | None


class RunnerStatus(BaseModel):
    in_process: bool
    workers: list[RunnerWorker]
    queue: RunnerQueue
    outbox: RunnerOutbox


class EventSubscriber(BaseModel):
    id: str
    module: str
    pattern: str
    enabled: bool


class EventSubscriberList(BaseModel):
    items: list[EventSubscriber]


class EventDelivery(BaseModel):
    id: int
    event_id: int
    event_name: str
    event_at: UtcDatetime
    payload: dict[str, Any]
    subscriber: str
    status: Literal["pending", "delivered", "dead"]
    attempts: int
    next_attempt_at: UtcDatetime | None
    last_error: str | None
    delivered_at: UtcDatetime | None


class CronPreview(BaseModel):
    valid: bool
    error: str | None
    next: list[UtcDatetime]
