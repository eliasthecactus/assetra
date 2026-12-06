# Deployment with Docker

Assetra ships as one container image that contains the API server, the compiled Angular UI and the `assetra` CLI.
`DATABASE_URL` decides whether it uses SQLite in its data volume (standalone) or an external PostgreSQL database
(default for production). This page explains the image, both topologies, the two compose files in `deploy/` line by
line, the hardening options they use, secrets, scaling limits and how to build the image yourself.

## The image

The image is built by `deploy/Dockerfile` in three stages:

| Stage | Base | Does |
| --- | --- | --- |
| `spa` | `node:24-alpine` | `npm ci` and `npm run build` of `frontend/` |
| `build` | `python:3.13-slim-trixie` + uv | Installs the locked dependencies (`uv sync --frozen --no-dev`), then `assetra` and `assetra_modules` |
| runtime | `python:3.13-slim-trixie` | Virtual environment, the SPA, `postgresql-client` (for `pg_dump` / `pg_restore`) |

Runtime properties:

| Property | Value |
| --- | --- |
| User | `assetra`, UID/GID `10001` (non-root) |
| Entrypoint / default command | `assetra` / `serve --host 0.0.0.0 --port 8000` |
| Port | `8000` (plain HTTP) |
| Volume | `/data` (owned by UID 10001), also the working directory |
| Preset environment | `ASSETRA_STATIC_DIR=/app/static`, `ASSETRA_DATA_DIR=/data`, `DATABASE_URL=sqlite+aiosqlite:////data/assetra.db` |
| Health check | `GET http://127.0.0.1:8000/healthz` every 30 s (timeout 5 s, start period 30 s, 3 retries) |
| Label | `org.opencontainers.image.version` from the `VERSION` build argument (default `dev`) |

Because the entrypoint is `assetra`, every CLI command runs in the same image:
`docker compose exec assetra assetra --help` or `docker run --rm <image> --version`.

## Topologies

| Mode | Compose file | Containers | Use | Limits |
| --- | --- | --- | --- | --- |
| Standalone | `deploy/compose.sqlite.yaml` | `assetra` (SQLite in WAL mode in `/data`) | Labs, demos, small teams | One container, one worker process |
| Default | `deploy/compose.yaml` | `assetra` + `postgres:17` | Production | Several worker processes possible, see [Scaling limits](#scaling-limits) |

Both bind port 8000 to `127.0.0.1` only. A reverse proxy on the same host (or in the same Docker network) terminates
TLS, see [Reverse proxy and TLS](reverse-proxy.md).

## compose.yaml (Assetra and PostgreSQL)

```yaml
name: assetra

services:
  assetra:
    image: ghcr.io/eliasthecactus/assetra:1.2                  # (1)
    build:
      context: ..
      dockerfile: deploy/Dockerfile                     # (2)
    restart: unless-stopped
    environment:
      DATABASE_URL: postgresql+asyncpg://assetra@db/assetra   # (3)
      DATABASE_PASSWORD_FILE: /run/secrets/db_password        # (4)
      ASSETRA_SECRET_KEY_FILE: /run/secrets/secret_key        # (5)
      ASSETRA_BASE_URL: https://assetra.example.internal      # (6)
      # Proxy addresses whose X-Forwarded-* headers are trusted (comma separated IPs/CIDRs)
      ASSETRA_TRUSTED_PROXIES: 172.16.0.0/12                  # (7)
    ports: ["127.0.0.1:8000:8000"]                      # (8)
    volumes: ["assetra-data:/data"]                     # (9)
    secrets: [db_password, secret_key]
    read_only: true                                     # (10)
    tmpfs: ["/tmp"]
    cap_drop: [ALL]                                     # (11)
    security_opt: ["no-new-privileges:true"]
    depends_on:
      db: { condition: service_healthy }                # (12)

  db:
    image: postgres:17
    restart: unless-stopped
    environment:
      POSTGRES_USER: assetra
      POSTGRES_DB: assetra
      POSTGRES_PASSWORD_FILE: /run/secrets/db_password  # (13)
    volumes: ["pg-data:/var/lib/postgresql/data"]
    secrets: [db_password]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U assetra -d assetra"]
      interval: 5s
      timeout: 5s
      retries: 10

secrets:
  db_password: { file: ./secrets/db_password }          # (14)
  secret_key: { file: ./secrets/secret_key }

volumes:
  assetra-data:
  pg-data:
```

1. Name of the image. `:1.2` is the moving tag of the 1.2 release line; pin a full version such as `:1.2.0` (or a
   digest) in production. With `docker compose up --build` the image is built from your checkout and tagged with
   this name. If you use the published or your own registry image, change the name if needed and drop `--build`.
2. Build context is the repository root (`..` relative to `deploy/`), because the Dockerfile needs `frontend/` and
   `backend/`.
3. PostgreSQL via asyncpg. The URL has no password on purpose; it is injected from `DATABASE_PASSWORD`.
4. `DATABASE_PASSWORD_FILE` points at the Docker secret. Assetra reads the file at start and sets the password on
   the URL; it is never logged.
5. The secret key from a Docker secret. Without it, Assetra would generate a key under `/data`; with PostgreSQL you
   want the key under your control. See [Configuration](configuration.md#the-secret-key).
6. The public URL users open. `https` enables `Secure` cookies and HSTS. Change it.
7. Which peers may set `X-Forwarded-For` and `X-Forwarded-Proto`. `172.16.0.0/12` covers Docker's default bridge
   networks; narrow it to your proxy's address. See [Reverse proxy and TLS](reverse-proxy.md#trusted-proxies).
8. Published on the loopback interface only; the proxy connects to it.
9. The data volume. In this topology it holds no database, but it is the default location of
   `assetra backup` archives.
10. Read-only root filesystem with a writable `tmpfs` on `/tmp` (backup and restore stage files there). Only
    `/data` and `/tmp` are writable.
11. Drop all Linux capabilities and forbid privilege escalation. Assetra binds to port 8000 and needs none.
12. Start Assetra only after PostgreSQL answers `pg_isready`; Assetra runs migrations on start.
13. The official PostgreSQL image reads the same secret file to set the password of `POSTGRES_USER` on first
    initialisation.
14. Secrets are plain files next to the compose file. Create them with `openssl rand` (see
    [Quick start](../getting-started/quick-start.md#option-b-assetra-and-postgresql)) and keep them out of version
    control. Without Swarm, Compose bind-mounts the files with their host ownership and mode, and both containers
    run as non-root users (UID 10001 and the `postgres` user), so the files must be readable for them: protect the
    `secrets/` directory (`chmod 700`) rather than making the files `0600`.

!!! warning "Changing the database password later"
    `POSTGRES_PASSWORD_FILE` only takes effect when the PostgreSQL data directory is initialised. To change the
    password afterwards, run `ALTER USER assetra PASSWORD '...'` in the database, then update
    `secrets/db_password` and restart the `assetra` service.

## compose.sqlite.yaml (standalone)

```yaml
name: assetra-standalone

services:
  assetra:
    image: ghcr.io/eliasthecactus/assetra:1.2
    build:
      context: ..
      dockerfile: deploy/Dockerfile
    restart: unless-stopped
    environment:
      DATABASE_URL: sqlite+aiosqlite:////data/assetra.db   # (1)
      ASSETRA_BASE_URL: http://localhost:8000               # (2)
    ports: ["127.0.0.1:8000:8000"]
    volumes: ["assetra-data:/data"]                         # (3)
    read_only: true
    tmpfs: ["/tmp"]
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]

volumes:
  assetra-data:
```

1. Four slashes: `sqlite+aiosqlite:///` plus the absolute path `/data/assetra.db`. Assetra enables WAL mode, so
   `assetra.db-wal` and `assetra.db-shm` appear next to the file.
2. Change this to the URL users open once a proxy is in front.
3. Database, generated secret key and backups all live in this one volume.

No `ASSETRA_SECRET_KEY` is set, so the first start generates `/data/secret_key` (mode `0600`) and logs a warning.
Copy that file to a safe place outside the volume; a volume backup must not be the only copy of the key. Better
still, provide the key yourself as in the PostgreSQL file:

```yaml
    environment:
      ASSETRA_SECRET_KEY_FILE: /run/secrets/secret_key
    secrets: [secret_key]

secrets:
  secret_key: { file: ./secrets/secret_key }
```

## Configuration as code (`assetra.yaml`)

To declare auth sources, roles, org units, tags, types, modules and settings in a file, mount a directory with
`assetra.yaml` read-only and set `ASSETRA_CONFIG_FILE`. Client secrets referenced in the file come from Docker
secrets:

```yaml
services:
  assetra:
    environment:
      ASSETRA_CONFIG_FILE: /etc/assetra/assetra.yaml
    volumes:
      - assetra-data:/data
      - ./config:/etc/assetra:ro          # directory, not the single file
    secrets: [db_password, secret_key, entra_client_secret]

secrets:
  entra_client_secret: { file: ./secrets/entra_client_secret }   # ${file:/run/secrets/entra_client_secret}
```

The file is applied at every start after the migrations. By default an invalid file stops the start
(`ASSETRA_CONFIG_STRICT=false` starts without it). The read-only root filesystem is no obstacle: the file is only
read. Make the directory readable for UID 10001. Details, the schema and the CLI are in
[Configuration as code](../admin/configuration-as-code.md).

## Volumes and files

Contents of `ASSETRA_DATA_DIR` (`/data` in the image):

| Path | Present when | Notes |
| --- | --- | --- |
| `assetra.db`, `assetra.db-wal`, `assetra.db-shm` | SQLite | The database. Do not copy these files while Assetra runs; use `assetra backup` |
| `secret_key` | No `ASSETRA_SECRET_KEY(_FILE)` was given | Generated key, mode `0600`; never part of backups |
| `backups/` | After `assetra backup` without `--out` | `assetra-backup-<UTC timestamp>.tar.gz`, mode `0600` |
| `uploads/` | Reserved | Included in backups if it exists; 1.2 does not write uploaded files yet |

!!! tip "Bind mounts"
    Named volumes inherit the ownership of `/data` from the image. If you bind-mount a host directory instead, it
    must be writable by UID 10001: `sudo chown -R 10001:10001 /srv/assetra/data`.

## Secrets via `_FILE`

Two variables accept a `_FILE` variant that names a file to read the value from (Docker and Kubernetes secrets):

| Variable | File variant |
| --- | --- |
| `DATABASE_PASSWORD` | `DATABASE_PASSWORD_FILE` |
| `ASSETRA_SECRET_KEY` | `ASSETRA_SECRET_KEY_FILE` |

The file content is read at start with surrounding whitespace stripped. If both the variable and its `_FILE`
variant are set, the variable wins. No other variable has a `_FILE` variant.

## Scaling limits

| | SQLite | PostgreSQL |
| --- | --- | --- |
| Containers | One | One recommended in 1.x (see below) |
| Worker processes | One (`serve --workers` > 1 is refused) | `serve --workers N` |
| Write serialisation | In-process writer lock | Advisory locks (history chain, migrations) |

To run several worker processes with PostgreSQL, override the command:

```yaml
services:
  assetra:
    command: ["serve", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
```

Keep these per-process limits in mind before adding workers or replicas:

- **Rate limits and login throttling are in memory per process.** API rate limits, login backoff per IP and per
  username and the setup token throttle are not shared, so each process enforces them on its own. (The per-account
  lockout and the last used TOTP step stored on the user row are shared, so a TOTP code is single-use across all
  processes.)
- **Module state is cached per process.** Enabling or disabling a module through the admin UI updates the process
  that handled the request. Restart the service after module changes when you run several workers, and always after
  `assetra modules enable|disable` on the command line.
- **Type definitions** are reloaded automatically across processes (a generation counter in the database).
- **Migrations** take a PostgreSQL advisory lock, so several replicas starting at once do not run them twice.
- **`assetra.yaml`** is applied by every process at its start; an advisory lock serialises them, and the processes
  after the first find nothing left to change.
- **Background jobs** (since 1.2): every server process runs the job runner by default (`ASSETRA_JOBS_ENABLED`);
  on PostgreSQL several runners share the queue safely. For heavier connector work, set `ASSETRA_JOBS_ENABLED=false`
  on the web containers and run separate `assetra worker` containers. `assetra worker` needs PostgreSQL; with SQLite
  the server's own runner is the only one. See [Jobs and events](../admin/jobs.md) and
  [Command-line tool](cli.md#worker).

## Building the image yourself

From the repository root:

```bash
docker build -f deploy/Dockerfile --build-arg VERSION=1.2.0 -t registry.example.internal/assetra:1.2.0 .
```

The Dockerfile uses BuildKit features (`# syntax=docker/dockerfile:1.7`, cache mounts), which current Docker
versions enable by default. For both architectures:

```bash
docker buildx build -f deploy/Dockerfile --platform linux/amd64,linux/arm64 \
  --build-arg VERSION=1.2.0 -t registry.example.internal/assetra:1.2.0 --push .
```

Then set `image:` in the compose file to your tag and start without `--build`.

!!! note "Published images"
    The CI pipeline builds, scans (Trivy and an OWASP ZAP baseline scan), generates a CycloneDX SBOM and, for
    version tags (`v*`), pushes signed multi-architecture images to `ghcr.io/eliasthecactus/assetra` with tags
    `<version>`, `<major>.<minor>` and the commit SHA, and publishes a GitHub release with the SBOM attached. See
    [Security](../security/index.md#supply-chain) for verifying signatures and
    [Contributing](../development/contributing.md#cutting-a-release) for the release process.

## Running without Compose

```bash
docker volume create assetra-data
docker run -d --name assetra --restart unless-stopped \
  -p 127.0.0.1:8000:8000 -v assetra-data:/data \
  --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  -e ASSETRA_BASE_URL=http://localhost:8000 \
  registry.example.internal/assetra:1.2.0
docker logs assetra 2>&1 | grep -i "setup token"
```

Kubernetes manifests or a Helm chart are not part of 1.x. The same rules apply there: one pod with SQLite, mount the
secret key as a file and set `ASSETRA_SECRET_KEY_FILE`, use `/healthz` for liveness and `/readyz` for readiness.
