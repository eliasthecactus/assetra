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

### Jobs, connectors and the network (since 1.2)

- The `settings` fixture sets `ASSETRA_JOBS_ENABLED=false`: tests drive the runner themselves
  (`JobRunner(rt).run_until_idle()`, `execute_inline`) and control time with `assetra.core.clock.FakeClock`.
- `_no_internet` (autouse, session) lets name resolution and connects reach loopback addresses only. `conn_tls`
  tests start TLS servers on `127.0.0.1`; `conn_dns` tests replace the resolver (`conn_dns.resolve.make_resolver`)
  and plug an `httpx.MockTransport` into `assetra.core.connectors.context.transport_factory`.
- `backend/tests/connectors/` registers a fake connector kind (`fakekind.py`, helpers in `connkit.py`) for the
  engine, API, configuration-as-code and CLI tests.
- `tests/core/test_jobs_concurrency.py` (several runners, one schedule tick) runs on PostgreSQL only.
- Performance budget of the engine (opt-in, PostgreSQL): `ASSETRA_PERF=1 ASSETRA_TEST_DB=postgres uv run pytest -s
  tests/connectors/test_perf.py` prints the timings of a 10'000-object first run, an unchanged second run and a run
  with 100 changes.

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
| `version` | `.github/scripts/release.py check`: the versions in `backend/pyproject.toml`, `backend/assetra/__init__.py` and `frontend/package.json` agree, and `CHANGELOG.md` has a `## [<version>] - YYYY-MM-DD` section; on a `v*` tag also that the tag is `v<version>` |
| `backend` | `uv sync --frozen`; `ruff check`; `ruff format --check`; `mypy assetra assetra_modules`; `pytest --cov=assetra.core --cov-fail-under=80` on SQLite and PostgreSQL; OpenAPI contract diff against `frontend/openapi.json` |
| `sast` | Bandit on `backend/assetra` and `backend/assetra_modules`; Semgrep with the Python and TypeScript rule packs |
| `frontend` | `npm ci`; `npm run lint`; `npm test`; `npm run build` |
| `e2e` | After `backend` and `frontend`: backend `uv sync`, `npm ci`, Playwright Chromium, `npm run build`, `npx playwright test` |
| `image` | After `version`, `backend`, `frontend`, `sast` and `e2e`: build (amd64), Trivy scan (critical and high fail), DAST with the OWASP ZAP baseline scan (see below), CycloneDX SBOM (uploaded as the `sbom` artifact); for `v*` tags also multi-arch push to GHCR, cosign signature and SBOM attestation |
| `release` | Only for `v*` tags, after `image`: creates the GitHub release `Assetra <version>` with notes generated from the `CHANGELOG.md` section (`release.py notes`) plus the image and cosign details, and attaches the SBOM as `assetra-<version>-sbom.cdx.json` |

### DAST (OWASP ZAP)

The `image` job starts the freshly built image the way the compose files do (read-only root filesystem, no
capabilities, SQLite on a `tmpfs`), waits for `/readyz` and runs `zap-baseline.py` (ZAP 2.17.1, pinned by digest)
against it: a two-minute spider followed by ZAP's passive rules. `.zap/rules.tsv` lists the alerts that were reviewed
and are ignored, one per line with the rule ID, `IGNORE` and the reason. **Any other warning fails the build.** The
HTML and JSON reports are uploaded as the `zap-report` artifact, also when the scan fails.

When the scan reports something new, open the report from the run, then either fix the cause or, if the finding is
accepted, add the rule ID to `.zap/rules.tsv` with a reason that a reviewer can check. To reproduce it locally:

```bash
docker build -f deploy/Dockerfile -t assetra:scan .
docker network create dast
docker run -d --name assetra --network dast --read-only --tmpfs /tmp --tmpfs /data:uid=10001 --cap-drop ALL \
  -e ASSETRA_BASE_URL=http://assetra:8000 assetra:scan
# wait until `docker ps` shows the container as healthy, then:
mkdir -p zap && cp .zap/rules.tsv zap/ && chmod -R 777 zap
docker run --rm --network dast -v "$PWD/zap:/zap/wrk:rw" ghcr.io/zaproxy/zaproxy:2.17.1 \
  zap-baseline.py -t http://assetra:8000/ -m 2 -c rules.tsv -r zap-report.html
```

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
