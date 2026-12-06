"""Asset endpoints: list, CRUD, restore/purge, relations, impact, history and bulk."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import JSONResponse

from assetra.api.deps import Session, WriteSession, get_settings_dep, require
from assetra.api.idempotency import Idem, etag, finish
from assetra.api.schemas.assets import (
    Asset,
    AssetCreate,
    AssetPatch,
    BulkRequest,
    BulkResult,
    ImpactGraph,
    RelationCreate,
    RelationView,
    RelationViewList,
)
from assetra.api.schemas.common import ChangeEvent, Page
from assetra.config import Settings
from assetra.core.assets import bulk, query, relations, service
from assetra.core.errors import Forbidden
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["assets"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]
Writer = Annotated[AuthContext, Depends(require("assets:read", "assets:write"))]
Deleter = Annotated[AuthContext, Depends(require("assets:read", "assets:delete"))]
Bulker = Annotated[AuthContext, Depends(require("assets:read", "assets:bulk"))]
SortParam = Literal[
    "name",
    "-name",
    "updated_at",
    "-updated_at",
    "created_at",
    "-created_at",
    "type_key",
    "status",
    "criticality",
]
FieldsParam = Annotated[
    str | None,
    Query(
        description="Sparse fields, e.g. `name,status,attr.os` (id, type_key and version are always included)"
    ),
]


def asset_json(item: dict[str, Any]) -> dict[str, Any]:
    return Asset.model_validate(item).model_dump(mode="json")


async def _one(db: Any, ctx: AuthContext, row: Any) -> dict[str, Any]:
    return asset_json((await service.serialize_assets(db, ctx, [row]))[0])


@router.get(
    "/assets",
    response_model=Page[Asset],
    operation_id="assets_list",
    description="Filter by `type` (incl. subtypes), `status`, `owner` (`me` or id), `org_unit`, `location`, "
    "`tag`, `criticality` (comma-separated values are alternatives), `stale` (true/false) and "
    "`connector` (instance id), any `attr.<field>=value`, free text `q` and a filter expression `filter`. "
    "Rows are limited to the caller's role scopes.",
)
async def assets_list(
    request: Request,
    db: Session,
    ctx: Reader,
    type: str | None = None,
    status: str | None = None,
    owner: str | None = None,
    org_unit: str | None = None,
    location: str | None = None,
    tag: str | None = None,
    criticality: str | None = None,
    stale: Literal["true", "false"] | None = None,
    connector: str | None = None,
    q: str | None = None,
    filter: str | None = None,
    include_deleted: bool = False,
    sort: SortParam = "name",
    fields: FieldsParam = None,
    limit: Annotated[int, Query(ge=1, le=query.MAX_LIMIT)] = query.DEFAULT_LIMIT,
    cursor: str | None = None,
) -> Any:
    aq = query.query_from_params(
        request.query_params,
        type=type,
        status=status,
        owner=owner,
        org_unit=org_unit,
        location=location,
        tag=tag,
        criticality=criticality,
        stale=stale,
        connector=connector,
        q=q,
        filter=filter,
        include_deleted=include_deleted,
        sort=sort,
        limit=limit,
        cursor=cursor,
    )
    page = await query.list_assets(db, ctx, aq)
    items = [asset_json(i) for i in await service.serialize_assets(db, ctx, page.rows)]
    wanted = service.parse_fields(fields)
    if wanted is not None:
        items = [service.sparse(i, wanted) for i in items]
    return JSONResponse({"items": items, "next_cursor": page.next_cursor, "total": page.total})


@router.post(
    "/assets",
    status_code=201,
    response_model=Asset,
    operation_id="assets_create",
    responses={
        201: {"headers": {"ETag": {"schema": {"type": "string"}}, "Location": {"schema": {"type": "string"}}}}
    },
)
async def assets_create(body: AssetCreate, db: WriteSession, ctx: Writer, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    row = await service.create_asset(db, ctx, body.model_dump())
    out = await _one(db, ctx, row)
    return await finish(
        db, idem, out, status=201, headers={"ETag": etag(row.version), "Location": f"/api/v1/assets/{row.id}"}
    )


@router.get("/assets/{asset_id}", response_model=Asset, operation_id="assets_get")
async def assets_get(asset_id: str, db: Session, ctx: Reader, fields: FieldsParam = None) -> Any:
    row = await service.load_asset(db, ctx, asset_id)
    out = await _one(db, ctx, row)
    wanted = service.parse_fields(fields)
    if wanted is not None:
        out = service.sparse(out, wanted)
    return JSONResponse(out, headers={"ETag": etag(row.version)})


@router.patch("/assets/{asset_id}", response_model=Asset, operation_id="assets_update")
async def assets_update(
    asset_id: str,
    body: AssetPatch,
    db: WriteSession,
    ctx: Writer,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Any:
    expected = service.parse_if_match(if_match)
    row = await service.patch_asset(db, ctx, asset_id, expected, body.model_dump(exclude_unset=True))
    out = await _one(db, ctx, row)
    return await finish(db, None, out, headers={"ETag": etag(row.version)})


@router.delete("/assets/{asset_id}", status_code=204, operation_id="assets_delete")
async def assets_delete(
    asset_id: str,
    db: WriteSession,
    ctx: Deleter,
    settings: Annotated[Settings, Depends(get_settings_dep)],
    reason: Annotated[str | None, Query(max_length=2000)] = None,
    purge: Annotated[
        bool,
        Query(description="Permanently remove a soft-deleted asset (assets:purge, recent re-authentication)"),
    ] = False,
) -> Response:
    if purge:
        if not ctx.has("assets:purge"):
            raise Forbidden("missing permission: assets:purge", missing=["assets:purge"])
        await service.purge_asset(db, ctx, settings, asset_id, reason=reason)
    else:
        await service.delete_asset(db, ctx, asset_id, reason=reason)
    await finish(db, None, None)
    return Response(status_code=204)


@router.post("/assets/{asset_id}/restore", response_model=Asset, operation_id="assets_restore")
async def assets_restore(
    asset_id: str,
    db: WriteSession,
    ctx: Deleter,
    idem: Idem,
    reason: Annotated[str | None, Query(max_length=2000)] = None,
) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    row = await service.restore_asset(db, ctx, asset_id, reason=reason)
    out = await _one(db, ctx, row)
    return await finish(db, idem, out, headers={"ETag": etag(row.version)})


# -- relations -------------------------------------------------------------------------------


@router.get(
    "/assets/{asset_id}/relations", response_model=RelationViewList, operation_id="assets_relations_list"
)
async def assets_relations_list(asset_id: str, db: Session, ctx: Reader) -> dict[str, Any]:
    return {"items": await relations.list_relations(db, ctx, asset_id)}


@router.post(
    "/assets/{asset_id}/relations",
    status_code=201,
    response_model=RelationView,
    operation_id="assets_relations_create",
)
async def assets_relations_create(
    asset_id: str, body: RelationCreate, db: WriteSession, ctx: Writer, idem: Idem
) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    rel, other = await relations.create_relation(db, ctx, asset_id, body.model_dump())
    reg = await service.get_registry(db)
    out = RelationView.model_validate(relations.relation_view(reg, rel, asset_id, other)).model_dump(
        mode="json"
    )
    return await finish(db, idem, out, status=201)


@router.get("/assets/{asset_id}/impact", response_model=ImpactGraph, operation_id="assets_impact")
async def assets_impact(
    asset_id: str,
    db: Session,
    ctx: Reader,
    depth: Annotated[int, Query(ge=1, le=relations.MAX_DEPTH)] = 3,
) -> dict[str, Any]:
    return await relations.impact(db, ctx, asset_id, depth)


@router.get(
    "/assets/{asset_id}/history",
    response_model=Page[ChangeEvent],
    operation_id="assets_history",
    description="Newest first; includes relation events of the asset. `history:read` shows all events, "
    "`history.own:read` only the caller's own.",
)
async def assets_history(
    asset_id: str,
    db: Session,
    ctx: Reader,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    if not (ctx.has("history:read") or ctx.has("history.own:read")):
        raise Forbidden("missing permission: history:read", missing=["history:read"])
    page = await relations.asset_history(db, ctx, asset_id, limit=limit, cursor=cursor)
    return {"items": page.items, "next_cursor": page.next_cursor, "total": page.total}


# -- bulk ------------------------------------------------------------------------------------


@router.post(
    "/assets:bulk",
    response_model=BulkResult,
    operation_id="assets_bulk",
    description="Up to 1000 operations in one transaction. Any failure → 422 with `errors[].index`; "
    "nothing is applied.",
)
async def assets_bulk(body: BulkRequest, db: WriteSession, ctx: Bulker, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    ops = [op.model_dump(exclude_unset=True) for op in body.operations]
    for op, model in zip(ops, body.operations, strict=True):
        op["op"] = model.op
        if model.op == "create":
            op["data"] = model.data.model_dump()
    results = await bulk.run_bulk(db, ctx, ops, reason=body.reason)
    return await finish(db, idem, {"results": results})
