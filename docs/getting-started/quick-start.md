# Quick start

This page gets an Assetra instance running in about five minutes. Pick the standalone variant (one container with
SQLite) to try Assetra on a laptop or in a lab, or the PostgreSQL variant for anything you want to keep. Both use the
Docker Compose files in `deploy/`. At the end you open `/setup` with a one-time setup token from the log and create
the first administrator. If you only want to look at the code or the API, you can also run Assetra from source.

!!! warning "In active development"
    Assetra 1.2 is not production-ready yet: APIs, the data model and migrations may still change. Use it for
    testing and evaluation.

## Prerequisites

- Docker with the Compose plugin (`docker compose version`)
- A clone of the repository:

```bash
git clone https://github.com/eliasthecactus/assetra.git
cd assetra/deploy
```

!!! note "Building the image"
    The compose files reference `ghcr.io/eliasthecactus/assetra:1.2`, the image CI publishes for release tags, and
    contain a `build` section that points at `deploy/Dockerfile`. The commands below use `--build`, which builds the
    image locally from your checkout; the first build takes a few minutes (it compiles the Angular SPA and installs
    the Python dependencies). To use the published image instead, run `docker compose pull` and leave out `--build`.
    See [Deployment with Docker](../operations/deployment.md#building-the-image-yourself) for details.

## Option A: standalone (SQLite)

One container, the database is a SQLite file in the `assetra-data` volume. Good for labs, demos and small teams;
limited to one replica.

```bash
docker compose -f compose.sqlite.yaml up -d --build
docker compose -f compose.sqlite.yaml logs assetra | grep -i "setup token"
```

The log line looks like this:

```text
Assetra setup is not complete. Open http://localhost:8000/setup and use this one-time setup token: ast_setup_...
```

Open <http://localhost:8000/setup> and continue with [Finish the setup](#finish-the-setup).

!!! danger "The generated secret key"
    The standalone file sets no `ASSETRA_SECRET_KEY`, so Assetra generates one at `/data/secret_key` on first start
    and logs a warning. That key encrypts TOTP seeds and OIDC client secrets. Copy it somewhere safe right away;
    a backup of the database without the key cannot decrypt those values:

    ```bash
    docker compose -f compose.sqlite.yaml exec assetra cat /data/secret_key > assetra-secret-key.txt
    chmod 600 assetra-secret-key.txt
    ```

## Option B: Assetra and PostgreSQL

This is the default production topology: an `assetra` container and a `postgres:17` container, with the database
password and the secret key passed as Docker secrets.

1. Create the secrets:

    ```bash
    mkdir -p secrets
    openssl rand -base64 48 > secrets/secret_key     # back this up separately from the database
    openssl rand -base64 32 > secrets/db_password
    chmod 700 secrets && chmod 644 secrets/*
    ```

    Compose mounts these files with their host permissions, and the containers run as non-root users, so the
    files must stay readable; the `700` on the directory keeps other host users out.

2. Edit `compose.yaml`: set `ASSETRA_BASE_URL` to the URL users will open, and `ASSETRA_TRUSTED_PROXIES` to the
   address of your reverse proxy. For a first local test you can set `ASSETRA_BASE_URL: http://localhost:8000`.
   With an `https://` base URL Assetra marks its cookies `Secure`, so logging in over plain `http://localhost`
   would not work.

3. Start and read the setup token:

    ```bash
    docker compose up -d --build
    docker compose logs assetra | grep -i "setup token"
    ```

The container publishes port 8000 on `127.0.0.1` only. Put a TLS-terminating reverse proxy in front before other
people use it: see [Reverse proxy and TLS](../operations/reverse-proxy.md).

## Finding the setup token

On every start, as long as no administrator has been enrolled, Assetra logs the setup token at level `warning`.
The token stays the same across restarts. If the log has rotated away, print it with the CLI:

=== "PostgreSQL compose"

    ```bash
    docker compose exec assetra assetra setup-token 2>/dev/null
    ```

=== "Standalone compose"

    ```bash
    docker compose -f compose.sqlite.yaml exec assetra assetra setup-token 2>/dev/null
    ```

`2>/dev/null` hides the CLI's log lines (they go to stderr); the token itself is printed on stdout. To invalidate a
token that may have leaked, add `--rotate`. Once the setup admin has confirmed TOTP, the command refuses: setup
then continues by logging in.

## Finish the setup

1. Open `<ASSETRA_BASE_URL>/setup`.
2. Enter the setup token and create the local administrator (password of at least 12 characters).
3. Scan the QR code with an authenticator app and confirm with a code. TOTP is mandatory for local accounts.
4. Review the base URL and the modules, then complete the setup. The setup endpoints lock themselves afterwards.

The wizard is described step by step in [First-time setup](first-setup.md).

## Check that it runs

```bash
curl -s http://localhost:8000/healthz   # {"status":"ok"}
curl -s http://localhost:8000/readyz    # {"status":"ready"}
```

The interactive API documentation is at `/api/v1/docs`.

## Stop and clean up

```bash
docker compose down              # keeps the volumes (your data)
docker compose down --volumes    # deletes the database and /data as well
```

Use `-f compose.sqlite.yaml` for the standalone variant.

## Run from source (evaluation)

For a look at the code or the API without Docker you need Python 3.13 and [uv](https://docs.astral.sh/uv/); Node.js
24 and npm only if you also want the UI.

```bash
cd backend
uv sync
uv run assetra serve                 # http://127.0.0.1:8000
```

With the defaults Assetra creates `./data/assetra.db` (SQLite), generates `./data/secret_key` and logs the setup
token. The API documentation is at <http://127.0.0.1:8000/api/v1/docs>.

The source checkout does not serve the UI by itself. Either run the Angular dev server next to the backend
(`cd frontend && npm ci && npm start`, then open <http://localhost:4200/setup>), or build the SPA once and let the
backend serve it:

```bash
cd frontend && npm ci && npm run build && cd ..
cd backend
ASSETRA_STATIC_DIR=../frontend/dist/assetra/browser uv run assetra serve
```

See [Local setup](../development/local-setup.md) for the full development workflow.

## Next steps

- [First-time setup](first-setup.md) and [Concepts](concepts.md)
- [Deployment with Docker](../operations/deployment.md) and [Reverse proxy and TLS](../operations/reverse-proxy.md)
- [Hardening checklist](../security/hardening.md) before real data goes in
