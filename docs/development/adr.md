# Decision records

Architecture decision records (ADRs) document the significant decisions behind Assetra: what was decided, in which
context and with which consequences. They are short, numbered and never rewritten once accepted; a later record
supersedes an earlier one instead. Read them before proposing a change in the same area, and add one when you make
a decision of that weight (see [Contributing](contributing.md#architecture-decision-records)).

| # | Decision | Status | Summary |
| --- | --- | --- | --- |
| [0001](../adr/0001-modular-monolith.md) | Modular monolith in one image | Accepted (2026-12-03) | One FastAPI process serves API, health endpoints and SPA; features are entry-point modules that contribute through a registry and are gated on their enabled flag |
| [0002](../adr/0002-hybrid-asset-model.md) | Hybrid asset model (fixed columns + validated JSON) | Accepted (2026-12-03) | Common fields as columns, type-specific attributes as JSON validated against type schemas with single inheritance; one search adapter for SQLite FTS5 and PostgreSQL |
| [0003](../adr/0003-sessions-and-tokens.md) | Server-side sessions for the SPA, hashed bearer tokens for clients | Accepted (2026-12-03) | HttpOnly SameSite=Lax session cookie with double-submit CSRF for the browser; `ast_` tokens stored as SHA-256, scoped and expiring, for API clients |
| [0004](../adr/0004-tamper-evident-history.md) | Hash-chained change history | Accepted (2026-12-03) | Every change appended to `change_event` in the same transaction, each row hashing its predecessor; verified by `assetra audit verify` |
| [0005](../adr/0005-licensing.md) | Licensing | Accepted (2026-12-03) | Assetra under AGPL-3.0-only; future extension SDKs under Apache-2.0; no redistribution of licensed standard texts |
| [0006](../adr/0006-content-security-policy.md) | Static Content Security Policy, inline styles allowed | Accepted (2026-12-04) | No inline scripts; `'unsafe-inline'` for styles only because PrimeNG injects runtime styles; separate policy for the Swagger UI page |
| [0007](../adr/0007-job-runner-and-outbox.md) | Database-backed job runner and durable event outbox | Accepted (2026-12-05) | Jobs queued in `job_run` and claimed with leases (`SKIP LOCKED` on PostgreSQL), cron schedules without a leader (cronsim), in-process runner or `assetra worker`; every domain event also written to an outbox in the same transaction and delivered at least once to durable subscribers |
| [0008](../adr/0008-connectors-and-reconciliation.md) | Connector framework and reconciliation engine | Accepted (2026-12-05) | Kinds from modules, instances as data with encrypted secrets; plan/apply runs with exact dry runs; external id links and ordered match rules; per-field `source_of_truth` and locks; propose mode for identity decisions; stale as a flag; connector relations with provenance |

The specification (`spec.md`, section 24) lists further product decisions for 1.0, such as Python with FastAPI,
PrimeNG, single tenancy and the search strategy.
