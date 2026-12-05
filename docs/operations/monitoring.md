# Monitoring and logs

Assetra exposes two health endpoints for orchestrators and load balancers, optional Prometheus metrics, and writes
structured JSON logs to stdout with a request ID on every line. The audit log in the database is hash-chained, and
`assetra audit verify` checks that nobody has altered it. This page describes each of these and suggests what to
alert on.

## Health endpoints

Both endpoints are unauthenticated, live outside `/api/v1` and are logged at `DEBUG` level only.

| Endpoint | Meaning | Responses |
| --- | --- | --- |
| `GET /healthz` | The process is up and serving HTTP | `200 {"status":"ok"}` |
| `GET /readyz` | The database answers and no migrations are pending | `200 {"status":"ready"}` |
| | Start-up not finished | `503 {"status":"starting"}` |
| | Database query or migration check failed (details in the log) | `503 {"status":"database unavailable"}` |
| | Core or an enabled module has unapplied migrations | `503 {"status":"migrations pending","branches":[...]}` |

Use `/healthz` for liveness (the image's `HEALTHCHECK` does) and `/readyz` for readiness or load balancer checks.
`/readyz` runs a query and a migration check on every call, so poll it every few seconds rather than continuously.

```bash
curl -fsS http://127.0.0.1:8000/readyz
```

## Prometheus metrics

Metrics are off by default. Enable them with:

```yaml
environment:
  ASSETRA_METRICS: "true"
```

`GET /metrics` then returns the Prometheus text format. It has **no authentication**: keep it reachable only from
your monitoring network and block it at the reverse proxy (see
[Reverse proxy and TLS](reverse-proxy.md#proxy-configurations)).

| Metric | Type | Labels |
| --- | --- | --- |
| `assetra_info` | gauge (always 1) | `version` |
| `assetra_process_start_time_seconds` | gauge | |
| `assetra_http_requests_in_flight` | gauge | |
| `assetra_http_requests_total` | counter | `method`, `route`, `status` |
| `assetra_http_request_duration_seconds` | histogram (5 ms to 10 s buckets) | `method`, `route` |

`route` is the route template (`/api/v1/assets/{asset_id}`), not the concrete path, so cardinality stays bounded.
Requests served by the SPA fallback are labelled `spa`, requests that matched no route `unmatched`.

Values are kept in memory per process. With `serve --workers N` each scrape reaches one worker only, so the numbers
are per process and reset on restart.

Example scrape configuration for a Prometheus container in the same Docker network:

```yaml
scrape_configs:
  - job_name: assetra
    metrics_path: /metrics
    static_configs:
      - targets: ["assetra:8000"]
```

## Logs

Assetra logs to stdout; collect them with your container log driver (`docker compose logs`, journald, Loki, a SIEM
agent). CLI commands write their logs to stderr and their results to stdout.

### Format

With `ASSETRA_LOG_JSON=true` (default) every line is one JSON object:

```json
{"ts": "2026-12-04T16:35:07.929983+00:00", "level": "info", "logger": "assetra.access", "msg": "GET /api/v1/setup/status 200 22.7ms", "request_id": "abc-123", "http": {"method": "GET", "path": "/api/v1/setup/status", "status": 200, "duration_ms": 22.7, "client_ip": "127.0.0.1"}}
```

| Field | Content |
| --- | --- |
| `ts` | Timestamp, ISO 8601 UTC |
| `level` | `debug`, `info`, `warning`, `error`, `critical` |
| `logger` | Source, e.g. `assetra.access`, `assetra.core.migrate`, `uvicorn.error` |
| `msg` | Message |
| `request_id` | Present for everything logged while handling a request |
| `http` | Access log lines only: `method`, `path` (without query string), `status`, `duration_ms`, `client_ip` |
| `exc` | Stack trace, if an exception is logged |

With `ASSETRA_LOG_JSON=false` lines are plain text, convenient during development:

```text
2026-12-04 17:35:07,929 INFO [abc-123] assetra.access: GET /api/v1/setup/status 200 22.7ms
```

`ASSETRA_LOG_LEVEL` sets the level (default `INFO`). The access log writes one line per request at `INFO`
(health and metrics requests at `DEBUG`); Uvicorn's own access log is turned off. The path in the access log never
contains the query string, because OIDC callbacks carry authorization codes there.

The warning about a generated secret key is printed before logging is configured and therefore appears as plain
text even in JSON mode.

### Request IDs

Every response carries an `X-Request-ID` header. If the client or the proxy sends an `X-Request-ID` that matches
`^[A-Za-z0-9._:-]{1,128}$`, Assetra uses it; otherwise it generates a 32-character hex ID. Ask users to include
the request ID from the browser's developer tools when they report an error, then:

```bash
docker compose logs assetra | grep '"request_id": "5f78384773e046a2a49dd04675ab6599"'
```

## Audit log integrity

Every change and every authentication event is written to the history (`change_event`) in the same transaction as
the change. Each row stores the hash of the previous row, so deleting or editing a row breaks the chain. Verify it
regularly:

```bash
docker compose exec assetra assetra audit verify
```

| Exit code | Output |
| --- | --- |
| `0` | `OK: <n> events, hash chain intact`, then `head: event <id> at <time>, hash <hash>` |
| `2` | `FAILED at event <id>: <problem> (<n> events verified before it)`, then the head line |
| `1` | Any other error (for example, the database is unreachable) |

`<problem>` is either `prev_hash does not match previous event` (a row was removed or reordered) or
`hash does not match event content` (a row was modified). The same check is available to users with
`audit:export` at `GET /api/v1/admin/audit/verify`.

The chain detects edits, insertions and deletions before its head, the newest verified event (`last_id`,
`last_hash` and `last_at` in the API response). It cannot detect that the newest events were deleted, because the
shorter chain is still valid, and someone with full database access could rewrite the whole chain. Both need an
external anchor: keep the head of every scheduled verification, or regular exports, on a system the database
administrators cannot change, and check that the previous head is still in the chain with the same hash.

!!! note "No SIEM forwarding in 1.0"
    Forwarding events via syslog or webhooks is planned for a later phase. Until then, pull events with a service
    account token that has `audit:read`: `GET /api/v1/admin/audit?from=<ISO 8601>` (newest first, paginated) or
    `GET /api/v1/admin/audit/export?format=json&from=...` (needs `audit:export`). See [Audit log](../admin/audit-log.md).

## What to alert on

| Signal | Source | Why |
| --- | --- | --- |
| `/readyz` not 200 for more than a minute | Probe | Database down or migrations pending |
| Rate of 5xx responses | `assetra_http_requests_total{status=~"5.."}` or access log | Server errors |
| Rate of 429 responses | Metrics or access log | Clients hitting rate limits, or a login attack |
| `assetra audit verify` exit code not 0 | Scheduled job | Tampering or corruption |
| `break_glass_login`, `mfa_reset`, `secret_key_rotated`, `backup_restored` events | Audit API | High-severity actions that should be expected |
| Repeated `login_failed` events | Audit API | Password guessing |
| Container restarts | Docker / orchestrator | Crash loop, e.g. a failing migration |
