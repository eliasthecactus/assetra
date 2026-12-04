# Local setup

This page sets up a development environment: the backend with uv and a SQLite database in your checkout, the
Angular frontend with live reload through `npm start`, and the proxy that connects the two. Running both gives you
the full application with automatic reloads on both sides. PostgreSQL is optional for day-to-day work; the test
suite covers it.

## Prerequisites

| Tool | Version | Used for |
| --- | --- | --- |
| Python | 3.13 | Backend (uv can install it: `uv python install 3.13`) |
| [uv](https://docs.astral.sh/uv/) | current | Python dependencies, running the backend and tests |
| Node.js and npm | Node 24 (as in CI and the Dockerfile) | Frontend |
| Docker | optional | PostgreSQL tests (Testcontainers), building the image |

## Backend

```bash
cd backend
uv sync                                  # creates .venv with runtime and dev dependencies
ASSETRA_LOG_JSON=false uv run assetra serve --reload
```

- The server listens on <http://127.0.0.1:8000>; the interactive API documentation is at
  <http://127.0.0.1:8000/api/v1/docs>.
- `--reload` restarts the server when files under `backend/assetra` change.
- With the defaults, the database is `backend/data/assetra.db` and the generated secret key
  `backend/data/secret_key` (both ignored by git). The first start migrates the database and logs the setup token.
- `ASSETRA_LOG_JSON=false` switches to readable one-line logs.

To keep several databases apart, or to start from scratch without touching the default one, point the backend at
another location (anything under a `data/` directory is ignored by git):

```bash
export DATABASE_URL="sqlite+aiosqlite:///$PWD/data/dev/assetra.db" ASSETRA_DATA_DIR="$PWD/data/dev"
uv run assetra serve --reload
```

Use the same variables for CLI commands against that instance (`uv run assetra setup-token`,
`uv run assetra modules list`, ...).

### PostgreSQL (optional)

```bash
docker run -d --name assetra-pg -e POSTGRES_USER=assetra -e POSTGRES_PASSWORD=assetra -e POSTGRES_DB=assetra \
  -p 127.0.0.1:5432:5432 postgres:17
export DATABASE_URL=postgresql+asyncpg://assetra@127.0.0.1:5432/assetra DATABASE_PASSWORD=assetra
uv run assetra serve --reload
```

## Frontend

```bash
cd frontend
npm ci
npm start                                # ng serve on http://localhost:4200
```

`npm start` runs the Angular dev server with `proxy.conf.json`:

```json
{
  "/api": {
    "target": "http://localhost:8000",
    "secure": false,
    "changeOrigin": false
  }
}
```

Every request under `/api` goes to the backend on port 8000; everything else is served by the dev server with live
reload. Because the browser only talks to `localhost:4200`, cookies, the CSRF header and the content security policy
behave as in production (same origin). The health endpoints are not proxied; call them on port 8000 directly.

Set the backend's base URL to the dev server so the setup link and OIDC redirect URIs point at the page you use:

```bash
cd backend
ASSETRA_BASE_URL=http://localhost:4200 ASSETRA_LOG_JSON=false uv run assetra serve --reload
```

Then open <http://localhost:4200/setup> and finish the setup with the token from the backend log
(or `uv run assetra setup-token`).

!!! tip "Testing OIDC locally"
    The redirect URI to register at your identity provider is
    `http://localhost:4200/api/v1/auth/oidc/<source id>/callback` with the base URL above. The dev server forwards it
    to the backend.

## Running the production build locally

To check the build that the image serves (hashed bundles, subresource integrity, strict CSP), let the backend
serve the compiled SPA:

```bash
cd frontend && npm run build             # output in frontend/dist/assetra/browser
cd ../backend
ASSETRA_STATIC_DIR=../frontend/dist/assetra/browser uv run assetra serve
```

Open <http://127.0.0.1:8000>. This is also how the end-to-end tests run (see [Testing](testing.md#end-to-end-tests-playwright)).

## Everyday commands

| Task | Command |
| --- | --- |
| Backend tests (SQLite only, fast) | `cd backend && ASSETRA_TEST_DB=sqlite uv run pytest` |
| Backend lint and types | `uv run ruff check . && uv run ruff format --check . && uv run mypy assetra assetra_modules` |
| Format backend code | `uv run ruff format .` |
| Frontend unit tests | `cd frontend && npm test` |
| Frontend lint | `npm run lint` |
| Refresh the OpenAPI snapshot | `npm run api:generate` |
| End-to-end tests | `npm run build && npx playwright test` |
| Build the image | `docker build -f deploy/Dockerfile -t assetra:dev .` (repository root) |

## Editor setup

- Point your editor's Python interpreter at `backend/.venv`.
- ruff (lint and format, line length 110) and mypy (with `check_untyped_defs` and the Pydantic plugin) are configured in
  `backend/pyproject.toml`.
- ESLint (`frontend/eslint.config.js`) and Prettier (`frontend/.prettierrc`) are configured for the frontend.
