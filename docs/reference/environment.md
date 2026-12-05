# Environment variables

Complete list of the environment variables Assetra reads, with defaults and meaning. They configure the process;
everything else is stored in the database and managed in the admin UI or declared in `assetra.yaml` (see
[Configuration](../operations/configuration.md)).
Variables are read once at start, so changes need a restart. Unknown variables are ignored.

## Assetra

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite+aiosqlite:///./data/assetra.db` (image: `sqlite+aiosqlite:////data/assetra.db`) | SQLAlchemy URL of the database. SQLite: `sqlite+aiosqlite:////absolute/path.db` (four slashes for an absolute path). PostgreSQL: `postgresql+asyncpg://user@host:5432/dbname`. The parent directory of a SQLite file is created if needed |
| `DATABASE_PASSWORD` | unset | Database password, injected into `DATABASE_URL` so the URL itself can stay free of secrets. Never logged |
| `DATABASE_PASSWORD_FILE` | unset | File to read `DATABASE_PASSWORD` from (Docker/Kubernetes secrets). Ignored if `DATABASE_PASSWORD` is set |
| `ASSETRA_SECRET_KEY` | unset | Root secret for encryption at rest (TOTP secrets, OIDC client secrets, setup token, OIDC state). If unset, `<ASSETRA_DATA_DIR>/secret_key` is used and generated on first start. Use at least 32 random characters (`openssl rand -base64 48`). See [The secret key](../operations/configuration.md#the-secret-key) |
| `ASSETRA_SECRET_KEY_FILE` | unset | File to read `ASSETRA_SECRET_KEY` from. Ignored if `ASSETRA_SECRET_KEY` is set |
| `ASSETRA_BASE_URL` | `http://localhost:8000` | Public URL of the instance, without trailing slash. `https` turns on `Secure` cookies and HSTS. Default for the base URL setting in the database (used for the OIDC redirect URI and the setup link) |
| `ASSETRA_TRUSTED_PROXIES` | empty (trust nobody) | Comma-separated IPs and CIDRs whose `X-Forwarded-For` and `X-Forwarded-Proto` headers are honoured. An invalid entry stops the start. See [Trusted proxies](../operations/reverse-proxy.md#trusted-proxies) |
| `ASSETRA_DATA_DIR` | `./data` (image: `/data`) | Data directory: generated `secret_key`, default backup location `backups/`, `uploads/` |
| `ASSETRA_STATIC_DIR` | unset (image: `/app/static`) | Directory with the compiled SPA. If unset, only the API and health endpoints are served |
| `ASSETRA_LOG_LEVEL` | `INFO` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `ASSETRA_LOG_JSON` | `true` | `true`: one JSON object per line. `false`: plain text with the request ID in brackets |
| `ASSETRA_METRICS` | `false` | Serve Prometheus metrics at `/metrics` (unauthenticated; restrict access at the proxy) |
| `ASSETRA_SESSION_IDLE_MINUTES` | `60` | Default idle timeout of browser sessions. Overridden by the value saved in **Administration > Settings** |
| `ASSETRA_SESSION_ABSOLUTE_HOURS` | `12` | Default absolute lifetime of browser sessions. Overridden by the value saved in **Administration > Settings** |
| `ASSETRA_REAUTH_WINDOW_MINUTES` | `10` | How long a login or re-authentication allows sensitive actions (role changes, auth sources, purge, MFA reset) |
| `ASSETRA_MAX_IMPORT_BYTES` | `20971520` (20 MiB) | Maximum size of an import file. The request limit for `/api/v1/import` is this value plus 1 MiB |
| `ASSETRA_MIGRATE_ON_START` | `true` | Apply migrations (core, then enabled modules) when the server or a CLI command starts. With `false`, run `assetra migrate` yourself |
| `ASSETRA_CONFIG_FILE` | unset (feature off) | Path of an `assetra.yaml` that is applied at every start, after the migrations and before requests are served; also the default file of `assetra config validate` and `assetra config apply`. Empty counts as unset. See [Configuration as code](../admin/configuration-as-code.md) |
| `ASSETRA_CONFIG_STRICT` | `true` | `true`: a file that cannot be read, validated or applied stops the start. `false`: the error is logged and shown on the Settings page, and Assetra starts without applying the file |

Boolean values accept `true`/`false`, `1`/`0`, `yes`/`no`, `on`/`off` (case-insensitive). Integer values are plain
numbers in the stated unit.

Only `DATABASE_PASSWORD` and `ASSETRA_SECRET_KEY` have `_FILE` variants. Secrets in `assetra.yaml` are read with
`${file:/run/secrets/...}` instead (see [Interpolation](../admin/configuration-as-code.md#interpolation)).

## Set by the image

The Dockerfile sets these in addition to the Assetra defaults above. Override them only if you know why.

| Variable | Value | Purpose |
| --- | --- | --- |
| `ASSETRA_STATIC_DIR` | `/app/static` | Serve the bundled SPA |
| `ASSETRA_DATA_DIR` | `/data` | Data volume |
| `DATABASE_URL` | `sqlite+aiosqlite:////data/assetra.db` | Standalone default |
| `PATH` | `/app/.venv/bin:$PATH` | Makes `assetra` available |
| `PYTHONDONTWRITEBYTECODE` | `1` | No `.pyc` writes (read-only root filesystem) |
| `PYTHONUNBUFFERED` | `1` | Unbuffered stdout for logs |

## Development and tests only

| Variable | Used by | Meaning |
| --- | --- | --- |
| `ASSETRA_TEST_DB` | `pytest` | `sqlite` or `postgres` to run the database tests against one backend only; unset runs both (PostgreSQL only if Docker is available) |
| `E2E_PORT` | Playwright | Port of the backend started for the end-to-end tests (default `8000`) |
| `ASSETRA_E2E_DIR` | Playwright | Working directory of an end-to-end run (set automatically) |

See [Testing](../development/testing.md).
