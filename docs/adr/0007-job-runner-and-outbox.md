# ADR 0007: Database-backed job runner and durable event outbox

Status: accepted (2026-12-05)

## Context
Phase 2 needs background work: connector synchronisations on a schedule and on demand, retention clean-up, and
later expiry checks, owner reviews, notifications and AI batch tasks (spec sections 3, 14 and 16). The principles
forbid a broker or Redis ("simple to run"). Two topologies must work: standalone (one process, SQLite) and default
(PostgreSQL, possibly several replicas or Uvicorn workers).

The spec's tech table names APScheduler with a SQLAlchemy job store, and section 3 plans "one job leader via Postgres
advisory lock". The event bus of 1.0/1.1 (`assetra/core/events.py`) publishes staged events in memory after the
commit: a crash between commit and publish loses them, and other processes never see them. No first-party module
subscribes to events yet (ISMS computes inherited protection on read), so changing the delivery model now has no
existing consumer to break.

## Decision
**Job runner** (`assetra.core.jobs`), owned by the core:
- Three core tables: `job_schedule` (cron schedules), `job_run` (the queue and the run history in one table, one
  row per attempt) and `job_worker` (heartbeats of running runners). Migration `core_0003`.
- Jobs are registered by modules through `Registry.job(id, fn=..., cron=..., ...)`; their id is
  `<module id>.<id>`. Core jobs use the prefix `core.` (`core.connector-run`, `core.retention`).
- Claiming: on PostgreSQL one statement selects due `queued` rows `FOR UPDATE SKIP LOCKED` in a CTE and updates them
  to `running` with a lease (`RETURNING`). On SQLite the same `UPDATE ... RETURNING` runs as one atomic statement
  inside the process write lock (`Database.write_session`); SQLite serialises writers, so a second process (CLI)
  cannot claim the same row either.
- Leases: 60 s, extended by a heartbeat every 20 s. A reaper in every runner turns `running` rows with an expired
  lease into failed attempts (retried per policy). Finishing a run is conditional on `lease_owner` and
  `status = 'running'`, so a runner that lost its lease cannot overwrite the result. Delivery is at least once:
  jobs must be idempotent.
- No leader. Any runner ticks due schedules; the schedule row is locked (`SKIP LOCKED` on PostgreSQL, compare and
  set on `next_run_at` on both) and a partial unique index on `job_run.dedupe_key` for `status IN ('queued',
  'running')` guarantees at most one queued or running run per job (or per connector instance). A tick that finds
  the previous run still active is skipped and recorded (`last_skipped_at`). Missed ticks after downtime run once,
  never as a catch-up storm.
- Retries: a failed attempt is kept (`status = 'retried'`) and a new row is queued with `attempt + 1` and
  exponential backoff with jitter (default 3 attempts, 30 s base, factor 4, cap 1 h). `JobError(retry=False)` fails
  permanently. Timeouts with `asyncio.timeout` (default 300 s). Queued runs can be cancelled; running runs get a
  `cancel_requested` flag that the heartbeat picks up.
- Placement: by default the runner is a lifespan task of every app process (`ASSETRA_JOBS_ENABLED=true`). API-only
  replicas set it to `false` and a dedicated `assetra worker` process runs jobs (PostgreSQL only). On SQLite the
  server process is the only runner.
- Cron expressions: parsed by [cronsim](https://github.com/cuu508/cronsim) (BSD-3-Clause, no dependencies, the
  scheduler of Healthchecks.io, release 2.9 in November 2026). Standard five fields plus the macros `@hourly`,
  `@daily`, `@weekly`, `@monthly`, `@yearly` (expanded by Assetra), evaluated in the schedule's IANA time zone
  (`zoneinfo`; the `tzdata` package is added so slim images always have the database).
- Retention: `core.retention` (daily) deletes finished job runs after `ASSETRA_JOBS_RETENTION_DAYS` (30), delivered
  outbox rows after `ASSETRA_EVENTS_RETENTION_DAYS` (7) and connector runs after
  `ASSETRA_CONNECTOR_RUN_RETENTION_DAYS` (90).

**Durable outbox**:
- `events.stage()` keeps its signature and additionally adds an `event_outbox` row to the session, so the event is
  committed or rolled back together with the change. `events.commit()` still publishes to in-process subscribers
  after the commit: `Registry.subscribe(pattern, handler)` keeps exactly its 1.1 behaviour (best effort, same
  process).
- Durable subscribers register with `Registry.subscribe(pattern, handler, durable=True, id=...)`. The runner
  fans out undispatched outbox rows (claimed with `SKIP LOCKED`) into `event_delivery` rows, one per matching
  durable subscriber of an enabled module, and delivers them with retries (10 attempts, backoff from 10 s to 1 h),
  then marks them `dead`. Dead deliveries are listed and can be retried from the Jobs admin page and the CLI.
- Outbox dispatch is a duty of the runner loop (every poll, default 5 s, and immediately after a local commit), not a
  scheduled job, so it does not flood the run history.
- Guarantees: at least once, no global ordering. Handlers must be idempotent and re-read current state by id. Event
  payloads carry ids and changed field names, never field values or secrets (true for all events since 1.0), which
  keeps the outbox safe to store and to forward to webhooks later.
- First durable subscriber in 1.2: `conn_dns.new-domain` (a new domain asset triggers a partial DNS run). The
  phase 3 `notify` module will subscribe durably to `*` and keep its own message outbox per channel.

## Alternatives
- **APScheduler** (spec): 3.x has a synchronous SQLAlchemy job store and no safe coordination of several schedulers
  on one store; 4.x has been a pre-release for years. Either way the queue, run history and retries would still be
  ours to build.
- **Celery, RQ, arq, Dramatiq**: need Redis or RabbitMQ, which the principles exclude.
- **procrastinate and similar PostgreSQL queues**: no SQLite support.
- **Advisory-lock leader** (spec section 3): one process schedules everything. Session-level advisory locks pin a
  pooled connection, break behind transaction-mode poolers and need failover handling; row locking with `SKIP
  LOCKED` gives the same exclusivity per schedule without a leader.
- **LISTEN/NOTIFY** for instant pickup: PostgreSQL only; polling every 5 s plus an in-process wake-up after local
  commits is enough for inventory work. Can be added later as an optimisation.
- **Outbox with a per-subscriber cursor** (last processed id): sequence values are not committed in order on
  PostgreSQL, so a cursor can skip an event whose transaction commits late.
- **Writing delivery rows in the request transaction**: multiplies writes in every request by the number of
  subscribers; the fan-out step moves that work to the runner.
- **croniter** (MIT): larger, marked beta, maintenance changed hands in 2024/2025. **Own parser**: the day-of-month
  and day-of-week OR rule and DST gaps and overlaps are easy to get wrong; cronsim is small enough to audit.

## Consequences
- Jobs and durable handlers run at least once and must be idempotent; connector runs are idempotent by design
  (ADR 0008).
- Polling costs a few small indexed queries per runner every 5 s.
- Jobs share the event loop with requests when the runner runs in the app process. Large instances (many
  connectors, 10'000+ objects) should run a dedicated worker; connector runs commit in batches so SQLite request
  writes interleave.
- `job_run`, `event_outbox` and `event_delivery` grow and need the retention job; `core.retention` is itself a
  registered job.
- Several Uvicorn workers or replicas are now useful for jobs on PostgreSQL, but the in-memory rate limits (threat
  model R-2) still recommend one API process.
- The spec's APScheduler entry (section 4) and the advisory-lock leader (section 3) are superseded by this record.
