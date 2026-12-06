# Jobs and events

Since 1.2, Assetra runs background work through a job runner: scheduled jobs (for example the daily clean-up
`core.retention`), connector runs and the durable delivery of domain events to module subscribers. The page
**Administration > Jobs** shows it; reading needs `admin.jobs:read`, changes need `admin.jobs:manage`.

## Where jobs run

- **Standalone (SQLite)**: the server process runs the runner itself (`ASSETRA_JOBS_ENABLED=true`, the default).
- **PostgreSQL**: the same works with several server processes; each runs a runner and they share the queue safely.
  For heavier connector work, set `ASSETRA_JOBS_ENABLED=false` on the web containers and run `assetra worker`
  containers instead (see [Command-line tool](../operations/cli.md#worker)).

An idle runner checks for due work every `ASSETRA_JOBS_POLL_SECONDS` (5 s) with a cheap read and logs nothing. Work
queued by the same process starts at once. The **Runners** tab lists the processes with their last heartbeat.

## Schedules

Jobs with a default schedule get a schedule row at start. An administrator can change the cron expression, the time
zone or disable it; the change is kept across upgrades (**Reset** restores the default). Cron uses five fields
(minute, hour, day of month, month, day of week) or `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly`, evaluated
in the schedule's time zone (default `ASSETRA_TIMEZONE`). On a daylight saving switch, a time that does not exist
(02.30 Uhr in spring) runs right after the gap, a repeated time runs once. After downtime a schedule runs once, not
once per missed tick. Connector schedules are changed on the connector.

## Runs

Every run shows its trigger (schedule, manual, retry, event, CLI), attempts, duration, result or error. A failed
attempt is retried with backoff up to the job's maximum attempts; **Retry** queues a failed or cancelled run again,
**Cancel** stops a queued run at once and asks a running one to stop. A run whose process died is taken over after
the lease (`ASSETRA_JOBS_LEASE_SECONDS`) expires. Finished runs are deleted after `ASSETRA_JOBS_RETENTION_DAYS`.

## Durable events

Modules can subscribe to domain events durably (for example `conn_dns.new-domain`, which checks a domain as soon as
a person creates it). Such events are stored with the change in the same transaction and delivered at least once,
with retries (10 s doubling up to 1 h). After the subscriber's maximum attempts a delivery is **dead**; the
**Events** tab lists deliveries and lets you retry a dead one after fixing the cause. Delivered events are deleted
after `ASSETRA_EVENTS_RETENTION_DAYS`.

Every trigger, retry, cancel, schedule change and delivery retry is recorded in the audit log.
