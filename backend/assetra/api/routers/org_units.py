"""Org units (departments, sites, cost centres): list with ``assets:read``, edit with ``org:write``."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import Session, WriteSession, require
from assetra.api.idempotency import Idem, finish
from assetra.api.schemas.assets import OrgUnitCreate, OrgUnitList, OrgUnitOut, OrgUnitPatch
from assetra.core import events, history
from assetra.core.errors import Conflict, NotFound, ValidationFailed
from assetra.core.models import Asset, OrgUnit, Principal, RoleAssignment
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["org-units"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]
OrgWriter = Annotated[AuthContext, Depends(require("org:write"))]


def _out(o: OrgUnit) -> dict[str, Any]:
    return {"id": o.id, "name": o.name, "kind": o.kind, "parent_id": o.parent_id}


async def _check_parent(db: AsyncSession, unit_id: str | None, parent_id: str | None) -> None:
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


async def _check_name(db: AsyncSession, name: str, parent_id: str | None, self_id: str | None) -> None:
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


def _stage(db: AsyncSession, ctx: AuthContext, name: str, unit_id: str) -> None:
    events.stage(db, events.DomainEvent(name, {"org_unit_id": unit_id}, ctx.principal_id, ctx.source))


@router.get("/org-units", response_model=OrgUnitList, operation_id="org_units_list")
async def org_units_list(db: Session, ctx: Reader) -> dict[str, Any]:
    rows = (await db.scalars(select(OrgUnit).order_by(func.lower(OrgUnit.name)))).all()
    return {"items": [_out(o) for o in rows]}


@router.post("/org-units", status_code=201, response_model=OrgUnitOut, operation_id="org_units_create")
async def org_units_create(body: OrgUnitCreate, db: WriteSession, ctx: OrgWriter, idem: Idem) -> Any:
    if idem and (replay := await idem.replay(db)):
        return replay
    name = " ".join(body.name.split())
    await _check_parent(db, None, body.parent_id)
    await _check_name(db, name, body.parent_id, None)
    unit = OrgUnit(name=name, kind=body.kind, parent_id=body.parent_id)
    db.add(unit)
    await db.flush()
    await history.record(
        db,
        ctx,
        entity_type="org_unit",
        entity_id=unit.id,
        action="created",
        diff=history.diff_dicts({}, {k: v for k, v in _out(unit).items() if k != "id"}),
    )
    _stage(db, ctx, "org_unit.created", unit.id)
    return await finish(db, idem, OrgUnitOut.model_validate(_out(unit)).model_dump(mode="json"), status=201)


@router.patch("/org-units/{unit_id}", response_model=OrgUnitOut, operation_id="org_units_update")
async def org_units_update(unit_id: str, body: OrgUnitPatch, db: WriteSession, ctx: OrgWriter) -> Any:
    unit = await db.get(OrgUnit, unit_id)
    if unit is None:
        raise NotFound(f"org unit {unit_id} not found")
    changes = body.model_dump(exclude_unset=True)
    before = {k: v for k, v in _out(unit).items() if k != "id"}
    if "parent_id" in changes:
        await _check_parent(db, unit.id, changes["parent_id"])
        unit.parent_id = changes["parent_id"]
    if changes.get("name"):
        unit.name = " ".join(changes["name"].split())
    if changes.get("kind"):
        unit.kind = changes["kind"]
    if "name" in changes or "parent_id" in changes:
        await _check_name(db, unit.name, unit.parent_id, unit.id)
    diff = history.diff_dicts(before, {k: v for k, v in _out(unit).items() if k != "id"})
    if diff:
        await db.flush()
        await history.record(db, ctx, entity_type="org_unit", entity_id=unit.id, action="updated", diff=diff)
        _stage(db, ctx, "org_unit.updated", unit.id)
    return await finish(db, None, OrgUnitOut.model_validate(_out(unit)).model_dump(mode="json"))


@router.delete("/org-units/{unit_id}", status_code=204, operation_id="org_units_delete")
async def org_units_delete(unit_id: str, db: WriteSession, ctx: OrgWriter) -> Response:
    unit = await db.get(OrgUnit, unit_id)
    if unit is None:
        raise NotFound(f"org unit {unit_id} not found")
    uses = {
        "assets": await db.scalar(
            select(func.count()).select_from(Asset).where(Asset.org_unit_id == unit_id)
        ),
        "principals": await db.scalar(
            select(func.count()).select_from(Principal).where(Principal.org_unit_id == unit_id)
        ),
        "child units": await db.scalar(
            select(func.count()).select_from(OrgUnit).where(OrgUnit.parent_id == unit_id)
        ),
    }
    scoped = [
        ra.id
        for ra in (await db.scalars(select(RoleAssignment).where(RoleAssignment.scope.is_not(None)))).all()
        if unit_id in ((ra.scope or {}).get("org_units") or [])
    ]
    if scoped:
        uses["role scopes"] = len(scoped)
    used = {k: int(v or 0) for k, v in uses.items() if v}
    if used:
        detail = ", ".join(f"{n} {k}" for k, n in used.items())
        raise Conflict(f"org unit is in use ({detail}), including deleted assets", usage=used)
    snapshot = {k: v for k, v in _out(unit).items() if k != "id"}
    await db.delete(unit)
    await db.flush()
    await history.record(
        db,
        ctx,
        entity_type="org_unit",
        entity_id=unit_id,
        action="deleted",
        diff=history.diff_dicts(snapshot, {}),
    )
    _stage(db, ctx, "org_unit.deleted", unit_id)
    await finish(db, None, None)
    return Response(status_code=204)
