# Testing

Assetra has three test layers: pytest for the backend (every database test runs against SQLite and PostgreSQL),
Vitest for frontend units, and Playwright end-to-end tests that drive the real UI against a real backend. CI runs
all of them plus linters, type checks, security scanners and an OpenAPI contract check on every push and pull
request. This page shows how to run each layer locally, how the fixtures work and what CI expects.

## Backend tests (pytest)

```bash
cd backend
uv run pytest                            # SQLite and, if Docker is available, PostgreSQL
ASSETRA_TEST_DB=sqlite uv run pytest     # SQLite only: fast local loop
ASSETRA_TEST_DB=postgres uv run pytest   # PostgreSQL only
uv run pytest tests/test_auth_login.py -k lockout -x
```

`pytest` collects `backend/tests/` and the module suites under `backend/assetra_modules/*/tests/`
(`testpaths` in `pyproject.toml`). `asyncio_mode = "auto"`, so `async def` tests need no marker.

### Two databases

The `database_url` fixture is parametrised over the backends: without `ASSETRA_TEST_DB`, it uses
`["sqlite", "postgres"]` when `docker info` succeeds and `["sqlite"]` otherwise. Test IDs carry the backend
(`test_x[sqlite]`, `test_x[postgres]`).

- **SQLite**: a fresh file in pytest's `tmp_path` per test.
- **PostgreSQL**: one `postgres:17-alpine` container per test session through Testcontainers, and a fresh database
  (`CREATE DATABASE t_<pid>_<n>`) per test.

Write tests so they pass on both. Differences that matter in practice are JSON functions, full-text search and
transaction behaviour, which is exactly why both run.

### Fixtures

Defined in `backend/tests/conftest.py` (module suites import them through `backend/assetra_modules/conftest.py`):

| Fixture / helper | Provides |
| --- | --- |
| `database_url` | URL of a fresh database (parametrised, see above) |
| `settings` | `Settings` with that URL, a fixed test secret key, `ASSETRA_BASE_URL=http://testserver`, a temporary data directory and plain-text logs |
| `app` | The FastAPI app with its lifespan started (migrations, type sync, roles) |
| `runtime` | `app.state.runtime` |
| `client` | `httpx.AsyncClient` on the app through `ASGITransport` (no network) |
| `admin_ctx` | A system `AuthContext` with every permission |
| `act_as(app, ctx)` | Bypass authentication: every request runs as `ctx` (for API tests of non-auth features) |
| `_reset_auth_state` (autouse) | Clears login throttles, the TOTP replay guard and OIDC caches between tests |

`backend/tests/authkit.py` contains helpers for auth tests (running the setup wizard, creating local users,
computing TOTP codes); `backend/tests/core/assetkit.py` for asset tests (auth contexts, principals, org units, a set of custom types).

### Module isolation

`backend/tests/core/` overrides the `app` fixture so that **no** optional module is enabled. The core asset engine
must work and pass its tests with every module disabled. Module tests live in `assetra_modules/<id>/tests/` with
unique file names (`test_<id>_*.py`).

### Coverage

CI enforces at least 80 % line coverage of `assetra.core`:

```bash
uv run pytest --cov=assetra.core --cov-fail-under=80 -q
uv run pytest --cov=assetra.core --cov-report=html   # report in htmlcov/
```

Coverage is configured with `concurrency = ["greenlet", "thread"]`, because SQLAlchemy's asyncio layer switches
greenlets and lines after awaits would otherwise be under-reported.

## Frontend unit tests (Vitest)

```bash
cd frontend
npm test                                 # ng test --watch=false
npx ng test                              # watch mode
```

`npm test` uses Angular's unit-test builder with Vitest and jsdom. Specs live next to the code as `*.spec.ts`
(for example `src/app/schema-ui/field-validation.spec.ts`).

## End-to-end tests (Playwright)

The end-to-end suite drives Chromium against the real backend serving the production build:

```bash
cd frontend
npx playwright install --with-deps chromium    # once
npm run build                                  # the suite tests dist/assetra/browser
npx playwright test                            # or: npm run e2e
```

How a run works (`frontend/playwright.config.ts`, `frontend/e2e/support.ts`):

- Each run creates a fresh working directory (`ASSETRA_E2E_DIR`, a temporary directory) with its own SQLite database
  and data directory.
- Playwright starts the backend with `uv run assetra serve --port <E2E_PORT>` in `backend/`, with
  `ASSETRA_STATIC_DIR` pointing at the build, and waits for `/healthz`. It never reuses a running server.
- The suites run in order with one worker: `setup` (reads the token with `assetra setup-token`, runs the wizard,
  enrols TOTP) → `login` → `app` (`assets.spec.ts`, `import.spec.ts`, using the stored admin session).
- Test credentials are generated per run and stored only in the run's working directory.

The backend port defaults to 8000. If that port is taken (for example by your development backend), choose another:

```bash
E2E_PORT=8411 npx playwright test
```

On failure, traces and screenshots are kept in `test-results/`; in CI an HTML report is uploaded as the
`playwright-report` artifact.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main`, version tags and pull requests:

| Job | Steps |
| --- | --- |
| `backend` | `uv sync --frozen`; `ruff check`; `ruff format --check`; `mypy assetra assetra_modules`; `pytest --cov=assetra.core --cov-fail-under=80` on SQLite and PostgreSQL; OpenAPI contract diff against `frontend/openapi.json` |
| `sast` | Bandit on `backend/assetra` and `backend/assetra_modules`; Semgrep with the Python and TypeScript rule packs |
| `frontend` | `npm ci`; `npm run lint`; `npm test`; `npm run build` |
| `e2e` | After `backend` and `frontend`: backend `uv sync`, `npm ci`, Playwright Chromium, `npm run build`, `npx playwright test` |
| `image` | After `backend`, `frontend` and `sast`: build, Trivy scan (critical and high fail), CycloneDX SBOM; for `v*` tags also multi-arch push to GHCR, cosign signature and SBOM attestation |

`.github/workflows/docs.yml` builds this documentation with `mkdocs build --strict` for changes under `docs/` or to
`mkdocs.yml`, and publishes it to GitHub Pages from `main`. Check documentation changes locally with:

```bash
pip install -r docs/requirements.txt
mkdocs build --strict
```

## Before you push

```bash
cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy assetra assetra_modules \
  && uv run pytest
cd ../frontend && npm run lint && npm test && npm run build
```

If you changed the API, also refresh and commit the OpenAPI snapshot (see
[Contributing](contributing.md#api-changes-are-contract-first)).
