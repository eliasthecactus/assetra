"""Org units and tags: validation and writes shared by the API and configuration as code.

Functions write history and stage domain events in the caller's transaction; callers commit.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.assets.service import normalise_tags, refresh_search_text
from assetra.core.errors import Conflict, ValidationFailed
from assetra.core.models import AssetTag, OrgUnit, Tag
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import get_registry

# ---------------------------------------------------------------------------
# Org units
# ---------------------------------------------------------------------------


def org_unit_out(o: OrgUnit) -> dict[str, Any]:
    return {"id": o.id, "name": o.name, "kind": o.kind, "parent_id": o.parent_id}


def org_unit_snapshot(o: OrgUnit) -> dict[str, Any]:
    return {k: v for k, v in org_unit_out(o).items() if k != "id"}


def clean_org_unit_name(name: str) -> str:
    return " ".join(name.split())


async def check_org_parent(db: AsyncSession, unit_id: str | None, parent_id: str | None) -> None:
    if parent_id is None:
        return
    seen: set[str] = set()
    current: str | None = parent_id
    while current is not None:
        if current == unit_id or current in seen:
            raise ValidationFailed(
                "cycle", errors=[{"field": "parent_id", "message": "an org unit cannot be its own ancestor"}]
            )
        seen.add(current)
        row = await db.get(OrgUnit, current)
        if row is None:
            raise ValidationFailed(
                "unknown parent", errors=[{"field": "parent_id", "message": "org unit not found"}]
            )
        current = row.parent_id


async def check_org_name(db: AsyncSession, name: str, parent_id: str | None, self_id: str | None) -> None:
    stmt = select(OrgUnit.id).where(
        func.lower(OrgUnit.name) == name.lower(),
        OrgUnit.parent_id.is_(None) if parent_id is None else OrgUnit.parent_id == parent_id,
    )
    if self_id:
        stmt = stmt.where(OrgUnit.id != self_id)
    if await db.scalar(stmt):
        raise Conflict(
            f"org unit {name!r} already exists here", errors=[{"field": "name", "message": "already exists"}]
        )


async def find_org_unit(db: AsyncSession, name: str, parent_id: str | None) -> OrgUnit | None:
    """The org unit called ``name`` (case-insensitive) directly below ``parent_id`` (None = top level)."""
    stmt = select(OrgUnit).where(
        func.lower(OrgUnit.name) == clean_org_unit_name(name).lower(),
        OrgUnit.parent_id.is_(None) if parent_id is None else OrgUnit.parent_id == parent_id,
    )
    return (await db.scalars(stmt.limit(1))).first()


def _stage_org(db: AsyncSession, ctx: AuthContext, name: str, unit_id: str) -> None:
    events.stage(db, events.DomainEvent(name, {"org_unit_id": unit_id}, ctx.principal_id, ctx.source))


async def create_org_unit(
    db: AsyncSession, ctx: AuthContext, *, name: str, kind: str = "department", parent_id: str | None = None
) -> OrgUnit:
    name = clean_org_unit_name(name)
    await check_org_parent(db, None, parent_id)
    await check_org_name(db, name, parent_id, None)
    unit = OrgUnit(name=name, kind=kind, parent_id=parent_id)
    db.add(unit)
    await db.flush()
    await history.record(
        db,
        ctx,
        entity_type="org_unit",
        entity_id=unit.id,
        action="created",
        diff=history.diff_dicts({}, org_unit_snapshot(unit)),
    )
    _stage_org(db, ctx, "org_unit.created", unit.id)
    return unit


async def update_org_unit(
    db: AsyncSession, ctx: AuthContext, unit: OrgUnit, changes: Mapping[str, Any]
) -> dict[str, Any]:
    """``changes`` holds only the keys present in the request. Returns the audited diff."""
    before = org_unit_snapshot(unit)
    if "parent_id" in changes:
        await check_org_parent(db, unit.id, changes["parent_id"])
        unit.parent_id = changes["parent_id"]
    if changes.get("name"):
        unit.name = clean_org_unit_name(changes["name"])
    if changes.get("kind"):
        unit.kind = changes["kind"]
    if "name" in changes or "parent_id" in changes:
        await check_org_name(db, unit.name, unit.parent_id, unit.id)
    diff = history.diff_dicts(before, org_unit_snapshot(unit))
    if diff:
        await db.flush()
        await history.record(db, ctx, entity_type="org_unit", entity_id=unit.id, action="updated", diff=diff)
        _stage_org(db, ctx, "org_unit.updated", unit.id)
    return diff


# ---------------------------------------------------------------------------
# Tags
# ---------------------------------------------------------------------------


def tag_snapshot(tag: Tag) -> dict[str, Any]:
    return {"name": tag.name, "colour": tag.colour, "scope": tag.scope}


async def check_tag(db: AsyncSession, name: str | None, scope: str | None, self_id: str | None) -> str | None:
    """Validate the scope type and the (unique, normalised) name; returns the cleaned name."""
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


async def find_tag(db: AsyncSession, name: str) -> Tag | None:
    clean = " ".join(name.split())
    return (await db.scalars(select(Tag).where(func.lower(Tag.name) == clean.lower()).limit(1))).first()


async def tagged_assets(db: AsyncSession, tag_id: str) -> list[str]:
    return list((await db.scalars(select(AssetTag.asset_id).where(AssetTag.tag_id == tag_id))).all())


def stage_tag(db: AsyncSession, ctx: AuthContext, name: str, tag_id: str) -> None:
    events.stage(db, events.DomainEvent(name, {"tag_id": tag_id}, ctx.principal_id, ctx.source))


async def create_tag(
    db: AsyncSession, ctx: AuthContext, *, name: str, colour: str = "#64748b", scope: str | None = None
) -> Tag:
    clean = await check_tag(db, name, scope, None)
    tag = Tag(name=clean, colour=colour, scope=scope)
    db.add(tag)
    await db.flush()
    await history.record(
        db,
        ctx,
        entity_type="tag",
        entity_id=tag.id,
        action="created",
        diff=history.diff_dicts({}, tag_snapshot(tag)),
    )
    stage_tag(db, ctx, "tag.created", tag.id)
    return tag


async def update_tag(
    db: AsyncSession, ctx: AuthContext, tag: Tag, changes: Mapping[str, Any]
) -> dict[str, Any]:
    """``changes`` holds only the keys present in the request. Returns the audited diff."""
    before = tag_snapshot(tag)
    name = await check_tag(db, changes.get("name"), changes.get("scope"), tag.id)
    if name is not None:
        tag.name = name
    if changes.get("colour"):
        tag.colour = changes["colour"]
    if "scope" in changes:
        tag.scope = changes["scope"]
    diff = history.diff_dicts(before, tag_snapshot(tag))
    if diff:
        await db.flush()
        if "name" in diff:
            await refresh_search_text(db, await tagged_assets(db, tag.id))
        await history.record(db, ctx, entity_type="tag", entity_id=tag.id, action="updated", diff=diff)
        stage_tag(db, ctx, "tag.updated", tag.id)
    return diff
