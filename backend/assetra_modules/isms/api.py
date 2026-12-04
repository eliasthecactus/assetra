"""ISMS endpoints, mounted at /api/v1/isms (404 while the module is disabled)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import finish
from assetra.api.schemas.common import UtcDatetime
from assetra.core.assets.service import load_asset
from assetra.core.rbac import AuthContext
from assetra_modules.isms import protection

router = APIRouter(tags=["isms"])

Rating = Annotated[int | None, Field(ge=1, le=4)]
Reader = Annotated[AuthContext, Depends(require("assets:read", "isms:read"))]
Writer = Annotated[AuthContext, Depends(require("assets:read", "isms:write"))]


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


class ProtectionPut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confidentiality: Rating = None
    integrity: Rating = None
    availability: Rating = None
    override: bool = False
    justification: str | None = Field(None, max_length=4000)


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


@router.put("/assets/{asset_id}/protection", response_model=Protection, operation_id="isms_protection_put")
async def isms_protection_put(asset_id: str, body: ProtectionPut, db: WriteSession, ctx: Writer) -> Any:
    out = await protection.set_protection(db, ctx, asset_id, body.model_dump())
    return await finish(db, None, Protection.model_validate(out).model_dump(mode="json"))


@router.get("/overview", response_model=Overview, operation_id="isms_overview")
async def isms_overview(db: Session, ctx: Reader) -> dict[str, Any]:
    return await protection.overview(db, ctx)
