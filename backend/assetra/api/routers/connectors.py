"""Connector kinds, instances, runs, links, the review queue and asset provenance (since 1.2)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select

from assetra.api.deps import Session, WriteSession, get_rt, require
from assetra.api.idempotency import etag
from assetra.api.schemas.assets import Asset
from assetra.api.schemas.common import Page
from assetra.api.schemas.connectors import (
    AssetSources,
    BulkAccept,
    BulkReject,
    ConnectorCreate,
    ConnectorInstance,
    ConnectorInstanceList,
    ConnectorKind,
    ConnectorKindList,
    ConnectorLink,
    ConnectorPatch,
    ConnectorProposal,
    ConnectorRun,
    KindTestBody,
    LockChange,
    ProposalAccept,
    ProposalAcceptResult,
    ProposalReject,
    ProposalResultList,
    RunItem,
    RunLogLine,
    RunRequest,
    TestBody,
    TestResult,
)
from assetra.core import events
from assetra.core.assets import service as asset_service
from assetra.core.auth.reauth import require_recent_auth
from assetra.core.connectors import instances, kinds, proposals, provenance, runs
from assetra.core.models import ConnectorInstance as ConnectorInstanceRow
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime
from assetra.core.types.registry import get_registry

router = APIRouter(tags=["connectors"])

Rt = Annotated[Runtime, Depends(get_rt)]
Reader = Annotated[AuthContext, Depends(require("connectors:read"))]
Manager = Annotated[AuthContext, Depends(require("connectors:read", "connectors:manage"))]
Runner = Annotated[AuthContext, Depends(require("connectors:read", "connectors:run"))]
Reviewer = Annotated[AuthContext, Depends(require("connectors:read", "connectors:review"))]
Accepter = Annotated[AuthContext, Depends(require("connectors:read", "connectors:review", "assets:write"))]
AssetReader = Annotated[AuthContext, Depends(require("assets:read"))]
AssetWriter = Annotated[AuthContext, Depends(require("assets:read", "assets:write"))]
Limit = Annotated[int, Query(ge=1, le=500)]
IfMatch = Annotated[str | None, Header(alias="If-Match")]


def _json(model: Any, data: Any, status: int = 200, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        model.model_validate(data).model_dump(mode="json"), status_code=status, headers=headers
    )


async def _instance_json(rt: Runtime, db: Any, row: ConnectorInstanceRow, status: int = 200) -> JSONResponse:
    out = (await instances.instances_out(rt, db, [row]))[0]
    return _json(ConnectorInstance, out, status, headers={"ETag": etag(row.version)})


# -- kinds ------------------------------------------------------------------------------------------


@router.get("/connector-kinds", response_model=ConnectorKindList, operation_id="connector_kinds_list")
async def connector_kinds_list(ctx: Reader, db: Session, rt: Rt, include_unavailable: bool = False) -> Any:
    reg = await get_registry(db)
    items = [kinds.kind_out(rt.modules, reg, k) for k in rt.modules.kinds]
    if not include_unavailable:
        items = [i for i in items if i["available"]]
    items.sort(key=lambda i: str(i["name"]).lower())
    return _json(ConnectorKindList, {"items": items})


@router.get("/connector-kinds/{kind}", response_model=ConnectorKind, operation_id="connector_kinds_get")
async def connector_kinds_get(kind: str, ctx: Reader, db: Session, rt: Rt) -> Any:
    reg = await get_registry(db)
    return _json(ConnectorKind, kinds.kind_out(rt.modules, reg, kind))


@router.post("/connector-kinds/{kind}/test", response_model=TestResult, operation_id="connector_kinds_test")
async def connector_kinds_test(kind: str, body: KindTestBody, ctx: Manager, db: WriteSession, rt: Rt) -> Any:
    kinds.require_kind(rt.modules, kind)
    out = await instances.test_connection(rt, db, ctx, kind, body.config, body.secrets)
    return _json(TestResult, out)


# -- instances --------------------------------------------------------------------------------------


@router.get("/connectors", response_model=ConnectorInstanceList, operation_id="connectors_list")
async def connectors_list(
    ctx: Reader, db: Session, rt: Rt, kind: str | None = None, enabled: bool | None = None
) -> Any:
    stmt = select(ConnectorInstanceRow)
    if kind:
        stmt = stmt.where(ConnectorInstanceRow.kind == kind)
    if enabled is not None:
        stmt = stmt.where(ConnectorInstanceRow.enabled.is_(enabled))
    rows = sorted((await db.scalars(stmt)).all(), key=lambda r: r.name.lower())
    return _json(ConnectorInstanceList, {"items": await instances.instances_out(rt, db, rows)})


@router.post(
    "/connectors",
    status_code=201,
    response_model=ConnectorInstance,
    operation_id="connectors_create",
    responses={
        201: {"headers": {"ETag": {"schema": {"type": "string"}}, "Location": {"schema": {"type": "string"}}}}
    },
)
async def connectors_create(body: ConnectorCreate, ctx: Manager, db: WriteSession, rt: Rt) -> Any:
    require_recent_auth(ctx, rt.settings)
    row = await instances.create_instance(rt, db, ctx, body.model_dump(exclude_unset=True))
    await events.commit(db)
    resp = await _instance_json(rt, db, row, 201)
    resp.headers["Location"] = f"/api/v1/connectors/{row.id}"
    return resp


@router.get("/connectors/{instance_id}", response_model=ConnectorInstance, operation_id="connectors_get")
async def connectors_get(instance_id: str, ctx: Reader, db: Session, rt: Rt) -> Any:
    return await _instance_json(rt, db, await instances.get_instance(db, instance_id))


@router.patch("/connectors/{instance_id}", response_model=ConnectorInstance, operation_id="connectors_update")
async def connectors_update(
    instance_id: str, body: ConnectorPatch, ctx: Manager, db: WriteSession, rt: Rt, if_match: IfMatch = None
) -> Any:
    expected = asset_service.parse_if_match(if_match)
    data = body.model_dump(exclude_unset=True)
    if any(k in data for k in instances.SENSITIVE_FIELDS):
        require_recent_auth(ctx, rt.settings)
    row = await instances.get_instance(db, instance_id, for_update=True)
    await instances.patch_instance(rt, db, ctx, row, expected, data)
    await events.commit(db)
    return await _instance_json(rt, db, row)


@router.delete("/connectors/{instance_id}", status_code=204, operation_id="connectors_delete")
async def connectors_delete(instance_id: str, ctx: Manager, db: WriteSession, rt: Rt) -> Response:
    require_recent_auth(ctx, rt.settings)
    row = await instances.get_instance(db, instance_id, for_update=True)
    await instances.delete_instance(rt, db, ctx, row)
    await events.commit(db)
    return Response(status_code=204)


@router.post("/connectors/{instance_id}/test", response_model=TestResult, operation_id="connectors_test")
async def connectors_test(
    instance_id: str, ctx: Manager, db: WriteSession, rt: Rt, body: TestBody | None = None
) -> Any:
    row = await instances.get_instance(db, instance_id)
    config = body.config if body is not None and body.config is not None else dict(row.config or {})
    out = await instances.test_connection(
        rt, db, ctx, row.kind, config, body.secrets if body is not None else None, inst=row
    )
    await events.commit(db)
    return _json(TestResult, out)


@router.post(
    "/connectors/{instance_id}/run",
    status_code=202,
    response_model=ConnectorRun,
    operation_id="connectors_run",
)
async def connectors_run(
    instance_id: str, ctx: Runner, db: WriteSession, rt: Rt, body: RunRequest | None = None
) -> Any:
    row = await instances.get_instance(db, instance_id, for_update=True)
    run = await runs.start_run(
        db,
        rt.modules,
        row,
        ctx=ctx,
        trigger="manual",
        dry_run=body.dry_run if body else False,
        scope=body.scope.model_dump() if body and body.scope else None,
    )
    await events.commit(db)
    return _json(ConnectorRun, (await runs.runs_out(db, [run]))[0], 202)


@router.get(
    "/connectors/{instance_id}/runs", response_model=Page[ConnectorRun], operation_id="connectors_runs"
)
async def connectors_runs(
    instance_id: str,
    ctx: Reader,
    db: Session,
    status: str | None = None,
    dry_run: bool | None = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> Any:
    await instances.get_instance(db, instance_id)
    out = await runs.list_runs(db, instance_id, status=status, dry_run=dry_run, limit=limit, cursor=cursor)
    return _json(Page[ConnectorRun], out)


@router.get(
    "/connectors/{instance_id}/links", response_model=Page[ConnectorLink], operation_id="connectors_links"
)
async def connectors_links(
    instance_id: str,
    ctx: Reader,
    db: Session,
    rt: Rt,
    type: str | None = None,
    stale: bool | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> Any:
    row = await instances.get_instance(db, instance_id)
    out = await runs.list_links(
        db, ctx, rt.modules, row, type_key=type, stale=stale, q=q, limit=limit, cursor=cursor
    )
    return _json(Page[ConnectorLink], out)


# -- runs -------------------------------------------------------------------------------------------


@router.get("/connector-runs/{run_id}", response_model=ConnectorRun, operation_id="connector_runs_get")
async def connector_runs_get(run_id: str, ctx: Reader, db: Session) -> Any:
    run = await runs.get_run(db, run_id)
    return _json(ConnectorRun, (await runs.runs_out(db, [run]))[0])


@router.get(
    "/connector-runs/{run_id}/items", response_model=Page[RunItem], operation_id="connector_runs_items"
)
async def connector_runs_items(
    run_id: str,
    ctx: Reader,
    db: Session,
    action: str | None = None,
    type: str | None = None,
    limit: Limit = 100,
    cursor: str | None = None,
) -> Any:
    await runs.get_run(db, run_id)
    out = await runs.list_items(db, ctx, run_id, action=action, type_key=type, limit=limit, cursor=cursor)
    return _json(Page[RunItem], out)


@router.get(
    "/connector-runs/{run_id}/log", response_model=Page[RunLogLine], operation_id="connector_runs_log"
)
async def connector_runs_log(
    run_id: str,
    ctx: Reader,
    db: Session,
    level: Literal["debug", "info", "warning", "error"] | None = None,
    limit: Limit = 200,
    cursor: str | None = None,
) -> Any:
    await runs.get_run(db, run_id)
    out = await runs.list_log(db, run_id, level=level, limit=limit, cursor=cursor)
    return _json(Page[RunLogLine], out)


@router.post(
    "/connector-runs/{run_id}/cancel",
    status_code=202,
    response_model=ConnectorRun,
    operation_id="connector_runs_cancel",
)
async def connector_runs_cancel(run_id: str, ctx: Runner, db: WriteSession, rt: Rt) -> Any:
    run = await runs.get_run(db, run_id)
    await runs.cancel(db, ctx, run)
    await events.commit(db)
    return _json(ConnectorRun, (await runs.runs_out(db, [run]))[0], 202)


# -- review queue -----------------------------------------------------------------------------------


@router.get(
    "/connector-proposals", response_model=Page[ConnectorProposal], operation_id="connector_proposals_list"
)
async def connector_proposals_list(
    ctx: Reader,
    db: Session,
    rt: Rt,
    status: Literal["open", "accepted", "rejected", "obsolete", "all"] = "open",
    connector_id: str | None = None,
    type: str | None = None,
    kind: Literal["create", "link"] | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 50,
    cursor: str | None = None,
) -> Any:
    out = await proposals.list_proposals(
        db,
        ctx,
        rt.modules,
        status=status,
        connector_id=connector_id,
        type_key=type,
        kind=kind,
        q=q,
        limit=limit,
        cursor=cursor,
    )
    return _json(Page[ConnectorProposal], out)


@router.post(
    "/connector-proposals:accept",
    response_model=ProposalResultList,
    operation_id="connector_proposals_bulk_accept",
)
async def connector_proposals_bulk_accept(body: BulkAccept, ctx: Accepter, db: WriteSession, rt: Rt) -> Any:
    results = await proposals.bulk(db, ctx, rt.modules, body.ids, accept_=True, text=body.reason)
    await events.commit(db)
    return _json(ProposalResultList, {"results": results})


@router.post(
    "/connector-proposals:reject",
    response_model=ProposalResultList,
    operation_id="connector_proposals_bulk_reject",
)
async def connector_proposals_bulk_reject(body: BulkReject, ctx: Reviewer, db: WriteSession, rt: Rt) -> Any:
    results = await proposals.bulk(db, ctx, rt.modules, body.ids, accept_=False, text=body.comment)
    await events.commit(db)
    return _json(ProposalResultList, {"results": results})


@router.get(
    "/connector-proposals/{proposal_id}",
    response_model=ConnectorProposal,
    operation_id="connector_proposals_get",
)
async def connector_proposals_get(proposal_id: str, ctx: Reader, db: Session, rt: Rt) -> Any:
    row = await proposals.get_visible(db, ctx, proposal_id)
    return _json(ConnectorProposal, (await proposals.proposals_out(db, ctx, rt.modules, [row]))[0])


@router.post(
    "/connector-proposals/{proposal_id}/accept",
    response_model=ProposalAcceptResult,
    operation_id="connector_proposals_accept",
)
async def connector_proposals_accept(
    proposal_id: str, ctx: Accepter, db: WriteSession, rt: Rt, body: ProposalAccept | None = None
) -> Any:
    overrides = body.overrides.model_dump(exclude_unset=True) if body and body.overrides else None
    row, asset = await proposals.accept(
        db, ctx, rt.modules, proposal_id, overrides=overrides, reason=body.reason if body else None
    )
    await events.commit(db)
    p_out = (await proposals.proposals_out(db, ctx, rt.modules, [row]))[0]
    a_out = Asset.model_validate((await asset_service.serialize_assets(db, ctx, [asset]))[0]).model_dump(
        mode="json"
    )
    return _json(ProposalAcceptResult, {"proposal": p_out, "asset": a_out})


@router.post(
    "/connector-proposals/{proposal_id}/reject",
    response_model=ConnectorProposal,
    operation_id="connector_proposals_reject",
)
async def connector_proposals_reject(
    proposal_id: str, ctx: Reviewer, db: WriteSession, rt: Rt, body: ProposalReject | None = None
) -> Any:
    row = await proposals.reject(db, ctx, proposal_id, comment=body.comment if body else None)
    await events.commit(db)
    return _json(ConnectorProposal, (await proposals.proposals_out(db, ctx, rt.modules, [row]))[0])


# -- asset provenance -------------------------------------------------------------------------------


@router.get(
    "/assets/{asset_id}/sources", response_model=AssetSources, operation_id="assets_sources", tags=["assets"]
)
async def assets_sources(asset_id: str, ctx: AssetReader, db: Session, rt: Rt) -> Any:
    return _json(AssetSources, await provenance.asset_sources(db, ctx, rt.modules, asset_id))


@router.post("/assets/{asset_id}/locks", response_model=Asset, operation_id="assets_locks", tags=["assets"])
async def assets_locks(asset_id: str, body: LockChange, ctx: AssetWriter, db: WriteSession) -> Any:
    row = await provenance.change_locks(
        db, ctx, asset_id, lock=body.lock, unlock=body.unlock, reason=body.reason
    )
    await events.commit(db)
    await db.refresh(row)
    out = (await asset_service.serialize_assets(db, ctx, [row]))[0]
    return JSONResponse(
        Asset.model_validate(out).model_dump(mode="json"), headers={"ETag": etag(row.version)}
    )
