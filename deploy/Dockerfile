# syntax=docker/dockerfile:1.7
# Build from the repository root:  docker build -f deploy/Dockerfile -t assetra .

# --- SPA -------------------------------------------------------------------
FROM --platform=$BUILDPLATFORM node:24-alpine AS spa
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- Python dependencies and app --------------------------------------------
FROM python:3.15-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
COPY backend/pyproject.toml backend/uv.lock backend/README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY backend/assetra ./assetra
COPY backend/assetra_modules ./assetra_modules
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

# --- Runtime ------------------------------------------------------------------
FROM python:3.15-slim-trixie
ARG VERSION=dev
LABEL org.opencontainers.image.title="Assetra" \
      org.opencontainers.image.description="Self-hosted, modular asset inventory and CMDB" \
      org.opencontainers.image.licenses="AGPL-3.0-only" \
      org.opencontainers.image.version="${VERSION}"

# postgresql-client: pg_dump / pg_restore for `assetra backup` in PostgreSQL mode.
# Pending Debian security updates are applied at build time. pip is removed: the app runs from the uv
# environment in /app/.venv, and pip's vendored libraries (urllib3, msgpack, pkg_resources) only add CVEs.
RUN apt-get update \
 && apt-get upgrade -y \
 && apt-get install -y --no-install-recommends postgresql-client \
 && rm -rf /var/lib/apt/lists/* \
 && python -m pip uninstall -y pip \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin assetra \
 && mkdir -p /data && chown assetra:assetra /data

COPY --from=build /app/.venv /app/.venv
COPY --from=spa /src/frontend/dist/assetra/browser /app/static

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ASSETRA_STATIC_DIR=/app/static \
    ASSETRA_DATA_DIR=/data \
    DATABASE_URL=sqlite+aiosqlite:////data/assetra.db

USER 10001:10001
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
ENTRYPOINT ["assetra"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8000"]
