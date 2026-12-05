"""ISMS endpoints, mounted at /api/v1/isms (404 while the module is disabled)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import finish
from assetra.api.schemas.common import Page, UtcDatetime
from assetra.core.assets.service import load_asset
from assetra.core.rbac import AuthContext
from assetra_modules.isms import approval, protection

router = APIRouter(tags=["isms"])

Rating = Annotated[int | None, Field(ge=1, le=4)]
Reader = Annotated[AuthContext, Depends(require("assets:read", "isms:read"))]
Writer = Annotated[AuthContext, Depends(require("assets:read", "isms:write"))]
Approver = Annotated[AuthContext, Depends(require("assets:read", "isms:approve"))]
Dimension = Literal["confidentiality", "integrity", "availability"]
RequestStatus = Literal["pending", "approved", "rejected", "withdrawn"]


class Level(BaseModel):
    value: int
    key: Literal["low", "medium", "high", "very_high"]
    label: str


class Scale(BaseModel):
    levels: list[Level]


class CIA(BaseModel):
    confidentiality: Rating
    integrity: Rating
    availability: Rating


class InheritedSource(CIA):
    asset_id: str
    name: str


class Inherited(CIA):
    sources: list[InheritedSource]


class RequestedValues(CIA):
    override: bool
    justification: str | None


class IsmsChangeRequest(BaseModel):
    id: str
    asset_id: str
    asset_name: str
    asset_type_key: str
    status: RequestStatus
    requested: RequestedValues
    before: CIA
    after: CIA
    lowered: list[Dimension]
    comment: str | None
    requested_by: str | None
    requested_by_name: str
    requested_at: UtcDatetime
    decided_by: str | None
    decided_by_name: str | None
    decided_at: UtcDatetime | None
    decision_comment: str | None


class Protection(BaseModel):
    asset_id: str
    is_primary: bool
    manual: CIA | None
    inherited: Inherited
    effective: CIA
    override: bool
    justification: str | None
    updated_at: UtcDatetime | None
    updated_by: str | None
    pending_request: IsmsChangeRequest | None


class ProtectionPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidentiality: Rating = None
    integrity: Rating = None
    availability: Rating = None
    override: bool = False
    justification: str | None = Field(None, max_length=4000)
    comment: str | None = Field(None, max_length=4000)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(None, max_length=4000)


class RejectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str = Field(min_length=1, max_length=4000)


class UnclassifiedAsset(BaseModel):
    id: str
    name: str
    type_key: str


class CrownJewel(BaseModel):
    id: str
    name: str
    type_key: str
    effective: CIA


class Overview(BaseModel):
    assets_total: int
    with_owner: int
    with_classification: int
    crown_jewels: list[CrownJewel]
    unclassified_primary: int


@router.get("/scale", response_model=Scale, operation_id="isms_scale")
async def isms_scale(ctx: Reader) -> dict[str, Any]:
    return {"levels": list(protection.SCALE)}


@router.get("/assets/{asset_id}/protection", response_model=Protection, operation_id="isms_protection_get")
async def isms_protection_get(asset_id: str, db: Session, ctx: Reader) -> dict[str, Any]:
    asset = await load_asset(db, ctx, asset_id)
    return await protection.protection_out(db, ctx, asset)


@router.put(
    "/assets/{asset_id}/protection",
    response_model=Protection,
    operation_id="isms_protection_put",
    responses={202: {"model": IsmsChangeRequest, "description": "Change request created (crown jewel)"}},
    description="Applies the change (200 `Protection`). Lowering any effective value of a crown jewel is "
    "held back as a pending change request instead (202 `IsmsChangeRequest`), which a second person "
    "approves.",
)
async def isms_protection_put(asset_id: str, body: ProtectionPut, db: WriteSession, ctx: Writer) -> Any:
    out = await protection.set_protection(db, ctx, asset_id, body.model_dump())
    if out.change_request is not None:
        payload = IsmsChangeRequest.model_validate(out.change_request).model_dump(mode="json")
        return await finish(db, None, payload, status=202)
    return await finish(db, None, Protection.model_validate(out.protection).model_dump(mode="json"))


@router.get("/overview", response_model=Overview, operation_id="isms_overview")
async def isms_overview(db: Session, ctx: Reader) -> dict[str, Any]:
    return await protection.overview(db, ctx)


@router.get(
    "/unclassified-primary",
    response_model=Page[UnclassifiedAsset],
    operation_id="isms_unclassified_primary",
    description="Live primary assets without any rating, ordered by name.",
)
async def isms_unclassified_primary(
    db: Session,
    ctx: Reader,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    return await protection.unclassified_primary(db, ctx, limit=limit, cursor=cursor)


@router.get(
    "/change-requests",
    response_model=Page[IsmsChangeRequest],
    operation_id="isms_change_requests_list",
    description="Newest first; requests on assets outside the caller's read scope are left out.",
)
async def isms_change_requests_list(
    db: Session,
    ctx: Reader,
    status: RequestStatus | None = None,
    asset_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    cursor: str | None = None,
) -> dict[str, Any]:
    return await approval.list_requests(db, ctx, status=status, asset_id=asset_id, limit=limit, cursor=cursor)


@router.get(
    "/change-requests/{request_id}",
    response_model=IsmsChangeRequest,
    operation_id="isms_change_request_get",
)
async def isms_change_request_get(request_id: str, db: Session, ctx: Reader) -> dict[str, Any]:
    return await approval.get_one(db, ctx, request_id)


def _request_out(data: dict[str, Any]) -> dict[str, Any]:
    return IsmsChangeRequest.model_validate(data).model_dump(mode="json")


@router.post(
    "/change-requests/{request_id}/approve",
    response_model=IsmsChangeRequest,
    operation_id="isms_change_request_approve",
    description="Applies the requested change. The approver must not be the requester (separation of "
    "duties); 409 when the request is no longer pending or the asset or its protection changed since "
    "the request.",
)
async def isms_change_request_approve(
    request_id: str, db: WriteSession, ctx: Approver, body: DecisionBody | None = None
) -> JSONResponse:
    out = await protection.approve_request(db, ctx, request_id, body.comment if body else None)
    return await finish(db, None, _request_out(out))


@router.post(
    "/change-requests/{request_id}/reject",
    response_model=IsmsChangeRequest,
    operation_id="isms_change_request_reject",
    description="Not by the requester; a comment is required.",
)
async def isms_change_request_reject(
    request_id: str, body: RejectBody, db: WriteSession, ctx: Approver
) -> JSONResponse:
    out = await approval.reject(db, ctx, request_id, body.comment)
    return await finish(db, None, _request_out(out))


@router.post(
    "/change-requests/{request_id}/withdraw",
    response_model=IsmsChangeRequest,
    operation_id="isms_change_request_withdraw",
    description="Only the requester can withdraw a pending request.",
)
async def isms_change_request_withdraw(
    request_id: str, db: WriteSession, ctx: Writer, body: DecisionBody | None = None
) -> JSONResponse:
    out = await approval.withdraw(db, ctx, request_id, body.comment if body else None)
    return await finish(db, None, _request_out(out))
