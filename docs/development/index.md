# Development

This section is for people who work on Assetra itself: the backend (Python 3.13, FastAPI, SQLAlchemy, Alembic),
the frontend (Angular with PrimeNG) and the first-party modules. It explains how the code is organised, how to run
it locally, how it is tested and how changes are proposed. If you want to add asset types or features as a module,
read [Writing a module](../module-development.md) as well.

| Page | Read it when you want to |
| --- | --- |
| [Architecture](architecture.md) | Understand the modular monolith, the request flow, layers, events, history, type registry and search |
| [Local setup](local-setup.md) | Run the backend and the frontend on your machine |
| [Testing](testing.md) | Run and write backend, frontend and end-to-end tests, and know what CI checks (including the OWASP ZAP scan) |
| [Writing a module](../module-development.md) | Add types, relations, permissions, routes or migrations as a module |
| [Contributing](contributing.md) | Prepare a pull request: commits, linters, API contract, ADRs, security reports; cut a release |
| [Decision records](adr.md) | Know why things are the way they are |

## Repository layout

```text
backend/
  assetra/            core: api/ (app, middleware, routers), core/ (assets, types, auth, rbac, history,
                      events, crypto, migrations, modules), cli/
  assetra_modules/    first-party modules: assets_it, assets_net, assets_web, assets_apps, assets_cloud, isms
  tests/              core and API tests (tests/core runs with every optional module disabled)
frontend/
  src/app/            api/ (typed API services), core/, ui/, schema-ui/, features/
  e2e/                Playwright end-to-end tests
  openapi.json        snapshot of the backend's OpenAPI document (contract check in CI)
deploy/               Dockerfile, compose.yaml (PostgreSQL), compose.sqlite.yaml (standalone)
docs/                 this documentation, the API contract, ADRs
spec.md               the full specification, including later phases
```

## Tech stack at a glance

| Layer | Choice |
| --- | --- |
| Backend | Python 3.13, FastAPI on Uvicorn, Pydantic v2, SQLAlchemy 2 (async), Alembic |
| Databases | SQLite (aiosqlite, WAL) and PostgreSQL (asyncpg); every database test runs on both |
| Auth | argon2-cffi, pyotp, Authlib/joserfc for OIDC, cryptography (AES-GCM) |
| Frontend | Angular 21 (standalone components, signals), PrimeNG 21, Cytoscape.js |
| Tooling | uv, ruff, mypy, pytest, Testcontainers; npm, ESLint, Prettier, Vitest, Playwright |

## Licence

Assetra is licensed under AGPL-3.0-only (see `LICENSE` and [ADR 0005](../adr/0005-licensing.md)).
