"""Saved asset list views: own and shared views; only the owner edits or deletes."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import Idem, finish
from assetra.api.schemas.assets import SavedView, SavedViewCreate, SavedViewList, SavedViewPatch
from assetra.core.assets import filters
from assetra.core.db import utcnow
from assetra.core.errors import Forbidden, NotFound
from assetra.core.models import SavedView as SavedViewRow
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["views"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]
SHARE_PERMISSION = "assets:bulk"


def _owner(ctx: AuthContext) -> str:
    if ctx.principal_id is None:
        raise Forbidden("saved views belong to a user or service account")
    return ctx.principal_id


def _out(v: SavedViewRow) -> dict[str, Any]:
    return SavedView.model_validate(
        {
            "id": v.id,
            "owner_id": v.owner_id,
            "name": v.name,
            "query": v.query or {},
            "shared": v.shared,
            "created_at": v.created_at,
            "updated_at": v.updated_at,
        }
    ).model_dump(mode="json", exclude_none=True)  # unset query keys stay absent


def _check_query(query: dict[str, Any]) -> None:
    expr = query.get("filter")
    if expr:
        filters.parse(expr)  # syntax errors → 422 with position


def _check_share(ctx: AuthContext, shared: bool | None) -> None:
    if shared and not ctx.has(SHARE_PERMISSION):
        raise Forbidden(f"sharing views needs {SHARE_PERMISSION}", missing=[SHARE_PERMISSION])


async def _own(db: AsyncSession, ctx: AuthContext, view_id: str) -> SavedViewRow:
    owner = _owner(ctx)
    row = await db.get(SavedViewRow, view_id)
    if row is None or (row.owner_id != owner and not row.shared):
        raise NotFound(f"view {view_id} not found")
    if row.owner_id != owner:
        raise Forbidden("only the owner can change a saved view")
    return row


@router.get("/views", response_model=SavedViewList, operation_id="views_list")
async def views_list(db: Session, ctx: Reader) -> dict[str, Any]:
    cond: ColumnElement[bool] = SavedViewRow.shared.is_(True)
    if ctx.principal_id:
        cond = or_(cond, SavedViewRow.owner_id == ctx.principal_id)
    rows = (await db.scalars(select(SavedViewRow).where(cond).order_by(func.lower(SavedViewRow.name)))).all()
    return {"items": [_out(v) for v in rows]}


@router.post("/views", status_code=201, response_model=SavedView, operation_id="views_create")
async def views_create(body: SavedViewCreate, db: WriteSession, ctx: Reader, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    owner = _owner(ctx)
    _check_share(ctx, body.shared)
    query = body.query.model_dump(exclude_none=True)
    _check_query(query)
    now = utcnow()
    row = SavedViewRow(
        owner_id=owner, name=body.name, query=query, shared=body.shared, created_at=now, updated_at=now
    )
    db.add(row)
    await db.flush()
    return await finish(db, idem, _out(row), status=201, headers={"Location": f"/api/v1/views/{row.id}"})


@router.patch("/views/{view_id}", response_model=SavedView, operation_id="views_update")
async def views_update(view_id: str, body: SavedViewPatch, db: WriteSession, ctx: Reader) -> Any:
    row = await _own(db, ctx, view_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("shared") and not row.shared:
        _check_share(ctx, True)
    if changes.get("name"):
        row.name = changes["name"]
    if body.query is not None:
        query = body.query.model_dump(exclude_none=True)
        _check_query(query)
        row.query = query
    if changes.get("shared") is not None:
        row.shared = changes["shared"]
    row.updated_at = utcnow()
    await db.flush()
    return await finish(db, None, _out(row))


@router.delete("/views/{view_id}", status_code=204, operation_id="views_delete")
async def views_delete(view_id: str, db: WriteSession, ctx: Reader) -> Response:
    row = await _own(db, ctx, view_id)
    await db.delete(row)
    await finish(db, None, None)
    return Response(status_code=204)
