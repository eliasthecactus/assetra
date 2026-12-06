"""Admin endpoints for jobs, schedules, runs, runners and event deliveries (``/admin/...``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from assetra.api.deps import Session, WriteSession, get_rt, require
from assetra.api.schemas.common import Page
from assetra.api.schemas.jobs import (
    EventDelivery,
    EventSubscriberList,
    JobDefinitionList,
    JobRun,
    JobSchedule,
    JobScheduleList,
    JobSchedulePatch,
    JobTriggerBody,
    RunnerStatus,
)
from assetra.core import events
from assetra.core.jobs import service
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

router = APIRouter(prefix="/admin", tags=["jobs"])

Rt = Annotated[Runtime, Depends(get_rt)]
Reader = Annotated[AuthContext, Depends(require("admin.jobs:read"))]
Manager = Annotated[AuthContext, Depends(require("admin.jobs:read", "admin.jobs:manage"))]
Limit = Annotated[int, Query(ge=1, le=500)]


def _json(model: Any, data: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(model.model_validate(data).model_dump(mode="json"), status_code=status)


@router.get("/jobs", response_model=JobDefinitionList, operation_id="admin_jobs_list")
async def jobs_list(ctx: Reader, db: Session, rt: Rt) -> Any:
    return _json(JobDefinitionList, {"items": await service.definitions(rt, db)})


@router.get("/jobs/status", response_model=RunnerStatus, operation_id="admin_jobs_status")
async def jobs_status(ctx: Reader, db: Session, rt: Rt) -> Any:
    return _json(RunnerStatus, await service.runner_status(rt, db))


@router.post(
    "/jobs/{job_id}/run",
    status_code=202,
    response_model=JobRun,
    operation_id="admin_jobs_run",
    description="Queue a run now. 409 with `run_id` while a run is queued or running.",
)
async def jobs_run(
    job_id: str, ctx: Manager, db: WriteSession, rt: Rt, body: JobTriggerBody | None = None
) -> Any:
    run = await service.trigger(rt, db, ctx, job_id, (body.payload if body else None))
    out = (await service.runs_out(db, [run]))[0]
    await events.commit(db)
    return _json(JobRun, out, 202)


@router.get("/job-schedules", response_model=JobScheduleList, operation_id="admin_job_schedules_list")
async def job_schedules_list(ctx: Reader, db: Session, rt: Rt) -> Any:
    return _json(JobScheduleList, {"items": await service.schedules(rt, db)})


@router.patch("/job-schedules/{key}", response_model=JobSchedule, operation_id="admin_job_schedules_patch")
async def job_schedules_patch(
    key: str, body: JobSchedulePatch, ctx: Manager, db: WriteSession, rt: Rt
) -> Any:
    await service.patch_schedule(rt, db, ctx, key, body.model_dump(exclude_unset=True))
    await events.commit(db)
    out = await service.schedules(rt, db, [key])
    return _json(JobSchedule, out[0])


@router.get("/job-runs", response_model=Page[JobRun], operation_id="admin_job_runs_list")
async def job_runs_list(
    ctx: Reader,
    db: Session,
    job_id: str | None = None,
    status: str | None = None,
    trigger: str | None = None,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> Any:
    page = await service.list_runs(
        db,
        job_id=job_id,
        status=status,
        trigger_name=trigger,
        start=from_,
        end=to,
        limit=limit,
        cursor=cursor,
    )
    return _json(Page[JobRun], page)


@router.get("/job-runs/{run_id}", response_model=JobRun, operation_id="admin_job_runs_get")
async def job_runs_get(run_id: str, ctx: Reader, db: Session) -> Any:
    run = await service.get_run(db, run_id)
    return _json(JobRun, (await service.runs_out(db, [run]))[0])


@router.post(
    "/job-runs/{run_id}/retry", status_code=202, response_model=JobRun, operation_id="admin_job_runs_retry"
)
async def job_runs_retry(run_id: str, ctx: Manager, db: WriteSession, rt: Rt) -> Any:
    run = await service.retry_run(rt, db, ctx, run_id)
    out = (await service.runs_out(db, [run]))[0]
    await events.commit(db)
    return _json(JobRun, out, 202)


@router.post("/job-runs/{run_id}/cancel", response_model=JobRun, operation_id="admin_job_runs_cancel")
async def job_runs_cancel(run_id: str, ctx: Manager, db: WriteSession, rt: Rt) -> Any:
    run, abandon = await service.cancel_run(rt, db, ctx, run_id)
    out = (await service.runs_out(db, [run]))[0]
    await events.commit(db)
    await service.abandon_after_commit(rt, abandon)
    return _json(JobRun, out)


@router.get("/event-subscribers", response_model=EventSubscriberList, operation_id="admin_event_subscribers")
async def event_subscribers(ctx: Reader, rt: Rt) -> Any:
    return _json(EventSubscriberList, {"items": service.subscribers(rt)})


@router.get(
    "/event-deliveries", response_model=Page[EventDelivery], operation_id="admin_event_deliveries_list"
)
async def event_deliveries_list(
    ctx: Reader,
    db: Session,
    status: str | None = None,
    subscriber: str | None = None,
    event: str | None = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> Any:
    page = await service.list_deliveries(
        db, status=status, subscriber=subscriber, event=event, limit=limit, cursor=cursor
    )
    return _json(Page[EventDelivery], page)


@router.post(
    "/event-deliveries/{delivery_id}/retry",
    response_model=EventDelivery,
    operation_id="admin_event_deliveries_retry",
)
async def event_deliveries_retry(delivery_id: int, ctx: Manager, db: WriteSession) -> Any:
    out = await service.retry_delivery(db, ctx, delivery_id)
    await events.commit(db)
    return _json(EventDelivery, out)
