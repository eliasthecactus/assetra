# Phase 2 design: jobs, outbox and connectors (Assetra 1.2)

This page is the implementation design of Assetra 1.2.0, the first release of phase 2. It covers the job runner,
the durable event outbox, the connector framework with its reconciliation engine, and the first two connector
modules, `conn_tls` and `conn_dns`. The decisions and their alternatives are recorded in
[ADR 0007](../adr/0007-job-runner-and-outbox.md) and [ADR 0008](../adr/0008-connectors-and-reconciliation.md);
the binding HTTP contract (every endpoint, model, error and the `connectors` section of `assetra.yaml`) is in the
[API contract](../api-contract.md). This page describes how the backend implements that contract and what the
frontend builds on top of it.

## Scope

| In 1.2 | Not in 1.2 |
| --- | --- |
| Database-backed job queue with cron schedules, retries, timeouts, run history, CLI and admin API | Notifications, webhooks and automation rules (phase 3, built on the outbox) |
| Durable outbox for every domain event, durable subscribers with retries and dead letters | Extensions and their jobs, subscribers and connectors (phase 3+, interfaces kept compatible) |
| Connector framework: kinds from modules, instances as data, runs, dry runs, logs, review queue, links, stale detection, field locks and provenance, `assetra.yaml` section | Writing back to source systems (spec: never in v1) |
| `conn_tls`: certificates from TLS handshakes | STARTTLS protocols (SMTP, IMAP, LDAP), client certificates |
| `conn_dns`: RDAP and DNS resolution | Other connectors of spec section 14 (Graph, vCenter, LDAP, CSV folders, REST) |
| `Asset.stale`, filter keywords `stale:` and `connector:` | Date-based status changes without a connector (phase 3 `notify_before_days` jobs) |

## Architecture

```mermaid
flowchart LR
    subgraph app["assetra process (API) and/or assetra worker"]
        API[Routers] --> SVC[Asset / relation services]
        SVC -->|same transaction| OUT[(event_outbox)]
        SVC -->|after commit| BUS[In-process bus]
        RUN[Job runner loop] -->|claim, lease| Q[(job_run)]
        RUN -->|tick| SCH[(job_schedule)]
        RUN -->|fan-out, deliver| OUT
        RUN --> DEL[(event_delivery)] --> DS[Durable subscribers]
        RUN --> CR[core.connector-run]
        CR --> ENG[Reconciliation engine]
        ENG -->|plan| SVC
        ENG --> K[Connector kind<br/>conn_tls / conn_dns]
        K -->|allowlist + SSRF guard + IP pinning| EXT((External systems))
    end
    API -->|enqueue in transaction| Q
```

- Everything new lives in the core (`assetra.core.jobs`, `assetra.core.connectors`); the two connectors are modules
  (`assetra_modules.conn_tls`, `assetra_modules.conn_dns`) that use only the public SDK
  (`assetra.core.connectors.sdk`) and the registry. The core never imports them.
- One runner loop per process that has `ASSETRA_JOBS_ENABLED=true` (default) and in every `assetra worker`. It
  claims jobs, ticks schedules, reaps lost leases and dispatches the outbox.
- A connector run is a job. The engine fetches from the kind, plans each batch without writing, then applies the
  plan through the existing services, so the single write path (validation, scopes, history, events, attribute
  sources, search text) stays intact.

## Data model

All new tables belong to the core branch. The connector modules have no tables of their own in 1.2 (their
configuration lives in `connector_instance.config`), so they ship no migration branch. Types and columns follow the
conventions of `assetra/core/models.py` (UUIDv7 strings, `UTCDateTime`, `JSONType` = JSON / JSONB).

### Migration `core_0003_jobs_outbox`

**`job_schedule`**: one row per cron schedule.

| Column | Type | Notes |
| --- | --- | --- |
| `key` | String(160) PK | `job:<job id>` or `connector:<instance id>` |
| `job_id` | String(120) | registered job id |
| `owner_kind` / `owner_id` | String(20) / String(120) | `job` + job id, or `connector` + instance id |
| `cron` | String(120) | effective expression |
| `default_cron` | String(120) null | registered default (module jobs); `null` for connector schedules |
| `timezone` | String(64) | IANA name |
| `payload` | JSON | payload of the enqueued runs (`{}` for module jobs, `{instance_id}` for connectors) |
| `enabled` | Boolean | admin switch (module jobs) or mirror of the connector's `enabled` |
| `next_run_at` | UTCDateTime null | null when disabled |
| `last_enqueued_at`, `last_skipped_at` | UTCDateTime null | |
| `last_run_id` | String(36) null | |
| `updated_at`, `updated_by` | | |

Index: `ix_job_schedule_due (enabled, next_run_at)`.

**`job_run`**: queue and history, one row per attempt.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | String(36) PK | UUIDv7 |
| `job_id` | String(120) | |
| `module_id` | String(80) | owning module (`core` for core jobs) |
| `schedule_key` | String(160) null | |
| `payload` | JSON | never secrets (rule, checked in review) |
| `status` | String(16) | `queued`, `running`, `succeeded`, `failed`, `retried`, `cancelled` |
| `trigger` | String(16) | `schedule`, `manual`, `retry`, `event`, `cli`, `system` |
| `triggered_by` | String(36) null | principal |
| `attempt`, `max_attempts` | Integer | |
| `retry_of` | String(36) null | previous attempt or manually retried run |
| `dedupe_key` | String(200) null | `job:<id>` by default, `connector:<instance id>` for connector runs |
| `run_after` | UTCDateTime | earliest start |
| `timeout_seconds` | Integer | |
| `lease_owner` | String(120) null | worker id |
| `lease_expires_at`, `heartbeat_at`, `started_at`, `finished_at` | UTCDateTime null | |
| `duration_ms` | Integer null | |
| `cancel_requested` | Boolean | |
| `result` | JSON null | ≤ 16 KiB |
| `error` | Text null | ≤ 4'000 characters |
| `created_at` | UTCDateTime | |

Indexes: `ix_job_run_due (status, run_after)`, `ix_job_run_job (job_id, created_at)`,
`ix_job_run_finished (finished_at)`, `ix_job_run_lease (lease_expires_at)` (partial, `status = 'running'`), and the
partial unique index `ux_job_run_dedupe (dedupe_key)` with `WHERE status IN ('queued', 'running')`
(`postgresql_where` and `sqlite_where`; both databases support partial indexes and `ON CONFLICT` against them).

**`job_worker`**: `id` String(120) PK (`<hostname>:<pid>:<random>`), `hostname`, `pid`, `version`,
`in_process` Boolean, `concurrency` Integer, `started_at`, `last_seen_at`. Rows whose `last_seen_at` is older than
24 h are deleted by `core.retention`.

**`event_outbox`**: `id` BigInteger PK autoincrement (Integer on SQLite), `name` String(120), `payload` JSON,
`actor_id` String(36) null, `source` String(80), `occurred_at`, `created_at`, `dispatched_at` null. Indexes: partial
`ix_event_outbox_pending (id) WHERE dispatched_at IS NULL`, `ix_event_outbox_created (created_at)`.

**`event_delivery`**: `id` BigInteger PK, `event_id` FK → `event_outbox.id` ON DELETE CASCADE, `subscriber_id`
String(160), `status` String(16) (`pending`, `delivered`, `dead`), `attempts` Integer, `next_attempt_at`,
`lease_owner`, `lease_expires_at`, `last_error` Text, `delivered_at`, `created_at`. Constraints:
`uq_event_delivery (event_id, subscriber_id)`, index `ix_event_delivery_due (status, next_attempt_at)`.

**`change_event.context`**: new nullable JSON column. `_hashed_fields()` adds `"context"` only when it is not
`None`, so every pre-1.2 row hashes exactly as before and `verify_chain()` needs no version switch.

### Migration `core_0004_connectors`

**`connector_instance`**

| Column | Type | Notes |
| --- | --- | --- |
| `id` | String(63) PK | slug `^[a-z][a-z0-9_-]{1,62}$` |
| `kind` | String(40) | kind key |
| `name` | String(200) | unique, case-insensitive (checked by the service under the instance row lock; no functional index, so SQLite and PostgreSQL behave the same) |
| `description` | Text | |
| `enabled` | Boolean | |
| `mode` | String(10) | `apply`, `propose` |
| `config` | JSON | validated against the kind's config model; never secrets |
| `secrets_enc` | Text null | AES-256-GCM of the JSON object of secrets, additional data `connector:<id>` |
| `schedule` | String(120) null | cron |
| `timezone` | String(64) | |
| `stale_after_runs` | Integer null | default 3 |
| `stale_guard_percent` | Integer null | default 50 |
| `timeout_seconds` | Integer | |
| `match_rules` | JSON null | `{type_key: [[field, ...], ...]}` |
| `created_at`, `created_by`, `updated_at`, `updated_by` | | |
| `version` | Integer | optimistic locking (`ETag`) |

**`connector_run`**: `id` String(36) PK, `instance_id` FK CASCADE, `job_run_id` String(36) null, `status`
String(24), `dry_run` Boolean, `partial` Boolean, `scope` JSON null, `trigger` String(16), `triggered_by`,
`queued_at`, `started_at`, `finished_at`, `counts` JSON, `stale_phase` String(20) null, `failed_scopes` JSON,
`error` Text null, `items_total`, `items_truncated`, `log_total`, `log_truncated`, `kind_version` String(20).
Indexes: `ix_connector_run_instance (instance_id, queued_at)`, `ix_connector_run_status (status)`.

**`connector_run_item`**: PK (`run_id` FK CASCADE, `seq`), `action` String(24), `type_key`, `external_id`
String(500) null, `asset_id` String(36) null, `name` String(300), `changes` JSON, `relation` JSON null, `message`
Text null. Index `(run_id, action)`. At most 2'000 rows per run.

**`connector_run_log`**: PK (`run_id` FK CASCADE, `seq`), `at`, `level` String(10), `message` Text (≤ 2'000
characters), `external_id` String(500) null. At most 1'000 rows per run.

**`connector_link`**: the external id tracking.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | String(36) PK | |
| `instance_id` | FK → `connector_instance` CASCADE | |
| `type_key` | String(80) | |
| `external_id` | String(500) | |
| `asset_id` | FK → `asset` CASCADE | purge removes links |
| `scope_keys` | JSON (list) | partitions that reported the object in its last seen run |
| `context` | JSON | ≤ 4 KiB, from `ExternalObject.context` |
| `first_seen_at`, `last_seen_at` | UTCDateTime | |
| `last_seen_run_id` | String(36) | |
| `missed_runs` | Integer | |
| `stale` | Boolean | |
| `stale_since` | UTCDateTime null | |
| `payload_hash` | String(64) null | SHA-256 of the normalised reported object at the last apply |
| `asset_version` | Integer null | asset version after the last apply (shortcut for unchanged objects) |

Constraints and indexes: `uq_connector_link_ext (instance_id, type_key, external_id)`,
`uq_connector_link_asset (instance_id, asset_id)`, `ix_connector_link_asset (asset_id)`,
`ix_connector_link_stale (instance_id, stale)`.

**`connector_proposal`**: `id` String(36) PK, `instance_id` FK CASCADE, `kind` String(10) (`create`, `link`),
`status` String(10) (`open`, `accepted`, `rejected`, `obsolete`), `type_key`, `external_id` String(500),
`target_asset_id` FK → `asset` SET NULL, `name` String(300), `payload` JSON (normalised reported object: fields,
match values, relations, scope, context), `payload_hash` String(64), `matched_by` JSON null, `first_run_id`,
`last_run_id`, `created_at`, `updated_at`, `decided_by`, `decided_at`, `decision_comment` Text,
`result_asset_id` String(36) null. Indexes: partial unique `ux_connector_proposal_open (instance_id, type_key,
external_id) WHERE status = 'open'`, `ix_connector_proposal_status (status, created_at)`,
`ix_connector_proposal_rejected (instance_id, type_key, external_id, payload_hash)` (lookup of earlier rejections).

**`relation_source`**: PK (`relation_id` FK → `relation` CASCADE, `instance_id` FK → `connector_instance`
CASCADE), `scope_keys` JSON, `first_seen_at`, `last_seen_at`, `last_seen_run_id`, `missed_runs`. Index
`(instance_id)`.

**Column additions**: `relation.origin` String(80) null (`null` = manual, `connector:<id>` = created by that
instance); `attribute_source.run_id` String(36) null, `locked_by` String(36) null, `locked_at` null, `lock_reason`
Text null.

### Type changes in `assets_web` 1.1.0 (YAML only, applied by type sync)

- `tls_certificate`: `key_type` gains `RSA-1024`, `ECDSA-P521`, `Ed448`, `other` (weak 1024-bit keys must stay
  visible); new fields `self_signed` (bool), `signature_algorithm` (string), `chain` (string, many: subjects of the
  intermediate certificates, leaf first excluded).
- `domain`: new fields `cname` (fqdn), `mail_servers` (fqdn, many), `registry_status` (string, many: RDAP status
  values such as `client transfer prohibited`).

## Configuration

New environment variables (documented in `reference/environment.md` with the implementation):

| Variable | Default | Meaning |
| --- | --- | --- |
| `ASSETRA_JOBS_ENABLED` | `true` | Run the job runner inside the app process. `false` on API-only replicas |
| `ASSETRA_JOBS_CONCURRENCY` | `2` | Jobs run in parallel per runner (outbox deliveries have their own limit of 4) |
| `ASSETRA_JOBS_POLL_SECONDS` | `5` | Poll interval of the runner loop |
| `ASSETRA_JOBS_LEASE_SECONDS` | `60` | Lease length; heartbeat every third of it |
| `ASSETRA_JOBS_SHUTDOWN_GRACE_SECONDS` | `20` | Time running jobs get on shutdown before they are released |
| `ASSETRA_JOBS_RETENTION_DAYS` | `30` | Finished job runs |
| `ASSETRA_EVENTS_RETENTION_DAYS` | `7` | Dispatched outbox rows with all deliveries finished; dead deliveries are kept twice as long |
| `ASSETRA_CONNECTOR_RUN_RETENTION_DAYS` | `90` | Connector runs with items and log |
| `ASSETRA_TIMEZONE` | `UTC` | Default time zone for new schedules |
| `ASSETRA_OUTBOUND_DENY_CIDRS` | empty | Extra blocked destination ranges for every outbound call (OIDC, connectors) |
| `ASSETRA_WORKER_ID` | generated | Stable worker id, e.g. a pod name |

Dependencies added to `backend/pyproject.toml`: `cronsim` (BSD-3-Clause), `tzdata` (Apache-2.0), `dnspython`
(ISC). TLS parsing uses `cryptography` (already present), RDAP uses `httpx` (already present).

## Registry API additions

`assetra/core/modules.py`:

```python
JobFn = Callable[["JobContext"], Awaitable[Mapping[str, Any] | None]]


@dataclass(frozen=True)
class Backoff:
    base_seconds: float = 30
    factor: float = 4
    max_seconds: float = 3600
    jitter: float = 0.2  # ±20 %


class Registry:
    ...
    def job(
        self,
        id: str,                                   # ^[a-z][a-z0-9_-]{0,62}$; full id "<module id>.<id>"
        *,
        fn: JobFn,
        cron: str | None = None,                   # default schedule; None = on demand only
        timezone: str | None = None,               # None = ASSETRA_TIMEZONE
        description: str = "",
        timeout: float = 300,
        max_attempts: int = 3,
        backoff: Backoff = Backoff(),
        payload: type[BaseModel] | None = None,    # validates manual payloads, published as payload_schema
        manual: bool = True,                       # may be triggered through the API / CLI
        dedupe: Literal["job", "none"] | Callable[[Mapping[str, Any]], str | None] = "job",
        on_abandon: Callable[["JobRunInfo"], Awaitable[None]] | None = None,  # final failure without fn finishing
    ) -> None: ...

    def subscribe(
        self,
        pattern: str,
        handler: Handler,
        *,
        durable: bool = False,                     # False: in-process after commit (1.1 behaviour)
        id: str | None = None,                     # required when durable; full id "<module id>.<id>"
        max_attempts: int = 10,
        timeout: float = 60,
    ) -> None: ...

    def connector(self, kind: type["ConnectorKind"]) -> None: ...
```

- `ModuleManager.__init__` collects jobs, durable subscribers and kinds of every installed module; duplicate job ids,
  subscriber ids or kind keys fail the start (like duplicate type keys).
- Core registers its own jobs through an internal registry with module id `core` (`core.connector-run`,
  `core.retention`), so the runner treats core and module jobs alike.
- `JobContext` (passed to `fn`):

```python
@dataclass
class JobContext:
    run_id: str
    job_id: str
    attempt: int
    trigger: str
    payload: Mapping[str, Any]
    runtime: Runtime
    log: logging.LoggerAdapter                    # job_id and run_id in every JSON log line
    def session(self) -> AbstractAsyncContextManager[AsyncSession]: ...
    def write_session(self) -> AbstractAsyncContextManager[AsyncSession]: ...
    def actor(self) -> AuthContext: ...           # AuthContext.system(source="job", name=f"job {job_id}")
    def cancelled(self) -> bool: ...              # cancel requested (the task is also cancelled)


class JobError(Exception):
    def __init__(self, message: str, *, retry: bool = True) -> None: ...
```

- Public helpers in `assetra.core.jobs`: `enqueue(session, job_id, payload=None, *, trigger, triggered_by=None,
  run_after=None, dedupe_key=None) -> JobRun` (in the caller's transaction; raises `AlreadyQueued(run)` on a dedupe
  conflict) and `wake()` (runs automatically after the commit of a session that enqueued).
- `DomainEvent` gains `id: int | None` (the outbox id, set when the session flushes) so durable handlers can
  deduplicate. A durable handler may raise `RetryLater(seconds)` to be retried without counting as an error in the
  log.

## Job runner

Package `assetra.core.jobs`: `cron.py` (cronsim wrapper and macros), `registry.py` (in-memory job and subscriber
specs), `runner.py` (loop), `queue.py` (enqueue, claim, finish, reap), `outbox.py`, `retention.py`, `service.py`
(admin operations used by API and CLI). `assetra.core.clock.now()` is the only time source (injectable in tests).

### Loop

```python
async def run_forever(self) -> None:
    await self.register_worker()                       # job_worker upsert, heartbeat every 15 s
    while not self.stopping:
        await self.tick_schedules()                    # due schedules → queued runs
        await self.reap_expired_leases()               # lost runners → failed attempt / retry
        await self.outbox.dispatch(limit=500)          # fan-out + up to 4 parallel deliveries
        free = self.concurrency - len(self.tasks)
        if free > 0:
            for run in await self.claim(free):
                self.tasks.add(asyncio.create_task(self.execute(run)))
        await self.wait(self.poll_seconds)             # returns early on wake() or a finished task
```

Every database step is a short transaction through `Database.write_session()`, so on SQLite request writes
interleave with the runner. Steps that find nothing cost one indexed query each.

### Claiming

PostgreSQL (several runners):

```sql
WITH due AS (
    SELECT id FROM job_run
    WHERE status = 'queued' AND run_after <= :now AND job_id = ANY(:runnable)
    ORDER BY run_after, id
    LIMIT :free
    FOR UPDATE SKIP LOCKED
)
UPDATE job_run AS j
SET status = 'running', lease_owner = :worker, lease_expires_at = :lease_until,
    heartbeat_at = :now, started_at = :now
FROM due WHERE j.id = due.id
RETURNING j.*;
```

SQLite (one process; the statement is atomic, so even a CLI process cannot claim the same row):

```sql
UPDATE job_run
SET status = 'running', lease_owner = :worker, lease_expires_at = :lease_until, heartbeat_at = :now, started_at = :now
WHERE id IN (SELECT id FROM job_run WHERE status = 'queued' AND run_after <= :now AND job_id IN (:runnable)
             ORDER BY run_after, id LIMIT :free)
RETURNING *;
```

`:runnable` are the job ids registered in this process whose module is enabled. Timestamps come from the
application clock (UTC); workers are assumed to be NTP-synchronised, and a skew of a few seconds is harmless against
a 60 s lease.

### Executing, heartbeat, finishing

```python
async def execute(self, run: JobRun) -> None:
    spec = registry.jobs[run.job_id]
    beat = asyncio.create_task(self.heartbeat(run))    # every lease/3
    try:
        async with asyncio.timeout(run.timeout_seconds):
            result = await spec.fn(JobContext(...))
        await self.finish(run, "succeeded", result=result)
    except TimeoutError:
        await self.fail(run, "timed out after ...s", retry=True)
    except JobError as exc:
        await self.fail(run, str(exc), retry=exc.retry)
    except asyncio.CancelledError:
        await self.after_cancel(run)                   # cancel requested → cancelled; shutdown → released
    except Exception as exc:
        log.exception(...)                             # stack trace only in the server log
        await self.fail(run, f"{type(exc).__name__}: {exc}"[:4000], retry=True)
    finally:
        beat.cancel()
```

- Heartbeat: `UPDATE job_run SET lease_expires_at = :until, heartbeat_at = :now WHERE id = :id AND lease_owner =
  :worker AND status = 'running' RETURNING cancel_requested`. No row: the lease was lost (reaped), the task is
  cancelled and its result discarded. `cancel_requested`: the task is cancelled.
- Finish and fail update with the same `lease_owner` / `status = 'running'` condition. A retryable failure with
  attempts left sets the row to `retried` and inserts the next attempt in the same transaction (`attempt + 1`,
  `retry_of`, same `dedupe_key`, `run_after = now + backoff(attempt)`, where
  `backoff(n) = min(max, base * factor ** (n - 1)) * uniform(1 - jitter, 1 + jitter)`). A final failure emits
  `job.failed` and calls `on_abandon` if the job registered one.
- Reaper: `running` rows with `lease_expires_at < now` (claimed `FOR UPDATE SKIP LOCKED` on PostgreSQL, 50 at a
  time) fail with `lease expired (runner lost)` and follow the same retry rule; `on_abandon` runs for final failures
  (the connector run job uses it to mark its `connector_run` as `failed`).
- Shutdown (lifespan exit, SIGTERM of `assetra worker`): stop claiming, wait up to the grace period, then cancel the
  remaining tasks and release their rows (`status = 'queued'`, lease cleared, attempt unchanged): an interruption by
  a deploy does not count as an attempt.

### Schedules

- `sync_schedules()` runs in `start_runtime()` (every process, idempotent upserts under the configuration lock used
  by `assetra.yaml`): rows for every registered job with a cron (an existing row keeps the admin's `cron`, `enabled`
  and `timezone`; `default_cron` is refreshed), and rows for every connector instance with a schedule. Connector
  changes keep their row in sync in the same transaction.
- Tick: due rows (`enabled AND next_run_at <= now`, `FOR UPDATE SKIP LOCKED` on PostgreSQL) are processed one by one.
  When the owner is unavailable (module disabled, connector disabled, kind unavailable) only `next_run_at` advances.
  Otherwise the run is enqueued with `INSERT ... ON CONFLICT (dedupe_key) WHERE status IN ('queued', 'running') DO
  NOTHING`; a conflict sets `last_skipped_at`. Then `next_run_at = next_after(now)` with a compare and set
  (`WHERE key = :key AND next_run_at = :old`), so even two processes on SQLite cannot enqueue the same tick twice.
  Ticks missed during downtime collapse into this one run.
- Disabling a module cancels its queued runs in the same transaction (`module_admin.record_module_change`); running
  ones finish. Its schedules are skipped while it is disabled.

### Placement and CLI

- Lifespan: after `apply_at_startup()`, if `ASSETRA_JOBS_ENABLED`, start the runner task; on exit stop it before
  `db.dispose()`. Tests set the variable to `false` and drive the runner with `await runner.run_until_idle()`
  (claims and executes until nothing is due, with the injectable clock).
- CLI (`assetra/cli/main.py`, every state change audited with source `cli`):

| Command | Effect |
| --- | --- |
| `assetra worker [--concurrency N]` | Dedicated runner without HTTP. Refused on SQLite (the server process runs jobs there) |
| `assetra jobs list` | Definitions, schedules, next run |
| `assetra jobs runs [--job ID] [--status S] [--limit N]` | Run history |
| `assetra jobs run JOB_ID [--payload JSON] [--wait \| --inline]` | Enqueue (default), wait for the result, or execute in the CLI process (records a `job_run` with trigger `cli`; for standalone installations without a running server) |
| `assetra jobs retry RUN_ID`, `assetra jobs cancel RUN_ID` | As the admin API |
| `assetra events deliveries [--status dead]`, `assetra events retry ID` | Outbox inspection |
| `assetra connectors list` | Instances with last run |
| `assetra connectors run ID [--dry-run] [--wait \| --inline]` | Enqueue a run, wait, or run in the CLI process |
| `assetra connectors test ID` | Test connection |

- `assetra rotate-key` additionally re-encrypts `connector_instance.secrets_enc`.

## Durable outbox

### Write path

```python
def stage(session: AsyncSession, event: DomainEvent) -> None:
    session.info.setdefault(_PENDING, []).append(event)
    row = EventOutbox(name=event.name, payload=event.payload, actor_id=event.actor_id,
                      source=event.source, occurred_at=event.at)
    session.add(row)
    session.info.setdefault(_ROWS, []).append((event, row))   # event.id = row.id after flush
```

`commit()` and `discard()` keep their semantics; the rollback that follows `discard()` removes the rows. Callers that
commit with plain `session.commit()` still get durable delivery, only the in-process publish is skipped (as today).

### Dispatch

1. Fan-out: `SELECT id, name FROM event_outbox WHERE dispatched_at IS NULL ORDER BY id LIMIT 500 FOR UPDATE SKIP
   LOCKED`; for each row insert `event_delivery` rows for the durable subscribers of enabled modules whose pattern
   matches (`fnmatch` as in the bus), `ON CONFLICT DO NOTHING`; set `dispatched_at`. Events without durable
   subscribers are only marked.
2. Delivery: claim up to 4 due deliveries (`status = 'pending' AND next_attempt_at <= now` and no live lease, `SKIP
   LOCKED`, short lease), call the handler outside the claim transaction with its timeout, then mark `delivered`, or
   increment `attempts` and set `next_attempt_at` (10 s × 2ⁿ, at most 1 h; `RetryLater` uses its own delay), or set
   `dead` after `max_attempts`.
3. Deliveries of subscribers whose module is disabled are not claimed; `core.retention` marks pending deliveries older
   than the event retention as `dead`.

### Which subscribers are durable

- Existing in-process subscribers keep working unchanged: `Registry.subscribe()` without `durable` is still
  published in memory after the commit. There are no first-party in-process subscribers in 1.1 (ISMS computes on
  read; verified in `assetra_modules/isms`), so the only user of the old path is test code, which keeps passing.
- Durable in 1.2: `conn_dns.new-domain` on `asset.created` (see `conn_dns`). The engine itself does not subscribe to
  events.
- Rule for new code: anything that must not be lost (notifications, webhooks, follow-up jobs, caches in other
  processes) subscribes durably and is idempotent; cheap, purely local reactions may stay in-process.

## Connector framework

Package `assetra.core.connectors`: `sdk.py` (public interface for modules), `schema.py` (JSON Schema normaliser),
`kinds.py` (kind registry), `instances.py` (CRUD, secrets, schedule sync, config as code), `context.py` (outbound
client, TCP opener, inventory reader, run log), `engine/` (`run.py`, `plan.py`, `apply.py`, `matching.py`,
`merge.py`, `stale.py`, `relations.py`), `proposals.py`, `provenance.py` (sources and locks). Routers:
`api/routers/connectors.py`, `api/routers/proposals.py`, `api/routers/jobs.py`.

### SDK (what a connector implements)

```python
# assetra/core/connectors/sdk.py (mirrored later in assetra-sdk, Apache-2.0)

Normalizer = Literal["exact", "lower", "hex"]


@dataclass(frozen=True)
class Target:
    type_key: str
    fields: frozenset[str]                               # writable: core keys and attribute names
    create_only: frozenset[str] = frozenset({"name"})
    match_rules: tuple[tuple[str, ...], ...] = ()        # defaults; external id link is always tried first
    normalize: Mapping[str, Normalizer] = field(default_factory=dict)   # for matching; name defaults to "lower"
    relations: frozenset[str] = frozenset()              # relation type keys the kind may create


@dataclass(frozen=True)
class OutboundPolicy:
    http_hosts: frozenset[str] = frozenset()             # for ctx.http; https only unless allow_http
    tcp_endpoints: frozenset[tuple[str, int]] = frozenset()   # for ctx.open_tcp
    dns_servers: frozenset[str] = frozenset()            # resolver IPs, or "system"
    dynamic: str | None = None                           # description of hosts added with ctx.allow_http_host
    allow_http: bool = False


@dataclass(frozen=True)
class ObjectRef:            # another object of the same run
    type_key: str
    external_id: str


@dataclass(frozen=True)
class AssetRef:             # a known asset id
    asset_id: str


@dataclass(frozen=True)
class MatchRef:             # an existing asset found by one field value (e.g. domain_name == host)
    type_key: str
    field: str
    value: Any


@dataclass
class ExternalRelation:
    type_key: str
    target: ObjectRef | AssetRef | MatchRef
    direction: Literal["out", "in"] = "out"              # out: this object → target


@dataclass
class ExternalObject:       # plain data: JSON-serialisable, so extension connectors can stream it over RPC
    type_key: str
    external_id: str                                     # stable id in the source, ≤ 500 characters
    fields: dict[str, Any]                               # key absent = not reported; None = reported empty
    asset_id: str | None = None                          # inventory-driven object: this is the asset (no matching)
    match: dict[str, Any] = field(default_factory=dict)  # match-only values (not written)
    relations: list[ExternalRelation] = field(default_factory=list)
    scope: str | None = None                             # partition that reported it, e.g. "endpoint:web1:443"
    scopes: list[str] = field(default_factory=list)      # further partitions (one certificate on several endpoints)
    context: dict[str, Any] = field(default_factory=dict)   # shown on the link, ≤ 4 KiB


@dataclass
class ScopeFailed:
    key: str                                             # same keys as ExternalObject.scope
    message: str


@dataclass
class RunScope:
    asset_ids: list[str] | None = None                   # partial run; None = complete run


@dataclass
class TestResult:
    ok: bool
    message: str
    details: list[tuple[str, str]] = field(default_factory=list)


class ConnectorKind(ABC):
    key: ClassVar[str]                                   # "tls"
    name: ClassVar[str]
    description: ClassVar[str] = ""
    version: ClassVar[str] = "1"
    config_model: ClassVar[type[BaseModel]]
    secrets_model: ClassVar[type[BaseModel] | None] = None   # fields: SecretStr only
    targets: ClassVar[tuple[Target, ...]]
    default_schedule: ClassVar[str | None] = None
    default_timeout: ClassVar[int] = 3600
    supports_test: ClassVar[bool] = True
    supports_partial: ClassVar[bool] = False
    max_objects: ClassVar[int] = 100_000
    outbound_summary: ClassVar[str] = ""

    @abstractmethod
    def outbound(self, config: BaseModel) -> OutboundPolicy: ...

    async def validate(self, ctx: "ValidateContext", config: BaseModel) -> list[tuple[str, str]]:
        """Database-aware checks at save time: (config path, message). Default: none."""
        return []

    async def test(self, ctx: "ConnectorContext", config: BaseModel, secrets: BaseModel | None) -> TestResult:
        raise NotImplementedError

    @abstractmethod
    def fetch(
        self, ctx: "ConnectorContext", config: BaseModel, secrets: BaseModel | None, scope: RunScope
    ) -> AsyncIterator[ExternalObject | ScopeFailed]: ...
```

`ConnectorContext` (built by the framework for runs and tests):

```python
class ConnectorContext:
    instance_id: str
    instance_name: str
    run_id: str | None                     # None for tests
    dry_run: bool
    now: datetime                          # run start; use it for every time-dependent decision
    log: RunLog                            # debug/info/warning/error(message, external_id=None); bounded
    http: httpx.AsyncClient                # allowlist hook, guarded transport, timeouts 10 s, no redirects,
                                           # responses over 4 MiB are cut off with an error
    async def open_tcp(self, host: str, port: int, *, tls: ssl.SSLContext | None = None,
                       server_name: str | None = None, timeout: float = 10
                       ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]: ...
    def allow_http_host(self, host: str, reason: str) -> None: ...   # only if policy.dynamic; logged
    def check_dns_server(self, server: str) -> None: ...              # resolver IP or "system" in policy.dns_servers
    async def inventory(self, type_key: str, *, fields: Sequence[str] = (), filter: str | None = None,
                        asset_ids: Sequence[str] | None = None) -> AsyncIterator[InventoryAsset]: ...
    def cancelled(self) -> bool: ...
```

- Kinds must not open sockets or HTTP clients themselves. Code review checks this; a test asserts that
  `conn_tls` and `conn_dns` work with `socket.getaddrinfo` patched to fail for every non-local host.
- `inventory()` reads live assets as the system (no scopes) and returns `id`, `type_key`, `name`, `status` and the
  requested attributes.

### Schemas for the generic form

`schema.py` turns `config_model.model_json_schema()` into the subset of the API contract ("Connector schema
format"): inline `$defs`, collapse `Optional[X]` (`anyOf` with `null`) into `X` without `required`, drop `title`s
Pydantic derives from class names, map `SecretStr` to `format: password` (or `pem` when the field has
`json_schema_extra={"format": "pem"}`), keep `x-assetra-*` hints from `json_schema_extra`, and reject (at start,
as a module error) any construct the subset cannot express. A unit test normalises the schemas of every installed
kind and validates them against a meta-schema of the subset.

### Instances

- Create and PATCH validate in this order: body model, kind availability, `config_model`, `secrets_model`, match
  rules against the type registry, schedule and time zone, then `kind.validate()`. Errors are collected and returned
  together (422) with request paths.
- Secrets: one JSON object `{name: value}` encrypted with `crypto.encrypt(settings, json, aad=b"connector:<id>")`.
  PATCH merges (`null` clears). Decryption failures at run time fail the run without retry (`JobError(retry=False)`)
  with "stored secrets cannot be decrypted (key changed?)".
- The effective outbound policy is computed from the stored config and returned in `ConnectorInstance.outbound`, so
  the admin sees exactly which hosts an instance can reach.
- Schedule sync: create, PATCH (`schedule`, `timezone`, `enabled`) and DELETE update the `job_schedule` row
  `connector:<id>` in the same transaction.
- Config as code: `loader.py` gets a `connectors` section model (generic: `id`, `kind`, `name`, `description`,
  `enabled`, `mode`, `schedule`, `timezone`, `stale_after_runs`, `stale_guard_percent`, `timeout_seconds`,
  `match_rules`, `config: dict`, `secrets: dict`), static checks only; `apply.py` adds `_Applier.connectors()` after
  `auth_sources()`, calling the same instance service with the system actor and comparing decrypted secrets so an
  unchanged file writes nothing; `export.py` writes placeholders `${CONNECTOR_<ID>_<SECRET>}`.

### Outbound calls

- HTTP: `ctx.http` is an `httpx.AsyncClient` with `guarded_transport()` and a request event hook that refuses any
  host not in `policy.http_hosts` or added by `allow_http_host()`, and any `http://` URL unless `allow_http`. The
  guard then resolves the host, rejects blocked addresses (now including `ASSETRA_OUTBOUND_DENY_CIDRS`) and pins the
  connection to the vetted addresses; TLS verification stays on and uses the host name.
- TCP/TLS: `ctx.open_tcp()` accepts only `(host, port)` pairs of `policy.tcp_endpoints`, resolves with
  `outbound.vetted_addresses()` and connects to the first vetted address that answers, passing `server_name` for SNI
  (empty for IP literals without SNI). No other resolution happens between check and connect.
- DNS: resolvers must be in `policy.dns_servers`; resolver addresses are checked with `address_blocked()`.
- Private and loopback destinations are allowed (internal endpoints, and the local test servers); link-local,
  metadata, multicast, reserved and unspecified addresses are not, nor the deny list.

## Reconciliation engine

### Run lifecycle

1. `POST /connectors/{id}/run` (or a schedule tick, an event, the CLI) inserts a `connector_run` (`queued`) and
   enqueues `core.connector-run` with payload `{run_id}` and dedupe key `connector:<id>` in one transaction. A dedupe
   conflict rolls back and answers 409 with the active run id.
2. The job loads instance, kind and run, checks that the kind is available and the instance enabled (or the run is a
   dry run), decrypts secrets, validates the stored config against the current model (a module upgrade may have
   changed it), sets the run to `running` and builds the context.
3. Phases: objects (fetch, plan, apply in batches), relations, stale (complete runs only), finalise. Counts are
   flushed to the run row after every batch so the UI can show progress.
4. Status: `failed` if `fetch()` raised or the run hit its timeout (objects applied so far stay; the stale phase is
   skipped), `cancelled` if cancelled, `completed_with_errors` if `errors > 0`, else `succeeded`. History
   `connector_run` / `finished` and the event `connector.run.finished` are written in the final transaction.

### Phase A: objects

```text
links    := all connector_link rows of the instance, keyed by (type_key, external_id)
indexes  := per target type, built lazily on first use: live assets of the type and its subtypes →
            {rule: {normalised key tuple: [asset ids]}}, plus asset id → (version, attributes, core fields)
for batch of 200 objects from fetch():
    dedupe within the run (same type and external id: merge relations and scopes, last fields win, warning)
    plan := [plan_object(o) for o in batch]          # no writes
    if not dry_run: apply(plan) in one write transaction, savepoint per object
    else:           overlay.add(plan)                # creates get placeholder ids for later lookups
    record items and counts
```

`plan_object(o)`:

1. **Normalise** `o.fields`: drop keys not in the target's `fields` (warning), validate and normalise each value with
   `validate_value()` of the field definition (invalid value: drop the key, warning), check `type_key` is a target.
2. **Identity**, first hit wins:
   - `o.asset_id` (inventory-driven): the asset must be live and of the target type or a subtype, else error.
   - Link `(instance, type, external id)`: the asset; if it is soft-deleted → `skip` ("asset is deleted").
   - Match rules in order (`effective_match_rules`, normalisers `exact`, `lower` (`name` default), `hex` (drop `:`,
     spaces and `-`, lower case)), against live assets of the type lineage plus the overlay: 0 candidates → next
     rule; 1 → match; more than 1 → `error` ("ambiguous match on [rule]: n assets"). A candidate already linked to
     another external id of this instance → `error`.
   - No hit → new.
3. **Shortcut**: linked, `payload_hash == link.payload_hash` and `asset.version == link.asset_version` → `unchanged`
   (no field comparison).
4. **Decide**:
   - New: `mode = apply` → `create` with all reported non-empty values allowed by `source_of_truth` (merge rule 2),
     default status if none; `mode = propose` → `propose_create` (unless an earlier rejection has the same
     `payload_hash`, then nothing).
   - Matched by a rule (not linked yet), or inventory-driven without link: `apply` → `link` plus field merge;
     `propose` → `propose_link`, except inventory-driven objects, which are linked directly (the connector read them
     from the inventory, so there is no identity decision to review).
   - Linked: field merge → `update` with a diff, or `unchanged`.
   - Field merge applies the eight merge rules of the API contract per field and counts `fields_locked` and
     `fields_conflicting`.
5. **Validate** the resulting state with the asset service's pure validation (`_validate_state` without writing),
   uniqueness against the database plus the run's overlay (two objects of the same run claiming one unique value →
   the second is an error), reference existence. Failures → `error` with the field message.

`apply(plan)` (one transaction per batch):

- `create`: `assets.service.create_asset(session, ctx, data, WriteOptions(source=f"connector:{id}", run_id=run_id,
  context=ctx_json))`; insert the link (`payload_hash`, `asset_version`, `scope_keys`, `context`).
- `update` / `link`: `patch_asset(session, ctx, asset_id, expected_version=planned_version, data, opts)`; upsert
  the link. A version conflict (someone edited the asset since planning) or a unique conflict re-plans the object
  once inside the savepoint against fresh data; a second failure is an `error` and the next run tries again.
- `unchanged` and every other seen object: bulk bookkeeping, one statement per batch:
  `UPDATE connector_link SET last_seen_at = :now, last_seen_run_id = :run, missed_runs = 0, scope_keys = ...
  WHERE id IN (...)`; links that were stale become fresh here (`stale = false`, history `stale_cleared`, asset-level
  transition → `asset.stale_changed`).
- Proposals: insert or refresh the open proposal (partial unique index guarantees one per object).
- `ctx` is `AuthContext.system(source=f"connector:{id}", name=instance.name)`: connectors are not scoped.
- The asset service gains `WriteOptions.run_id`, `WriteOptions.context` (passed to `history.record(context=...)`)
  and `WriteOptions.attribute_source` (defaults to `source`; the review queue uses it to keep `connector:<id>` while
  the history source is the reviewer's). `_touch_sources()` reads all rows of the asset in one query.

### Phase B: relations

All reported relations are kept in memory during phase A (10'000 objects with a few relations each is small). After
the last batch they are resolved: `ObjectRef` through the links (and the overlay in a dry run), `AssetRef` directly,
`MatchRef` through a one-off index lookup (`domain_name == host`). Unresolvable ends (object failed, proposal still
open, no matching asset) are skipped with a debug line; a relation of a proposed object is stored in the proposal.

For each resolved `(type, from, to)` in batches of 200:

- Exists: upsert `relation_source(relation, instance)` as seen (bulk). Manual relations gain a source row too (shown
  as "also reported by"), but never change their origin.
- Does not exist: `create_relation` through the relation service's internal variant (`origin = connector:<id>`,
  system actor, context); type, cardinality and self-relation errors become run errors. Then insert the
  `relation_source` row.

### Phase C: stale detection and clean-up

Runs only when the run is complete (`scope` empty), not failed or cancelled, and `stale_after_runs` is set;
otherwise `stale_phase` records why it was skipped.

1. Missed links: links of the instance with `last_seen_run_id != run` and no `scope_keys` entry in the run's failed
   scopes.
2. Guard: if the missed links exceed `stale_guard_percent` of the instance's non-stale links (and at least 10
   links), skip the phase (`stale_phase = 'skipped_guard'`, a warning): an empty or broken source answer must not
   flag the whole inventory.
3. `missed_runs += 1` in one statement; links reaching `stale_after_runs` become stale (`stale_since`), each with a
   `connector_link` / `marked_stale` history row; assets whose links are now all stale emit `asset.stale_changed`.
4. Relation sources not seen and not covered by a failed scope: `missed_runs += 1`; at the threshold the source row
   is deleted; a relation with `origin` set and no remaining source rows is deleted through the relation service
   (history `relation` / `deleted`, source `connector:<id>`, context). Relations without `origin` are never deleted.
5. Open proposals of the instance not reported in this run become `obsolete` (item `proposal_obsolete`). In `apply`
   mode every open proposal of the instance becomes `obsolete`.

A dry run computes phase C on copies of the counters and reports the items without writing.

### Dry run

The dry run runs the same fetch and the same planner. Instead of applying, each batch's plan is added to an
in-memory overlay (placeholder ids for creates, planned unique values, planned links), so later batches, phase B and
phase C see the state a real run would have produced. Items and counts are recorded as for a real run. The preview
is exact up to concurrent changes between the dry run and a real run, and up to differences in what the source
returns. Nothing but the `connector_run` row, its items and log is written (no proposals, no links, no history
except the `connector_run` / `finished` row, no events except `connector.run.finished`).

### Idempotency

The second run over unchanged source data hits the shortcut (or finds no field difference) for every object,
creates no relation and changes no stale state. It writes only `connector_link` bookkeeping (one statement per
batch), relation source bookkeeping and the run record. A test asserts zero new rows in `change_event`,
`event_outbox`, `asset`, `relation` and unchanged `attribute_source` rows after a second run, on both databases.

### Conflict handling summary

| Situation | Behaviour |
| --- | --- |
| Asset edited by a person during the run | Version conflict on apply → re-plan once with fresh data; merge rules decide again |
| Asset created by a person during the run, matching a planned create | Unique conflict → re-plan → becomes a link (apply) or the create proposal becomes obsolete later |
| Two instances report different values (no `source_of_truth`) | Incumbent keeps the field; the other counts `fields_conflicting` and logs at debug |
| Field locked | Never written (`fields_locked`) |
| Linked asset soft-deleted | Object skipped; restore the asset to resume |
| Ambiguous match | Object error, nothing written; fix the data or the match rules |
| Source partition fails (endpoint down, DNS timeout) | `ScopeFailed`; its objects and relations do not count as missed |
| Fetch raises half-way | The objects received so far are applied (also the unfinished batch), then the run is `failed`; no stale phase |
| Relation cardinality violated | Relation error, objects unaffected |
| Proposal accepted while a run is active | Both use the link's unique constraint; the loser gets 409 / an object error and retries |

## conn_tls

Module `assetra_modules.conn_tls` (id `conn_tls`, version 1.0.0, `depends_on = ["core>=1.2", "assets_web>=1.1"]`,
`default_enabled = True`: it is inert until an instance is configured). Kind `tls`, no secrets, no partial runs,
default schedule `0 */6 * * *`.

**Config model** (`TlsConfig`): `endpoints` (1..1'000 items: `host` (`format: host`), `port` (default 443), `sni`
(optional fqdn), `asset_id` (optional `asset-ref`)), `match_domains` (default true), `set_status` (default true),
`expiring_days` (optional; default = `notify_before_days` of `valid_to`, i.e. 30), `timeout_seconds` (default 10),
`concurrency` (default 10, max 50), `allow_legacy_tls` (default false: when true, TLS 1.0/1.1 and security level 0
ciphers are allowed so certificates of old devices can be read). Duplicate `(host, port, sni)` → 422.
Every `asset_id` must exist and be readable by the caller: the framework checks all `format: asset-ref` values (and `x-assetra-asset-types`) for every kind, so `TlsKind.validate()` has nothing left to do.

**Outbound policy**: `tcp_endpoints` = the configured `(host, port)` pairs.

**Fetch**, per endpoint with a semaphore of `concurrency`:

1. `ctx.open_tcp(host, port, tls=context, server_name=sni or (host if host is a name else None))` with an
   `SSLContext(PROTOCOL_TLS_CLIENT)`, `check_hostname = False`, `verify_mode = CERT_NONE`: the certificate is read,
   not trusted.
2. Leaf: `ssl_object.getpeercert(binary_form=True)`; chain: `ssl_object.get_unverified_chain()` (Python 3.13).
   Parse with `cryptography.x509`.
3. On connect, handshake or timeout errors: `ScopeFailed("endpoint:<host>:<port>", message)`.

**Mapping** (target `tls_certificate`, fields `name`, `status`, `subject`, `sans`, `issuer`, `valid_from`,
`valid_to`, `key_type`, `certificate_serial`, `fingerprint_sha256`, `self_signed`, `signature_algorithm`, `chain`;
`create_only = {name}`; match rules `[[fingerprint_sha256], [certificate_serial, issuer]]`, normalisers
`fingerprint_sha256: hex`, `certificate_serial: hex`; relations `secured_by`):

| Field | Value |
| --- | --- |
| external id | SHA-256 fingerprint, lower-case hex without separators |
| `fingerprint_sha256` | upper-case hex pairs separated by `:` (95 characters, matches the type's regex) |
| `name` | subject CN (else first DNS SAN, else the fingerprint's first 16 characters) + ` (<valid_to date>)`, so renewals get distinct names |
| `subject`, `issuer` | RFC 4514 strings |
| `sans` | DNS names and IP addresses of the SAN extension |
| `valid_from`, `valid_to` | `not_valid_before_utc`, `not_valid_after_utc` |
| `certificate_serial` | upper-case hex without separators |
| `key_type` | RSA 1024/2048/3072/4096 → `RSA-<bits>`, other RSA sizes → `other`; EC secp256r1 → `ECDSA-P256`, secp384r1 → `ECDSA-P384`, secp521r1 → `ECDSA-P521`; Ed25519, Ed448; anything else (DSA, other curves) → `other`, with the exact key in the run log |
| `signature_algorithm` | OID name, e.g. `sha256WithRSAEncryption` |
| `self_signed` | issuer equals subject and the signature verifies with the certificate's own key |
| `chain` | subjects of the further certificates the server sent, in order |
| `status` | only with `set_status` and if the status exists for the type: `expired` if `valid_to < ctx.now`, `expiring` if `valid_to - ctx.now ≤ expiring_days`, else `active` |
| `scope` | `endpoint:<host>:<port>` (host lower-case) |
| `context` | `{endpoints: ["host:port (sni)"], tls_version, cipher}` |

**Relations**: for an endpoint with `asset_id`: `secured_by` from that asset to the certificate
(`ExternalRelation("secured_by", AssetRef(asset_id), direction="in")`). With `match_domains` and a host (or SNI) that
is a name: `MatchRef("domain", "domain_name", name)` in the same direction. A certificate served on several
endpoints is one object with all their scopes and relations.

**Status decision**: the connector sets `expiring` / `expired` because the type defines them and nothing else does
before phase 3; the status is a normal mergeable field, so a lock keeps a manual status (for example `retired`).
Certificates no longer reported keep their last status until phase 3 date jobs exist.

**Test**: handshake with up to three endpoints; details Subject, Issuer, Valid to, Key, TLS version per endpoint.

**Tests** (`assetra_modules/conn_tls/tests/`): a fixture generates a CA, an intermediate and leaves with
`cryptography` (RSA-2048, RSA-1024, EC P-256, EC P-384, Ed25519, expired, expiring in 10 days, self-signed) and
starts `asyncio.start_server` TLS servers on `127.0.0.1` with random ports; one server selects certificates by SNI
(`sni_callback`). Covered: mapping of every field and key type, chain, status with a fixed clock, fingerprint match
of a manually created certificate (formats `AB:CD:..` and `abcd..`), serial + issuer fallback, `secured_by` from
`asset_id` and from a matching domain, endpoint down → `ScopeFailed` and no stale counting, renewal (new
fingerprint: new asset; old one stale after n runs; old relation removed), legacy TLS switch, outbound policy
refuses an endpoint not in the config.

## conn_dns

Module `assetra_modules.conn_dns` (id `conn_dns`, version 1.0.0, `depends_on = ["core>=1.2", "assets_web>=1.1",
"assets_net>=1.0"]`, `default_enabled = True`). Kind `dns`, no secrets, partial runs supported (domain asset ids),
default schedule `30 4 * * *`.

**Config model** (`DnsConfig`): `domains` (0..5'000 fqdns), `include_domain_assets` (default true),
`create_domains` (default true: create assets for listed domains that do not exist), `rdap` (default true),
`resolve` (default true), `record_types` (subset of `A`, `AAAA`, `CNAME`, `MX`; default `[A, AAAA, CNAME]`),
`create_ip_assets` (default true), `set_status` (default true), `expiring_days` (default 30), `resolvers` (IP
addresses; empty = system resolver), `timeout_seconds` (default 5), `concurrency` (default 10),
`rdap_bootstrap_url` (default `https://data.iana.org/rdap/dns.json`, advanced: an internal mirror for restricted
networks). At least one of `domains` / `include_domain_assets` (422).

**Outbound policy**: `http_hosts` = host of `rdap_bootstrap_url`; `dynamic` = "RDAP servers listed in the IANA
bootstrap registry" (`allow_http_host()` for the `https` base URLs of the TLDs actually queried); `dns_servers` =
`resolvers` or `system`.

**Objects**:

- Domain (target `domain`, fields `name`, `domain_name`, `status`, `registrar`, `expires_on`, `nameservers`,
  `dnssec`, `registry_status`, `cname`, `mail_servers`; `create_only = {name, domain_name}`; match rule
  `[[domain_name]]`): external id = the lower-case name; inventory domains carry `asset_id`; listed domains without
  asset are created (or proposed) when `create_domains`, else skipped with a warning. Scope `domain:<name>`.
- RDAP (if enabled): longest matching TLD entry of the bootstrap file, `GET <base>domain/<name>` with
  `Accept: application/rdap+json`, 1 MiB limit, no redirects. `registrar` = `fn` of the vCard of the entity with role
  `registrar`; `expires_on` = date of the `expiration` event (UTC); `nameservers` = `ldhName`s, lower case, sorted;
  `dnssec` = `secureDNS.delegationSigned`; `registry_status` = `status`. 404 → the name is not registered at the
  registry (a host name): RDAP fields are not reported, info line. 429 → no further queries to that server in this
  run (warning, `Retry-After` noted). Other errors → warning, RDAP fields not reported. RDAP problems never fail the
  domain's scope.
- Status (with `set_status` and a known expiry): `expired`, `expiring` (within `expiring_days`) or `active`.
- DNS (if enabled) through `dns.asyncresolver.Resolver` with the configured servers and `lifetime =
  timeout_seconds`: `cname` = first CNAME target of the name; A/AAAA answers (after following CNAMEs) become IP
  objects; `mail_servers` = MX targets ordered by preference, then name. NXDOMAIN and NOANSWER are answers (no
  addresses); SERVFAIL and timeouts are `ScopeFailed("domain:<name>")`.
- IP address (target `ip_address`, fields `name`, `address`; `create_only = {name, address}`; match rule
  `[[address]]`): external id = normalised address; one object per address with the scopes of every domain that
  resolved to it and `context = {resolved_from: [...]}`. With `create_ip_assets = false` no IP objects are reported;
  relations then use `MatchRef("ip_address", "address", addr)` to existing assets only.
- Relations: `resolves_to` from the domain to each address (`ObjectRef` or `MatchRef`).

**Durable subscriber** `conn_dns.new-domain` on `asset.created`: for a domain asset (type `domain` or a subtype)
whose event `source` does not start with `connector:`, enqueue a partial run (`scope.asset_ids = [id]`, trigger
`event`) for every enabled `dns` instance with `include_domain_assets`. If the instance has an active run, raise
`RetryLater(300)` so the delivery is retried (up to 10 attempts) instead of being lost.

**Tests** (`assetra_modules/conn_dns/tests/`): a fake resolver (`conn_dns.resolve.make_resolver` replaced through a
fixture) with A, AAAA, CNAME chains, MX, NXDOMAIN, SERVFAIL and timeout answers; RDAP through `httpx.MockTransport`
plugged into the context's client (the allowlist hook still runs) with fixture files for the bootstrap registry and
domain answers (registrar vCard, expiration event, `secureDNS`, status list, 404 for a host name, 429). Covered: field
mapping, IP asset creation and matching of existing IPs, `resolves_to` relations and their removal after n runs when
the answer changes, SERVFAIL → no stale counting, create versus skip for listed domains, propose mode, the durable
subscriber (event → partial run, `RetryLater` while busy), dynamic allowlist (an RDAP host not in the bootstrap file
is refused).

## Security notes

- **Permissions**: `connectors:manage` lets its holder make Assetra open connections to internal hosts and ports; it
  is given only by `administrator` and custom roles, needs re-authentication for create, delete and changes of
  `config`, `secrets` and `match_rules`, and every change is audited with severity `high`. Test calls and manual runs
  are audited too.
- **Secrets**: encrypted at rest with the instance id as additional data (a ciphertext cannot be moved to another
  instance), write-only in the API, never in history, logs or exports (placeholders), re-encrypted by
  `rotate-key`. Job payloads and event payloads never contain secrets or field values.
- **SSRF and scanning**: every outbound call goes through the instance's allowlist, then the SSRF guard with IP
  pinning; `ASSETRA_OUTBOUND_DENY_CIDRS` blocks additional ranges (for example management networks). Response
  bodies are never returned to the API; TLS and DNS errors are reported as short messages.
- **Data poisoning**: a compromised or spoofed source writes wrong data. Mitigations: provenance per field, history
  with run ids, locks, `source_of_truth`, `propose` mode, dry runs, the stale guard. DNS answers are not DNSSEC
  validated by Assetra (resolver's job), TLS certificates are recorded, not trusted.
- **Scopes**: connectors write as the system and are not limited by the creator's scopes; asset references in a
  config are checked against the creator's read scope at save time. Accepting a proposal needs `assets:write` for the
  resulting asset.
- **Resource limits**: object limit per run, batch commits, bounded items and log, response size limits, per-endpoint
  timeouts, concurrency limits, run timeout.
- **Threat model additions** (to be written into `security/threat-model.md` before 1.2 ships): a "Job runner and
  outbox" section (JR-1 lost or duplicated jobs: leases and idempotency; JR-2 payload confidentiality; JR-3 outbox
  rows are not hash-chained, the audit chain stays the authority; JR-4 a CPU-heavy job slowing the API: dedicated
  worker), a "Connectors" section (CN-1 internal probing through TLS/DNS connectors; CN-2 secrets at rest; CN-3
  data poisoning; CN-4 scope bypass through system writes; CN-5 resource exhaustion by large sources; CN-6 field locks
  used to block synchronisation, visible and audited; CN-7 review queue accepts outside scope), module sections for
  `conn_tls` and `conn_dns`, and residual risks "connectors can reach every private address not on the deny list" and
  "connector writes bypass role scopes".

## Test plan

All database tests run on SQLite and PostgreSQL (existing `database_url` fixture). No test needs the internet: a
session fixture patches `socket.getaddrinfo` and `socket.create_connection` to refuse every non-loopback
destination, and connectors are tested against local TLS servers, fake resolvers and `httpx.MockTransport`.

| Area | Tests |
| --- | --- |
| Cron | cronsim wrapper: macros, invalid expressions (422 messages), next runs in `Europe/Zurich` across both DST changes, `/meta/cron` |
| Queue | enqueue in a transaction (rollback → no run), dedupe (`ON CONFLICT` on both databases), claim order, lease and heartbeat, reaper with a fake clock, retry with backoff and `retry_of`, `JobError(retry=False)`, timeout, cancel queued and running, shutdown release, `on_abandon` |
| Concurrency (PostgreSQL) | two runners with separate engines claim 200 jobs: each runs exactly once; two runners tick the same due schedule: one run |
| Schedules | sync keeps admin overrides, misfire runs once, disabled module skips and cancels queued runs, connector schedule mirror |
| Outbox | row written with the change and removed on rollback, fan-out per durable subscriber, retries, `RetryLater`, dead letter and retry, disabled module, in-process subscribers unchanged (existing tests), retention |
| Registry | duplicate job, subscriber and kind ids fail the start; kind schemas normalise to the subset |
| Instances | CRUD, slug and name rules, reauth, `If-Match`, secrets write-only and merge, schedule validation, match rule validation, unavailable kind, delete cleanup, history diffs without secrets |
| Engine (fake kind in `tests/connectors/fakekind.py`) | identity order (asset id, link, rules), ambiguity, soft-deleted skip, each merge rule including incumbent and `null` clearing, create-only, locks, propose create/link, accept with overrides, reject memory by hash, obsolete proposals, stale threshold, failed scopes, partial runs, stale guard, unstale, relation create/claim/remove/manual-kept/multiple reporters, cardinality error, version conflict re-plan, unique conflict re-plan, idempotent second run, dry run items equal to the real run's items |
| Provenance and filters | `Asset.stale`, `stale:` and `connector:` filters and parameters, `/assets/{id}/sources`, locks API and history, `source_of_truth` syntax on type writes |
| Permissions and redaction | every new endpoint's permission (403 with `missing`), proposal visibility by scope, confidential values redacted in run items and proposals |
| Config as code | `connectors` section create/update/no-op, secrets via `${ENV}` and `${file:}`, export placeholders round trip, unknown kind and invalid config paths |
| Security | allowlist refusals (HTTP host, TCP endpoint, DNS server), blocked metadata address even when configured, deny CIDRs, IP pinning against a resolver that changes its answer, response size limit, `rotate-key` re-encrypts connector secrets |
| API contract | OpenAPI document diff in CI (existing check) |
| conn_tls, conn_dns | see their sections |
| Performance (opt-in, `ASSETRA_PERF=1`, PostgreSQL) | see below |

## Performance plan

Target: one instance with 10'000 objects (plus up to 2 relations each) on PostgreSQL.

- Preloading: one query per target type for live assets (id, version, name, attributes), one for the instance's links
  and one for its relation sources; matching then runs in memory (a few MB for 10'000 assets).
- Batches of 200 objects per transaction; savepoint per changed object only; unchanged objects need no row access
  thanks to `payload_hash` + `asset_version`.
- Bookkeeping as one `UPDATE ... WHERE id IN (...)` (or `UPDATE ... FROM (VALUES ...)` on PostgreSQL) per batch.
- Writes stay on the asset service (history, outbox and attribute sources per asset). The history advisory lock is
  held per batch transaction, so API writes wait at most one batch.
- `_touch_sources()` batched (one select per asset instead of one per field); unique checks reuse the preloaded
  index where the field is a match field.
- Event loop fairness: `await asyncio.sleep(0)` between planned objects; commits release the SQLite write lock.
- Budgets, measured by the opt-in test with a fake kind on the CI PostgreSQL container: first run (10'000 creates)
  ≤ 180 s, unchanged second run ≤ 20 s and zero inventory writes, a run changing 100 objects ≤ 30 s. Memory of the
  run ≤ 200 MB. Results go into the pull request; regressions beyond 25 % fail the opt-in job.
- Measured for 1.2.0 (06.12.2026, PostgreSQL 17 in Docker on a developer Mac, `tests/connectors/test_perf.py`,
  10'000 objects): first run 48.9 s, unchanged second run 0.9 s with no asset writes, 100 changed objects 1.2 s,
  peak resident memory growth 9 MB.

## Implementation order (backend work packages)

| WP | Content | Done when | Unblocks frontend |
| --- | --- | --- | --- |
| 1 | Foundations: `core.clock`, settings, dependencies, migration `core_0003`, `change_event.context` in history and API, permissions catalogue and role updates | Migration on both databases, chain verification of old and new rows | `ChangeEvent.context`, `/meta/permissions` |
| 2 | Job runner: registry, cron, queue, runner loop, lifespan, retention job, `worker` and `jobs` CLI, `/admin/jobs*`, `/admin/job-*`, `/meta/cron` | Queue and concurrency tests green | Jobs page (schedules, runs, runners) |
| 3 | Outbox: `stage()` change, fan-out, deliveries, durable subscribers, `RetryLater`, `/admin/event-*`, CLI | Outbox tests green, existing event tests unchanged | Jobs page events tab |
| 4 | Connector framework: migration `core_0004`, SDK, schema normaliser, kind registry, instances CRUD, secrets, test endpoints, outbound context, schedule sync, config as code, `rotate-key`, fake kind | Instance and config-as-code tests green | Connectors list, create/edit with schema form, test connection |
| 5 | Reconciliation engine: plan/apply, links, merge, locks and sources API, `source_of_truth` validation, proposals and review API, relations, stale, dry run, run items and log, asset `stale` and filters, `asset.stale_changed` | Engine, idempotency and dry-run tests green on both databases | Run now / dry run, run detail, review queue, asset sources panel, locks, stale filter |
| 6 | `conn_tls` and `assets_web` 1.1.0 | conn_tls tests green | Real TLS instances |
| 7 | `conn_dns` (dnspython) with the durable subscriber | conn_dns tests green | Real DNS instances, refresh button |
| 8 | Performance test and optimisations, user and admin documentation, threat model sections, changelog, roadmap | Budgets met, docs build strict | |

The frontend can start immediately against this contract with mocked responses; the table shows when each part
becomes real.

## Frontend work

For the frontend engineer: everything below uses only endpoints and models of the API contract. All pages follow the
existing patterns (standalone components, signals, PrimeNG, `*can` permission directive, problem-detail interceptor,
reauth flow on `403 reauth-required`, `If-Match` with the `version`, EN and DE strings).

### Shared components

| Component | Purpose |
| --- | --- |
| `SchemaForm` | Renders a `SchemaNode` (contract section "Connector schema format") as a reactive form: scalars, enums, formats, nested objects as fieldsets, arrays of scalars as chip/list inputs, arrays of objects as an editable table or repeatable group; groups (`x-assetra-group`), order, "Advanced" collapse; client-side checks for the listed keywords; maps 422 `errors[].field` paths (`config.endpoints.1.port`) to controls; omits empty optional values. Reused for job payloads |
| `SecretFields` | Renders `secrets_schema`: password or PEM inputs, "stored" state from `secrets_set` with Replace and Clear; emits only changed secrets (`string` or `null`) |
| `AssetRefInput` | Asset picker for `format: asset-ref` (search `/search`, restricted by `x-assetra-asset-types`) |
| `ScheduleEditor` | Presets (manual only, hourly, daily at, weekly on, custom cron), time zone picker (browser `Intl.supportedValuesOf('timeZone')`), live preview of the next 5 runs via `/meta/cron`, validation message |
| `RunStatusChip`, `RunCounts` | Status colours for connector and job runs; compact counts (created / updated / errors / stale) and full grid |
| `DiffView` | Reuse `features/admin/diff-view.component.ts` for run items, proposals and history (with `redacted`) |
| `ProvenanceBadge` | Extend `source-badge.component.ts`: connector name for `connector:<id>`, tooltip with run id and `observed_at`, lock icon |

### Pages

1. **Connectors list** (`/connectors`): table with name, kind, mode, enabled (toggle for `connectors:manage`),
   schedule and next run, last run (status chip, time, compact counts), stale count, open proposals; row actions Run
   now, Dry run (`connectors:run`), Edit; "New connector" opens a kind picker (cards from `/connector-kinds`,
   unavailable kinds disabled with a hint to enable the module). "Managed by assetra.yaml" badge from
   `ConfigStatus.managed.connectors` (only when `/admin/config-status` is permitted).
2. **Create / edit** (`/connectors/new?kind=`, detail tab `settings`): sections General (name, id derived from the
   name on create and editable until saved, description, enabled, mode with an explanation of propose), Schedule
   (`ScheduleEditor`), Configuration (`SchemaForm` with `config_schema`), Credentials (`SecretFields`),
   Reconciliation (stale after n runs, stale guard, match rules editor per target type: ordered list of rules, each a
   multi-select of the type's fields, reorder, "reset to defaults" = `null`), Advanced (timeout). Buttons: Test
   connection (unsaved values: `/connector-kinds/{kind}/test` on create, `/connectors/{id}/test` on edit; shows
   `TestResult` details), Save (reauth when needed), Delete (confirmation naming what is kept and what is removed,
   reauth). Kind unavailable: configuration read-only with a notice.
3. **Connector detail** (`/connectors/:id`): tabs
   - Overview: last run, active run with live counts (poll `/connector-runs/{id}` every 2 s while queued or
     running), next run, stats, what the kind writes (targets: types, fields, relations), effective outbound
     allowlist, actions Run now, Dry run, Cancel, Test.
   - Runs: `Page<ConnectorRun>` with status, trigger, dry-run badge, started, duration, compact counts; filters
     status and dry run.
   - Objects: `Page<ConnectorLink>` with asset link, type, external id, last seen, missed runs, stale badge, context
     popover; filters type, stale, search.
   - Settings: the edit form.
4. **Run detail** (`/connectors/:id/runs/:runId`): header (status, trigger, who, times), dry-run banner ("Preview:
   nothing was written"), full counts grid, stale phase explanation (`stale_phase` values), failed scopes, items
   table (filter by action, diff per item, relation items, links to assets), log viewer (level filter, monospace,
   paging), notices when items or log were truncated.
5. **Review queue** (`/connectors/review`): table of open proposals with selection, kind chip (create / link),
   type, name, connector, matched by, updated; filters connector, type, kind, status; side panel with values,
   `changes` diff, relations (unresolvable ones greyed), context; Accept (dialog: reason, and for create proposals
   optional overrides: owner, org unit, location, status, criticality, tags, attribute values through the existing
   `schema-ui` form prefilled from `values`), Reject (comment), bulk accept and reject with a per-item result
   summary. Navigation badge with the open count (`total` of `?status=open&limit=1`, refreshed every minute).
6. **Jobs** (`/admin/jobs`): tabs
   - Schedules: owner (job or connector, linking to the connector), cron with next run, time zone, enabled toggle,
     last run; edit dialog with `ScheduleEditor` and "reset to default" (`cron: null`); connector rows read-only.
   - Runs: `Page<JobRun>` with filters job, status, trigger, time range; detail drawer (payload, result, error,
     attempts chain via `retry_of`); actions Retry, Cancel; job list with Run now (payload form through `SchemaForm`
     when `payload_schema` is set, hidden when `manual` is false).
   - Events: event deliveries, default filter `dead`, payload view, Retry.
   - Runners: `RunnerStatus` workers with alive indicator, queue and outbox numbers; a warning banner on the Jobs page
     and the connectors list when no runner is alive ("Jobs are not running: start the server with
     ASSETRA_JOBS_ENABLED=true or an assetra worker").
7. **Asset detail additions**:
   - Stale badge in the header ("No longer reported by any connector since …").
   - Sources panel (from `/assets/{id}/sources`): one row per link with connector (link to its detail), type,
     external id, first and last seen, missed runs, stale, context key/value pairs, Refresh button (`connectors:run`,
     only if `supports_refresh`) starting a partial run.
   - Field provenance: `ProvenanceBadge` next to every value; lock toggle per field for `assets:write` (dialog with
     optional reason; uses `POST /assets/{id}/locks`); locked fields show who locked when and why.
   - Edit form: for fields whose source is a connector and that are not locked, a hint "This value comes from
     <connector> and will be overwritten by its next run" with a "Lock this field" checkbox (after a successful
     PATCH, call the locks endpoint).
   - History: show `context.connector_name` for connector sources, link `run_id` to the run detail, show
     `proposal_id` for accepted proposals.
   - Relations panel: origin badge for `origin: 'connector'`, tooltip with `reported_by`; deleting such a relation
     warns that the connector will create it again.
8. **Asset list**: stale filter (any / stale / not stale → `stale=` parameter, reflected in the URL), connector
   filter (select of instances → `connector=`), optional "Stale" column; filter-expression help mentions `stale:` and
   `connector:`.
9. **Type designer**: `source_of_truth` becomes a select with "Default (connectors win, incumbent keeps)", "Manual
   only", "Kind: …" (from `/connector-kinds`) and "Instance: …" (from `/connectors`), with the merge-rule
   explanation as help text; unknown stored values are shown as-is with a warning.
10. **Navigation**: top-level "Connectors" (`connectors:read`) with "Review queue"; Admin → "Jobs"
    (`admin.jobs:read`), see the contract's "Navigation" table.

## Implementation notes (1.2.0 backend)

Where the implementation differs from the text above, the implementation and `docs/api-contract.md` are
authoritative:

- Cron and DST: a time inside the spring-forward gap runs right after the gap (cronsim behaviour, as Debian cron);
  it is not skipped. A repeated autumn time runs once.
- `job_worker` has an extra column `running` (jobs in progress at the last beat) for the runners table.
- The audit export (CSV and JSON) gained the `context` column of `change_event`.
- `connector_instance.name` uniqueness is checked by the service, not by a functional index.
- Apply: objects are planned and applied one by one inside the batch transaction, each in a savepoint
  (`events.savepoint()` also rolls back staged history and outbox rows), so one failing object never loses the
  batch. A conflict or integrity error re-plans the object once against fresh data.
- Objects with conflicting fields (source of truth, incumbent) store no `payload_hash`, so they are planned again on
  every run and take a field over as soon as the incumbent goes.
- Fetch failure: received objects are applied before the run fails.
- `ExternalObject.scopes` (further partitions) and `ConnectorContext.check_dns_server()` were added to the SDK.
- Asset-ref validation of `config` is generic (framework), including `x-assetra-asset-types`.
- 409 problems carry a `code` extension where clients branch (`version_conflict`, `kind_unavailable`, `run_active`,
  `connector_disabled`, `partial_unsupported`, `test_unsupported`).
- History actions: `connector` / `run_requested` (manual, CLI and API runs), `connector_run` / `finished` and
  `cancelled`, `connector_link` / `marked_stale` and `stale_cleared`.
- `ConfigStatus.managed.connectors` lists the instance ids of the file; `GET /admin/config-status` is also open to
  `connectors:manage`.
- Disabling a module cancels its queued job runs and the queued runs of its connector kinds.
- `conn_dns`: a domain whose DNS lookup fails (SERVFAIL, timeout) is not reported at all in that run (only the
  `ScopeFailed`), so its link and relations are neither refreshed nor counted as missed.

## Compatibility with later phases

- **Notifications (spec 16)**: `notify` subscribes durably to `*`, evaluates rules and writes its own message outbox
  per channel (delivery log, retries); date thresholds (`notify_before_days`) and digests are module jobs with cron
  schedules. Nothing in 1.2 needs to change for that.
- **Webhooks and SIEM forwarding**: durable subscribers; payloads already carry no values.
- **Extensions (spec 18)**: extension jobs become schedule rows with `owner_kind = 'extension'` and a job whose
  function calls the extension host; extension event subscriptions become durable subscribers with ids
  `ext.<id>.<handler>` (the registries are in-memory maps that accept runtime additions); extension connectors
  implement the same kind interface over RPC because `ExternalObject` and the schemas are plain data.
- **More connectors (spec 14)**: Graph, vCenter and LDAP need secrets (client certificates via `format: pem`),
  owner resolution (writes to `owner_id` are already allowed by the merge rules) and paging, all within the SDK.

## Open product questions

| Question | Recommendation (default in this design) |
| --- | --- |
| Should field locks need a separate permission instead of `assets:write`? | No: a lock is an inventory decision with history; a separate `assets:lock` can be added later without breaking anything |
| Should `conn_tls` and `conn_dns` be enabled by default? | Yes: they do nothing until an instance exists, and enabling them shows the kinds in the UI |
| Should rejecting a proposal be able to ignore an object permanently? | Not in 1.2: rejection is remembered per reported data; a permanent ignore list follows if users ask for it |
