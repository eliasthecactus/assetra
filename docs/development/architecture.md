# Architecture

Assetra is a modular monolith: one backend process and one image, with strict boundaries inside. The core owns the
asset engine, types, relations, history, authentication, authorisation and the HTTP layer; features beyond the core
are modules discovered through Python entry points that contribute through a registry. This page walks through the
runtime, a request from the proxy to the database, the layers of the code, and the cross-cutting pieces: event bus,
history, type registry and search adapter. The reasoning behind the big decisions is in the
[decision records](adr.md).

## Runtime

```mermaid
flowchart LR
    subgraph container["assetra container (one process, or N Uvicorn workers on PostgreSQL)"]
        MW[ASGI middleware] --> R["Core routers<br/>/api/v1/..."]
        MW --> MR[Module routers<br/>gated on enabled flag]
        MW --> H["/healthz, /readyz, /metrics"]
        MW --> SPA[SPA static files]
        R --> SVC[Services]
        MR --> SVC
        SVC --> DB[(SQLite or PostgreSQL)]
        SVC --> BUS[Event bus]
    end
    CLI[assetra CLI] --> SVC
```

- `assetra.api.app.create_app()` builds the FastAPI application: middleware, core routers under `/api/v1`, the
  routers of **every installed** module (each behind a dependency that answers `404` while the module is disabled),
  health endpoints and, if `ASSETRA_STATIC_DIR` is set, the SPA with an `index.html` fallback.
- `start_runtime()` runs at application start (and in most CLI commands): migrate core, load module state, migrate
  enabled modules, sync type definitions, seed built-in roles, issue the setup token if needed, and subscribe module
  event handlers. The resulting `Runtime` (settings, database, module manager) is available to requests through
  `request.app.state.runtime` and to background code through `assetra.core.runtime.get_runtime()`.
- The CLI uses the same runtime, so a CLI write goes through the same services, history and events as an API write.

There is no broker or cache. Everything that needs coordination between processes lives in the database (advisory
locks on PostgreSQL, a generation counter for the type registry, and since 1.2 the job queue and the event outbox,
see [ADR 0007](../adr/0007-job-runner-and-outbox.md)).

## Request flow

```mermaid
sequenceDiagram
    participant C as Client
    participant P as Reverse proxy
    participant M as Middleware
    participant D as Dependencies
    participant S as Service
    participant DB as Database
    participant B as Event bus
    C->>P: HTTPS request
    P->>M: HTTP + X-Forwarded-For/Proto
    M->>M: ProxyHeaders, RequestContext (request ID, access log, metrics),<br/>SecurityHeaders, RateLimit, BodyLimit
    M->>D: route matched
    D->>DB: resolve caller (session cookie + CSRF, or bearer token)
    D->>D: require(permission), module gate
    D->>S: AuthContext + session
    S->>DB: validate, scope check, write row, append history (same transaction)
    S->>DB: commit
    S->>B: publish staged domain events
    S-->>C: JSON response (RFC 9457 problem details on errors)
```

Middleware is plain ASGI (no `BaseHTTPMiddleware`), so request and response bodies are streamed, never buffered.
The order, outermost first, is ProxyHeaders, RequestContext, SecurityHeaders, RateLimit, BodyLimit
(`assetra/api/middleware.py`).

Writes use a `WriteSession`. On SQLite, write sessions are serialised by an in-process lock, so read-then-write
transactions never hit a busy snapshot and the history chain stays linear. On PostgreSQL, the history chain is
serialised with a transaction-scoped advisory lock instead.

## Layers

| Layer | Package | Responsibility |
| --- | --- | --- |
| HTTP | `assetra.api` | App factory, middleware, routers, Pydantic schemas, dependencies (`Session`, `WriteSession`, `CurrentUser`, `require(...)`), idempotency keys |
| Services | `assetra.core.assets`, `assetra.core.types`, `assetra.core.auth`, `assetra.core.module_admin` | Business rules. Every asset write goes through `assetra.core.assets.service` so validation, scopes, history, events, attribute sources and search text apply equally to UI, API, import, bulk and CLI |
| Queries | `assetra.core.assets.query`, `.filters`, `.search` | List queries with simple filters, the filter expression language, free text, scopes, sorting and keyset cursors |
| Authorisation | `assetra.core.rbac` | Permission catalogue, built-in roles, scopes, `AuthContext`; scopes become SQL predicates |
| Persistence | `assetra.core.db`, `assetra.core.models`, `assetra.core.migrate` | Engine and sessions, ORM models with portable column types, Alembic branches |
| Cross-cutting | `assetra.core.history`, `.events`, `.crypto`, `.outbound`, `.logging` | Audit chain, event bus, encryption at rest, SSRF guard, JSON logs |
| Modules | `assetra_modules.*` | Types, relation types, permissions, routers, migrations, validators, UI manifest |

Rules that keep the layers apart:

- Routers do not touch the database directly for asset writes; they call services.
- The core never imports a module. Modules do not import each other; they communicate through domain events and
  declared dependencies.
- Services stage events and history in the caller's transaction; the caller commits through
  `assetra.core.events.commit` (or `assetra.api.idempotency.finish`), which publishes the events after the commit.

## Module system

```mermaid
flowchart TB
    EP["entry point group assetra.modules<br/>(backend/pyproject.toml)"] --> MM[ModuleManager.discover]
    MM --> REG[Registry per module]
    REG --> T[asset_types / relation_types YAML]
    REG --> PERM[add_permissions]
    REG --> RT[router + prefix]
    REG --> MIG[migrations directory]
    REG --> SUB[subscribe to events]
    REG --> VAL[validators]
    REG --> UI[ui manifest]
```

A module is a class with `id`, `version`, `name`, `depends_on` and `default_enabled`, and a `register(r)` method.
`ModuleManager` discovers modules through the `assetra.modules` entry point group, orders them by dependencies and
keeps their enabled state in the `module_state` table (seeded from `default_enabled` on first start). Enabling a
module checks dependencies, runs its migrations and syncs its types; disabling keeps all data. The enabled state is
cached in memory per process. Details: [Writing a module](../module-development.md) and
[ADR 0001](../adr/0001-modular-monolith.md).

## Event bus

`assetra.core.events` is an in-process publish/subscribe bus.

- Services call `events.stage(session, DomainEvent(...))`. Event names look like `asset.created`,
  `relation.removed`, `module.enabled` or `auth.login`.
- `events.commit(session)` commits the transaction and only then publishes the staged events, so subscribers never
  see changes that were rolled back.
- Subscribers register with a name or glob pattern (`asset.*`, `*`) through `Registry.subscribe`. Handlers of all
  installed modules are subscribed once at start and skipped while their module is disabled.
- A failing handler is logged and does not affect the request or other handlers.

The bus is the extension point for later features (notifications, webhooks, connectors). The first-party modules of
1.0 do not subscribe to events yet.

## History

`assetra.core.history.record()` appends a `ChangeEvent` row in the caller's transaction for every change and every
authentication event. Each row holds the actor, source (`ui`, `api`, `cli`, `system`), action, severity, a diff
(`{"field": {"old": ..., "new": ...}}`), an optional reason, the API token ID if any, `prev_hash` and `hash`.

```text
hash = sha256(prev_hash || canonical_json(entity_type, entity_id, asset_id, actor_id, actor_name,
                                          source, action, severity, diff, reason, token_id, at))
```

The first row chains to 64 zeros. `verify_chain()` walks the table in ID order and reports the first row whose
`prev_hash` or `hash` does not match. History is not fed by the event bus: it is written directly, in the same
transaction, so a committed change always has its history row. See
[ADR 0004](../adr/0004-tamper-evident-history.md).

## Type registry

Asset types are data, not code ([ADR 0002](../adr/0002-hybrid-asset-model.md)). The `asset` table has fixed columns
for what every asset has (type, name, status, owner, org unit, location, criticality, version, timestamps) and an
`attributes` JSON column (JSONB on PostgreSQL) validated against the type's field definitions.

- Definitions come from YAML files (built-in types in `assetra/core/types/builtin/`, module types in each module)
  and from the type designer (custom types and custom fields on module types).
- `sync_definitions()` upserts the YAML definitions of the core and enabled modules at start and when a module is
  enabled. Types of disabled modules stay in the database, marked as disabled, and their assets are kept.
- `TypeRegistry` is an in-memory cache of all type and relation type definitions with resolved inheritance. Every
  change bumps the `types.generation` setting in the same transaction; readers compare generations and reload, so
  several processes stay consistent without a message bus.
- Field validation and import coercion live in `assetra.core.types.fields`.

## Search adapter

Free-text search runs over `asset.name` plus a denormalised `asset.search_text` (built by the asset service,
without confidential values) behind one adapter in `assetra.core.assets.search`:

| Backend | Implementation |
| --- | --- |
| SQLite | FTS5 table `asset_fts`, kept in sync by triggers created in the core migration |
| PostgreSQL | GIN index on `to_tsvector('simple', ...)` of the same text |

Both tokenise on non-alphanumeric characters and treat every query token as a prefix (at most 16 tokens), so results
agree between standalone and production deployments. Scope predicates are applied to search results like to every
other query.

## Frontend

The Angular SPA (`frontend/src/app/`) is compiled at image build time and served by the backend as static files.

| Folder | Content |
| --- | --- |
| `api/` | Typed services and models for the REST API (`/api/v1`) |
| `core/` | Session and auth guards, re-authentication, HTTP interceptors for problem details, i18n, catalogue of types and modules. The CSRF header is sent by Angular's built-in XSRF support (`withXsrfConfiguration`) |
| `ui/` | Shell, navigation, theme (PrimeNG Aura-based preset), shared components |
| `schema-ui/` | Generic forms and value renderers driven by the type definitions |
| `features/` | Pages: setup, login, assets, types, import, admin, ISMS, profile |

The SPA authenticates with the session cookie only and never stores tokens. Module pages and asset tabs appear
according to the UI manifests in `/api/v1/meta/modules`.
