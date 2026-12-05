"""Tags: list with usage counts; create, rename/recolour and delete (``org:write``)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import Idem, finish
from assetra.api.schemas.assets import TagCreate, TagList, TagOut, TagPatch
from assetra.core import history, org
from assetra.core.assets.service import refresh_search_text
from assetra.core.errors import NotFound
from assetra.core.models import Asset, AssetTag, Tag
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["tags"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]
OrgWriter = Annotated[AuthContext, Depends(require("org:write"))]


async def _usage(db: AsyncSession, tag_ids: list[str] | None = None) -> dict[str, int]:
    stmt = (
        select(AssetTag.tag_id, func.count())
        .join(Asset, Asset.id == AssetTag.asset_id)
        .where(Asset.deleted_at.is_(None))
        .group_by(AssetTag.tag_id)
    )
    if tag_ids is not None:
        stmt = stmt.where(AssetTag.tag_id.in_(tag_ids))
    return {k: int(n) for k, n in (await db.execute(stmt)).all()}


def _out(tag: Tag, usage: int) -> dict[str, Any]:
    return {"id": tag.id, "name": tag.name, "colour": tag.colour, "scope": tag.scope, "usage": usage}


@router.get("/tags", response_model=TagList, operation_id="tags_list")
async def tags_list(db: Session, ctx: Reader) -> dict[str, Any]:
    usage = await _usage(db)
    rows = (await db.scalars(select(Tag).order_by(func.lower(Tag.name)))).all()
    return {"items": [_out(t, usage.get(t.id, 0)) for t in rows]}


@router.post("/tags", status_code=201, response_model=TagOut, operation_id="tags_create")
async def tags_create(body: TagCreate, db: WriteSession, ctx: OrgWriter, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    tag = await org.create_tag(db, ctx, name=body.name, colour=body.colour, scope=body.scope)
    return await finish(db, idem, TagOut.model_validate(_out(tag, 0)).model_dump(mode="json"), status=201)


@router.patch("/tags/{tag_id}", response_model=TagOut, operation_id="tags_update")
async def tags_update(tag_id: str, body: TagPatch, db: WriteSession, ctx: OrgWriter) -> Any:
    tag = await db.get(Tag, tag_id)
    if tag is None:
        raise NotFound(f"tag {tag_id} not found")
    await org.update_tag(db, ctx, tag, body.model_dump(exclude_unset=True))
    usage = (await _usage(db, [tag.id])).get(tag.id, 0)
    return await finish(db, None, TagOut.model_validate(_out(tag, usage)).model_dump(mode="json"))


@router.delete("/tags/{tag_id}", status_code=204, operation_id="tags_delete")
async def tags_delete(tag_id: str, db: WriteSession, ctx: OrgWriter) -> Response:
    tag = await db.get(Tag, tag_id)
    if tag is None:
        raise NotFound(f"tag {tag_id} not found")
    affected = await org.tagged_assets(db, tag.id)
    snapshot = org.tag_snapshot(tag)
    await db.delete(tag)
    await db.flush()
    db.expire_all()
    await refresh_search_text(db, affected)
    await history.record(
        db,
        ctx,
        entity_type="tag",
        entity_id=tag_id,
        action="deleted",
        diff={**history.diff_dicts(snapshot, {}), "assets": {"old": len(affected), "new": 0}},
    )
    org.stage_tag(db, ctx, "tag.deleted", tag_id)
    await finish(db, None, None)
    return Response(status_code=204)
