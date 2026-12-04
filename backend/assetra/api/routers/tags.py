"""Tags: list with usage counts; create, rename/recolour and delete (``org:write``)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import Idem, finish
from assetra.api.schemas.assets import TagCreate, TagList, TagOut, TagPatch
from assetra.core import events, history
from assetra.core.assets.service import normalise_tags, refresh_search_text
from assetra.core.errors import Conflict, NotFound, ValidationFailed
from assetra.core.models import Asset, AssetTag, Tag
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import get_registry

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


def _snapshot(tag: Tag) -> dict[str, Any]:
    return {"name": tag.name, "colour": tag.colour, "scope": tag.scope}


async def _check(db: AsyncSession, name: str | None, scope: str | None, self_id: str | None) -> str | None:
    if scope is not None:
        reg = await get_registry(db)
        if scope not in reg.types:
            raise ValidationFailed(
                "unknown type", errors=[{"field": "scope", "message": f"unknown type {scope!r}"}]
            )
    if name is None:
        return None
    names, errors = normalise_tags([name])
    if errors:
        raise ValidationFailed("invalid tag name", errors=[{**e, "field": "name"} for e in errors])
    clean = names[0]
    stmt = select(Tag.id).where(func.lower(Tag.name) == clean.lower())
    if self_id:
        stmt = stmt.where(Tag.id != self_id)
    if await db.scalar(stmt):
        raise Conflict(
            f"tag {clean!r} already exists", errors=[{"field": "name", "message": "already exists"}]
        )
    return clean


async def _tagged_assets(db: AsyncSession, tag_id: str) -> list[str]:
    return list((await db.scalars(select(AssetTag.asset_id).where(AssetTag.tag_id == tag_id))).all())


def _stage(db: AsyncSession, ctx: AuthContext, name: str, tag_id: str) -> None:
    events.stage(db, events.DomainEvent(name, {"tag_id": tag_id}, ctx.principal_id, ctx.source))


@router.get("/tags", response_model=TagList, operation_id="tags_list")
async def tags_list(db: Session, ctx: Reader) -> dict[str, Any]:
    usage = await _usage(db)
    rows = (await db.scalars(select(Tag).order_by(func.lower(Tag.name)))).all()
    return {"items": [_out(t, usage.get(t.id, 0)) for t in rows]}


@router.post("/tags", status_code=201, response_model=TagOut, operation_id="tags_create")
async def tags_create(body: TagCreate, db: WriteSession, ctx: OrgWriter, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    name = await _check(db, body.name, body.scope, None)
    tag = Tag(name=name, colour=body.colour, scope=body.scope)
    db.add(tag)
    await db.flush()
    await history.record(
        db,
        ctx,
        entity_type="tag",
        entity_id=tag.id,
        action="created",
        diff=history.diff_dicts({}, _snapshot(tag)),
    )
    _stage(db, ctx, "tag.created", tag.id)
    return await finish(db, idem, TagOut.model_validate(_out(tag, 0)).model_dump(mode="json"), status=201)


@router.patch("/tags/{tag_id}", response_model=TagOut, operation_id="tags_update")
async def tags_update(tag_id: str, body: TagPatch, db: WriteSession, ctx: OrgWriter) -> Any:
    tag = await db.get(Tag, tag_id)
    if tag is None:
        raise NotFound(f"tag {tag_id} not found")
    changes = body.model_dump(exclude_unset=True)
    before = _snapshot(tag)
    name = await _check(db, changes.get("name"), changes.get("scope"), tag.id)
    if name is not None:
        tag.name = name
    if changes.get("colour"):
        tag.colour = changes["colour"]
    if "scope" in changes:
        tag.scope = changes["scope"]
    diff = history.diff_dicts(before, _snapshot(tag))
    if diff:
        await db.flush()
        if "name" in diff:
            await refresh_search_text(db, await _tagged_assets(db, tag.id))
        await history.record(db, ctx, entity_type="tag", entity_id=tag.id, action="updated", diff=diff)
        _stage(db, ctx, "tag.updated", tag.id)
    usage = (await _usage(db, [tag.id])).get(tag.id, 0)
    return await finish(db, None, TagOut.model_validate(_out(tag, usage)).model_dump(mode="json"))


@router.delete("/tags/{tag_id}", status_code=204, operation_id="tags_delete")
async def tags_delete(tag_id: str, db: WriteSession, ctx: OrgWriter) -> Response:
    tag = await db.get(Tag, tag_id)
    if tag is None:
        raise NotFound(f"tag {tag_id} not found")
    affected = await _tagged_assets(db, tag.id)
    snapshot = _snapshot(tag)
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
    _stage(db, ctx, "tag.deleted", tag_id)
    await finish(db, None, None)
    return Response(status_code=204)
