"""Who am I, which modules and permissions exist, which version runs."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from assetra import __version__
from assetra.api.deps import CurrentUser, Session, get_rt
from assetra.api.schemas.auth import Me, ModuleList, PermissionList, VersionInfo
from assetra.api.schemas.jobs import CronPreview
from assetra.core.auth.me import build_me
from assetra.core.module_admin import module_infos
from assetra.core.rbac import CORE_PERMISSIONS
from assetra.core.runtime import Runtime

router = APIRouter(prefix="/meta", tags=["meta"])

Rt = Annotated[Runtime, Depends(get_rt)]


@router.get("/me", response_model=Me, operation_id="meta_me")
async def meta_me(ctx: CurrentUser, db: Session, rt: Rt) -> dict[str, Any]:
    return await build_me(db, ctx, rt.settings, rt.modules)


@router.get("/modules", response_model=ModuleList, operation_id="meta_modules")
async def meta_modules(ctx: CurrentUser, rt: Rt) -> dict[str, Any]:
    return {"items": module_infos(rt)}


@router.get("/permissions", response_model=PermissionList, operation_id="meta_permissions")
async def meta_permissions(ctx: CurrentUser, rt: Rt) -> dict[str, Any]:
    items = [{"key": k, "description": d, "module": "core"} for k, d in CORE_PERMISSIONS.items()]
    for lm in rt.modules.enabled_modules():
        items.extend(
            {"key": k, "description": d, "module": lm.id} for k, d in lm.registry.permissions.items()
        )
    return {"items": items}


@router.get("/version", response_model=VersionInfo, operation_id="meta_version")
async def meta_version() -> dict[str, Any]:
    return {"version": __version__}


@router.get(
    "/cron",
    response_model=CronPreview,
    operation_id="meta_cron",
    description="Validates a cron expression and lists its next run times (UTC) in the given time zone.",
)
async def meta_cron(
    ctx: CurrentUser,
    expr: Annotated[str, Query(max_length=200)],
    timezone: Annotated[str, Query(max_length=64)] = "UTC",
    count: Annotated[int, Query(ge=1, le=20)] = 5,
) -> Any:
    from assetra.core import clock
    from assetra.core.jobs import cron

    try:
        runs = cron.next_runs(expr, timezone, clock.now(), count)
    except cron.CronError as exc:
        return CronPreview(valid=False, error=str(exc), next=[]).model_dump(mode="json")
    return CronPreview(valid=True, error=None, next=runs).model_dump(mode="json")
