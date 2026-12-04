"""Asset type and relation type endpoints (type designer)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import JSONResponse

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import Idem, etag, finish
from assetra.api.schemas.types import (
    AssetType,
    AssetTypeList,
    RelationType,
    RelationTypeCreate,
    RelationTypeList,
    RelationTypePatch,
    TypeCreate,
    TypePatch,
)
from assetra.core.assets.service import parse_if_match
from assetra.core.rbac import AuthContext
from assetra.core.types import service

router = APIRouter(tags=["types"])

Reader = Annotated[AuthContext, Depends(require("types:read"))]
Writer = Annotated[AuthContext, Depends(require("types:read", "types:write"))]


async def _type_json(db: Any, key: str) -> dict[str, Any]:
    reg = await service.get_registry(db)
    counts = await service.type_counts(db)
    return AssetType.model_validate(service.type_out(reg, key, counts)).model_dump(mode="json")


@router.get("/types", response_model=AssetTypeList, operation_id="types_list")
async def types_list(db: Session, ctx: Reader, include_disabled: bool = False) -> dict[str, Any]:
    reg = await service.get_registry(db)
    counts = await service.type_counts(db)
    keys = [k for k in reg.tree_order() if include_disabled or reg.types[k].enabled]
    return {"items": [service.type_out(reg, k, counts) for k in keys]}


@router.get("/types/{key}", response_model=AssetType, operation_id="types_get")
async def types_get(key: str, db: Session, ctx: Reader) -> Any:
    out = await _type_json(db, key)
    return JSONResponse(out, headers={"ETag": etag(out["version"])})


@router.post("/types", status_code=201, response_model=AssetType, operation_id="types_create")
async def types_create(body: TypeCreate, db: WriteSession, ctx: Writer, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    row = await service.create_type(
        db,
        ctx,
        key=body.key,
        name=body.name,
        description=body.description,
        icon=body.icon,
        parent_key=body.parent_key,
        is_abstract=body.is_abstract,
        fields=body.fields,
        statuses=body.statuses,
    )
    out = await _type_json(db, row.key)
    return await finish(
        db, idem, out, status=201, headers={"ETag": etag(row.version), "Location": f"/api/v1/types/{row.key}"}
    )


@router.patch("/types/{key}", response_model=AssetType, operation_id="types_update")
async def types_update(
    key: str,
    body: TypePatch,
    db: WriteSession,
    ctx: Writer,
    if_match: Annotated[str | None, Header(alias="If-Match")] = None,
) -> Any:
    expected = parse_if_match(if_match)
    changes = {name: getattr(body, name) for name in body.model_fields_set}
    row = await service.patch_type(db, ctx, key, expected_version=expected, changes=changes)
    out = await _type_json(db, row.key)
    return await finish(db, None, out, headers={"ETag": etag(row.version)})


@router.delete("/types/{key}", status_code=204, operation_id="types_delete")
async def types_delete(key: str, db: WriteSession, ctx: Writer) -> Response:
    await service.delete_type(db, ctx, key)
    await finish(db, None, None)
    return Response(status_code=204)


# -- relation types ------------------------------------------------------------------------


@router.get("/relation-types", response_model=RelationTypeList, operation_id="relation_types_list")
async def relation_types_list(db: Session, ctx: Reader) -> dict[str, Any]:
    reg = await service.get_registry(db)
    keys = sorted(k for k, r in reg.relation_types.items() if r.enabled)
    return {"items": [service.relation_type_out(reg, k) for k in keys]}


@router.post(
    "/relation-types", status_code=201, response_model=RelationType, operation_id="relation_types_create"
)
async def relation_types_create(body: RelationTypeCreate, db: WriteSession, ctx: Writer, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    row = await service.create_relation_type(db, ctx, body.model_dump())
    reg = await service.get_registry(db)
    out = RelationType.model_validate(service.relation_type_out(reg, row.key)).model_dump(mode="json")
    return await finish(db, idem, out, status=201, headers={"Location": f"/api/v1/relation-types/{row.key}"})


@router.patch("/relation-types/{key}", response_model=RelationType, operation_id="relation_types_update")
async def relation_types_update(key: str, body: RelationTypePatch, db: WriteSession, ctx: Writer) -> Any:
    row = await service.patch_relation_type(db, ctx, key, body.model_dump(exclude_unset=True))
    reg = await service.get_registry(db)
    out = RelationType.model_validate(service.relation_type_out(reg, row.key)).model_dump(mode="json")
    return await finish(db, None, out)


@router.delete("/relation-types/{key}", status_code=204, operation_id="relation_types_delete")
async def relation_types_delete(key: str, db: WriteSession, ctx: Writer) -> Response:
    await service.delete_relation_type(db, ctx, key)
    await finish(db, None, None)
    return Response(status_code=204)
