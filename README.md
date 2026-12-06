# Assetra

> [!WARNING]
> **In active development.** Assetra is not production-ready yet: APIs, the data model and migrations may still
> change without notice. Use it for testing and evaluation only.

> [!NOTE]
> **AI-assisted development.** AI coding tools were used heavily to write the code, tests and documentation of this
> project. Everything is reviewed and tested, but read the code with that in mind, especially before relying on it
> for security decisions.

Self-hosted, modular asset inventory and CMDB for IT and security teams. Assetra knows every asset (devices,
servers, VMs, domains, certificates, applications, APIs, IPs, information assets), how they depend on each other,
who owns them and how critical they are. See [`spec.md`](spec.md) for the full specification and
[`docs/api-contract.md`](docs/api-contract.md) for the REST API.

**Documentation:** https://eliasthecactus.github.io/assetra/

Version 1.0 contains: core asset engine (built-in and custom types, attributes, relations, tags, lifecycle,
ownership), tamper-evident history and audit log, local bootstrap admin with TOTP, OIDC (Entra ID, Authentik,
Keycloak), API tokens, RBAC with scopes, REST API with OpenAPI, CSV/JSON import and export, the Angular UI (generic
list/detail/forms, search, type designer, import wizard, admin) and ISMS basics (CIA protection requirements with
inheritance, owner, criticality). 1.1 adds configuration as code (`assetra.yaml`). 1.2 adds a job runner, connectors
with a reconciliation engine (source of truth per field, field locks, review queue, stale detection) and the first
connectors: TLS certificates and DNS/RDAP. See the [changelog](CHANGELOG.md).

## Run it

**Standalone (SQLite, one container)** for labs and small teams:

```sh
cd deploy
docker compose -f compose.sqlite.yaml up -d --build
docker compose -f compose.sqlite.yaml logs assetra | grep -i "setup token"
```

**Production (app + PostgreSQL)**:

```sh
cd deploy
mkdir -p secrets
openssl rand -base64 48 > secrets/secret_key    # back up separately from database backups
openssl rand -base64 32 > secrets/db_password
# edit ASSETRA_BASE_URL and ASSETRA_TRUSTED_PROXIES in compose.yaml
docker compose up -d --build
docker compose logs assetra | grep -i "setup token"
```

Open `ASSETRA_BASE_URL/setup`, enter the setup token from the log, create the local admin (password + mandatory
TOTP), then configure the base URL, modules and your first OIDC source. The setup endpoint locks itself afterwards.
Put a TLS-terminating reverse proxy in front; Assetra speaks plain HTTP and trusts `X-Forwarded-For` /
`X-Forwarded-Proto` only from `ASSETRA_TRUSTED_PROXIES` (IPs or CIDRs). Do not expose it directly to the internet.

## Configuration

Everything except the following lives in the database and the admin UI.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/assetra.db` | `sqlite+aiosqlite:////data/assetra.db` or `postgresql+asyncpg://user@host/db` |
| `DATABASE_PASSWORD` / `_FILE` | – | Injected into `DATABASE_URL` |
| `ASSETRA_SECRET_KEY` / `_FILE` | generated into `<data dir>/secret_key` | Encrypts stored secrets (TOTP seeds, OIDC client secrets). Losing it makes them unreadable |
| `ASSETRA_BASE_URL` | `http://localhost:8000` | Public URL; `https` enables Secure cookies and HSTS |
| `ASSETRA_TRUSTED_PROXIES` | – | Comma-separated IPs/CIDRs whose forwarded headers are trusted |
| `ASSETRA_DATA_DIR` | `./data` (`/data` in the image) | SQLite file, generated key, backups |
| `ASSETRA_STATIC_DIR` | – (`/app/static` in the image) | Compiled SPA |
| `ASSETRA_SESSION_IDLE_MINUTES` / `ASSETRA_SESSION_ABSOLUTE_HOURS` | 60 / 12 | Session lifetime defaults |
| `ASSETRA_REAUTH_WINDOW_MINUTES` | 10 | How long a re-authentication stays valid for sensitive actions |
| `ASSETRA_MAX_IMPORT_BYTES` | 20 MiB | Import size limit |
| `ASSETRA_CONFIG_FILE` | – | Optional `assetra.yaml` applied at every start (configuration as code) |
| `ASSETRA_CONFIG_STRICT` | `true` | Refuse to start when `assetra.yaml` is invalid; `false` logs the error and starts anyway |
| `ASSETRA_JOBS_ENABLED` | `true` | Run the job runner (schedules, connector runs) in the server process; `false` when separate `assetra worker` processes do it |
| `ASSETRA_TIMEZONE` | `UTC` | Time zone for job schedules and new connector instances, e.g. `Europe/Zurich` |
| `ASSETRA_OUTBOUND_DENY_CIDRS` | – | Extra networks connectors must never reach, on top of the built-in blocks |
| `ASSETRA_METRICS` | `false` | Expose Prometheus metrics at `/metrics` |
| `ASSETRA_LOG_LEVEL` / `ASSETRA_LOG_JSON` | `INFO` / `true` | JSON logs to stdout with request IDs |
| `ASSETRA_MIGRATE_ON_START` | `true` | Run migrations (core, then enabled modules) at start |

Health: `GET /healthz` (alive), `GET /readyz` (database reachable and migrations current).

## CLI

`assetra` is available inside the container (`docker compose exec assetra assetra --help`). State-changing commands
are recorded in the history with source `cli`.

| Command | Purpose |
| --- | --- |
| `serve [--host 127.0.0.1] [--port 8000] [--reload] [--workers N]` | Web server (the image runs `serve --host 0.0.0.0 --port 8000`; `--workers` > 1 needs PostgreSQL) |
| `migrate` | Apply migrations: core, then enabled modules |
| `setup-token [--rotate]` | Print the setup token while the setup admin is not enrolled |
| `create-break-glass --username U --display-name N [--email E] [--password-stdin]` | Local administrator flagged break-glass; prompts for the password, prints the TOTP enrolment |
| `reset-mfa <username>` | New TOTP secret for a local account (ends its sessions) |
| `modules list` / `modules enable <id>` / `modules disable <id>` | Module state; enabling runs the module's migrations |
| `export --format csv\|json [--type T] [--filter EXPR] [--q TEXT] [--out FILE]` | Asset export (stdout by default) |
| `audit verify` | Verify the history hash chain (exit code 2 on tampering) |
| `backup [--out FILE\|DIR]` | Archive with database (SQLite online backup or `pg_dump`), uploaded files and the key fingerprint; default `<data dir>/backups/` |
| `restore <archive> [--yes] [--ignore-key-mismatch]` | Replace database and files with a backup; stop the server first |
| `rotate-key --new-key-file FILE` | Re-encrypt TOTP seeds, OIDC client secrets and connector secrets under a new `ASSETRA_SECRET_KEY` |
| `config validate\|apply [--dry-run]\|export` | Configuration as code (`assetra.yaml`) |
| `worker [--concurrency N]` | Job runner without the web server (PostgreSQL; set `ASSETRA_JOBS_ENABLED=false` on the servers) |
| `jobs list\|runs\|run\|retry\|cancel` | Inspect and run background jobs |
| `events deliveries\|retry` | Durable event deliveries |
| `connectors list\|test\|run [--dry-run]` | Connector instances |
| `openapi --out FILE` | Write the OpenAPI document (no database needed; used by `npm run api:generate` and CI) |

Backups never contain the secret key; store it separately. `restore` refuses an archive made with another key unless
`--ignore-key-mismatch` is given (TOTP seeds and client secrets are then unreadable). After `rotate-key`, set the new
key in `ASSETRA_SECRET_KEY(_FILE)` and restart (a generated `<data dir>/secret_key` is updated in place).

## Development

```sh
# backend (Python 3.13, uv)
cd backend
uv sync
uv run assetra serve --reload          # http://localhost:8000, API docs at /api/v1/docs
uv run pytest                          # SQLite + PostgreSQL (Testcontainers, needs Docker)
ASSETRA_TEST_DB=sqlite uv run pytest   # SQLite only
uv run ruff check . && uv run mypy assetra assetra_modules

# frontend (Angular + PrimeNG)
cd frontend
npm ci
npm start                              # http://localhost:4200, proxies /api to :8000
npm run api:generate                   # regenerate the API client from the backend's OpenAPI
npm test && npm run lint
npx playwright test                    # e2e against a fresh backend
```

Repository layout:

```text
backend/assetra/          core (assets, types, relations, history, auth, rbac, events, search), api, cli
backend/assetra_modules/  first-party modules: assets_it, assets_net, assets_web, assets_apps, assets_cloud, isms
frontend/src/app/         core, ui, schema-ui, features
deploy/                   Dockerfile, compose.yaml (PostgreSQL), compose.sqlite.yaml (standalone)
docs/                     API contract, architecture decisions (adr/)
```

## Licence

AGPL-3.0-only, see [LICENSE](LICENSE). Security issues: see [SECURITY.md](SECURITY.md).
