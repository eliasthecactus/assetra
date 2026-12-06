"""Application factory: one process serving /api/v1, the SPA and health endpoints."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from assetra import __version__
from assetra.api import middleware
from assetra.api.deps import module_gate
from assetra.api.routers import (
    admin,
    assets,
    auth,
    importexport,
    jobs,
    meta,
    org_units,
    principals,
    relations,
    search,
    setup,
    tags,
    tokens,
    types,
    views,
)
from assetra.api.routers import (
    connectors as connectors_router,
)
from assetra.config import Settings, get_settings
from assetra.core import connectors, events, migrate, outbound
from assetra.core.auth import bootstrap
from assetra.core.db import Database
from assetra.core.errors import AssetraError, TooManyRequests
from assetra.core.jobs.runner import JobRunner
from assetra.core.jobs.schedules import sync_schedules
from assetra.core.logging import configure_logging
from assetra.core.modules import ModuleManager
from assetra.core.runtime import Runtime, set_runtime
from assetra.core.types.service import sync_definitions

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"
PROBLEM_JSON = "application/problem+json"

CORE_ROUTERS = (
    setup.router,
    auth.router,
    meta.router,
    tokens.router,
    admin.router,
    assets.router,
    relations.router,
    types.router,
    search.router,
    importexport.router,
    tags.router,
    org_units.router,
    principals.router,
    views.router,
    jobs.router,
    connectors_router.router,
)


async def start_runtime(settings: Settings, modules: ModuleManager | None = None) -> Runtime:
    """Migrate, load module state, sync type definitions, seed roles. Shared by app and CLI."""
    db = Database(settings.effective_database_url())
    modules = modules or ModuleManager.discover()
    outbound.set_deny_cidrs(settings.outbound_deny_cidrs)
    if settings.run_migrations_on_start:
        await asyncio.to_thread(migrate.upgrade, settings, ["core"], modules)
    async with db.sessionmaker() as s:
        await modules.load_state(s)
        await s.commit()
    if settings.run_migrations_on_start:
        await asyncio.to_thread(migrate.upgrade, settings, [m.id for m in modules.enabled_modules()], modules)
    async for s in db.write_session():
        await sync_definitions(s, modules)
        await bootstrap.initialise(s, settings, modules)
        await sync_schedules(s, modules, settings)
        await s.commit()
    connectors.install(modules)
    # Handlers of every installed module are subscribed once and gated on the enabled flag,
    # so enabling or disabling a module at runtime needs no re-subscription.
    events.bus.clear()
    for lm in modules.modules.values():
        for pattern, handler in lm.registry.subscriptions:
            events.bus.subscribe(pattern, _gated(modules, lm.id, handler))
    rt = Runtime(settings=settings, db=db, modules=modules)
    set_runtime(rt)
    return rt


def _gated(modules: ModuleManager, module_id: str, handler: events.Handler) -> events.Handler:
    async def run(event: events.DomainEvent) -> None:
        if modules.is_enabled(module_id):
            await handler(event)

    return run


def create_app(settings: Settings | None = None, modules: ModuleManager | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    installed = modules or ModuleManager.discover()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt = await start_runtime(settings, installed)
        try:
            from assetra.config_as_code import apply_at_startup

            await apply_at_startup(rt)  # assetra.yaml (ASSETRA_CONFIG_FILE), before serving requests
        except BaseException:
            events.bus.clear()
            await rt.db.dispose()
            raise
        app.state.runtime = rt
        runner: JobRunner | None = None
        if settings.jobs_enabled:
            runner = JobRunner(rt, in_process=True)
            runner.start()
        app.state.job_runner = runner
        try:
            yield
        finally:
            if runner is not None:
                await runner.stop()
            events.bus.clear()
            await rt.db.dispose()

    app = FastAPI(
        title="Assetra",
        version=__version__,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs",
        redoc_url=None,
        lifespan=lifespan,
    )
    middleware.install(app, settings)
    _install_error_handlers(app)

    for router in CORE_ROUTERS:
        app.include_router(router, prefix=API_PREFIX)
    for lm in installed.modules.values():
        for router, prefix in lm.registry.routers:
            app.include_router(
                router, prefix=f"{API_PREFIX}{prefix}", dependencies=[Depends(module_gate(lm.id))]
            )

    _install_health(app)
    if settings.static_dir:
        _install_spa(app, settings.static_dir)
    return app


def _problem(status: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AssetraError)
    async def assetra_error(request: Request, exc: AssetraError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyRequests) else None
        return _problem(exc.status, exc.to_problem(request.url.path), headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"field": ".".join(str(p) for p in e.get("loc", ())[1:]) or None, "message": e.get("msg", "")}
            for e in exc.errors()
        ]
        return _problem(
            422,
            {
                "type": "https://assetra.dev/problems/validation-failed",
                "title": "Validation failed",
                "status": 422,
                "detail": "request validation failed",
                "instance": request.url.path,
                "errors": errors,
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return _problem(
            exc.status_code,
            {
                "type": "about:blank",
                "title": str(exc.detail),
                "status": exc.status_code,
                "detail": str(exc.detail),
                "instance": request.url.path,
            },
            dict(exc.headers) if exc.headers else None,
        )


def _install_health(app: FastAPI) -> None:
    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz(request: Request) -> JSONResponse:
        rt: Runtime | None = getattr(request.app.state, "runtime", None)
        if rt is None:
            return JSONResponse({"status": "starting"}, status_code=503)
        try:
            async with rt.db.sessionmaker() as s:
                await s.execute(text("SELECT 1"))
            pending = await asyncio.to_thread(migrate.pending, rt.settings, rt.modules)
        except Exception:
            log.exception("readiness check failed")
            return JSONResponse({"status": "database unavailable"}, status_code=503)
        if pending:
            return JSONResponse({"status": "migrations pending", "branches": pending}, status_code=503)
        return JSONResponse({"status": "ready"})


def _install_spa(app: FastAPI, static_dir: Path) -> None:
    root = static_dir.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith(("api/", "s/")) or path in {"api", "healthz", "readyz", "metrics"}:
            return _problem(
                404, {"type": "about:blank", "title": "Not Found", "status": 404, "detail": "not found"}
            )
        candidate = (root / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(root):
            cache = "public, max-age=31536000, immutable" if _is_hashed_asset(candidate) else "no-cache"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def _is_hashed_asset(path: Path) -> bool:
    stem = path.stem
    return "-" in stem and len(stem.rsplit("-", 1)[-1]) >= 8
