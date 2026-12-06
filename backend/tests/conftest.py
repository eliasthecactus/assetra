"""Shared fixtures. Every DB-backed test runs against SQLite and, when Docker is available, PostgreSQL.

Set ``ASSETRA_TEST_DB=sqlite`` to skip PostgreSQL (fast local loop), ``=postgres`` for PostgreSQL only.
"""

from __future__ import annotations

import ipaddress
import os
import shutil
import socket
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from assetra.api.app import create_app
from assetra.api.deps import get_auth
from assetra.config import Settings
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0  # noqa: S607 (docker from PATH)
    except (OSError, subprocess.TimeoutExpired):
        return False


def _backends() -> list[str]:
    wanted = os.environ.get("ASSETRA_TEST_DB")
    if wanted:
        return [wanted]
    return ["sqlite", "postgres"] if _docker_available() else ["sqlite"]


@pytest.fixture(scope="session")
def pg_server() -> Iterator[dict[str, Any]]:
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer("postgres:17-alpine", driver=None) as pg:
        yield {
            "host": pg.get_container_host_ip(),
            "port": int(pg.get_exposed_port(5432)),
            "user": pg.username,
            "password": pg.password,
            "dbname": pg.dbname,
        }


_db_counter = 0


async def _fresh_pg_database(server: dict[str, Any]) -> str:
    import asyncpg

    global _db_counter
    _db_counter += 1
    name = f"t_{os.getpid()}_{_db_counter}"
    conn = await asyncpg.connect(
        host=server["host"],
        port=server["port"],
        user=server["user"],
        password=server["password"],
        database=server["dbname"],
    )
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    return (
        f"postgresql+asyncpg://{server['user']}:{server['password']}@{server['host']}:{server['port']}/{name}"
    )


@pytest.fixture(params=_backends())
async def database_url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    if request.param == "sqlite":
        return f"sqlite+aiosqlite:///{tmp_path / 'assetra.db'}"
    server = request.getfixturevalue("pg_server")
    return await _fresh_pg_database(server)


@pytest.fixture
def settings(database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        DATABASE_URL=database_url,
        ASSETRA_SECRET_KEY=SecretStr("test-secret-key-0123456789abcdef0123456789"),
        ASSETRA_BASE_URL="http://testserver",
        ASSETRA_DATA_DIR=tmp_path / "data",
        ASSETRA_LOG_JSON=False,
        ASSETRA_JOBS_ENABLED=False,  # tests drive the runner themselves (tests/core/jobs)
    )


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        yield application


@pytest.fixture
def runtime(app: FastAPI) -> Runtime:
    rt: Runtime = app.state.runtime
    return rt


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


def act_as(app: FastAPI, ctx: AuthContext) -> None:
    """Bypass authentication: every request runs as ``ctx`` (API tests of non-auth features)."""

    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


@pytest.fixture
def admin_ctx() -> AuthContext:
    return AuthContext.system(source="api", name="test-admin")


@pytest.fixture(autouse=True)
def _reset_auth_state() -> Iterator[None]:
    """In-memory login throttles and OIDC caches are process-wide; isolate tests."""
    from assetra.core.auth import oidc, throttle

    throttle.reset_all()
    oidc.cache.clear()
    yield
    oidc.transport = None


_real_getaddrinfo = socket.getaddrinfo
_real_create_connection = socket.create_connection


def _loopback_only(host: Any) -> None:
    if host is None:
        return
    name = host.decode() if isinstance(host, bytes) else str(host)
    name = name.strip("[]").rstrip(".").lower()
    if name in ("localhost", "") or name.endswith(".localhost"):
        return
    try:
        if ipaddress.ip_address(name.split("%", 1)[0]).is_loopback:
            return
    except ValueError:
        pass
    raise socket.gaierror(socket.EAI_NONAME, f"network access to {name} is disabled in tests")


@pytest.fixture(autouse=True, scope="session")
def _no_internet() -> Iterator[None]:
    """No test reaches the internet: name resolution and plain connects only for loopback destinations."""

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        _loopback_only(host)
        return _real_getaddrinfo(host, *args, **kwargs)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
        _loopback_only(address[0])
        return _real_create_connection(address, *args, **kwargs)

    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    socket.create_connection = create_connection  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.getaddrinfo = _real_getaddrinfo
        socket.create_connection = _real_create_connection
