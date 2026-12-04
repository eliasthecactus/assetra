# ADR 0001: Modular monolith in one image

Status: accepted (2026-12-03)

## Context
Assetra must be simple to run (one container for labs, app + PostgreSQL in production) while features stay
independently enabled, tested and removable.

## Decision
One backend process (FastAPI on Uvicorn) serves the REST API, health endpoints and the compiled Angular SPA.
Features beyond the core are modules discovered through the `assetra.modules` Python entry point group. A module
contributes through `Registry` (types, relation types, permissions, routers, migrations, event subscribers,
validators, UI manifest). All module routers are mounted at start and gated on the enabled flag, so disabled
modules answer 404 without a restart. The core never imports a module; modules talk through domain events.

## Consequences
- No broker, no Redis, no search cluster. Event bus and (later) job runner are in-process.
- Scaling to several replicas requires PostgreSQL and a single job leader (advisory lock), planned for the
  job-runner phase.
- Module isolation is enforced by tests: the app must start and pass core tests with every optional module disabled.
