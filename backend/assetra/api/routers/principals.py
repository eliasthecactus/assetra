"""Principal directory for owner pickers (users, groups, service accounts)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select

from assetra.api.deps import Session, require
from assetra.api.schemas.assets import PrincipalList
from assetra.core.assets.filters import _like_escape
from assetra.core.models import Principal
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["principals"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]


def _ref(p: Principal) -> dict[str, Any]:
    return {"id": p.id, "display_name": p.display_name, "email": p.email, "kind": p.kind}


@router.get("/principals", response_model=PrincipalList, operation_id="principals_list")
async def principals_list(
    db: Session,
    ctx: Reader,
    q: Annotated[str | None, Query(max_length=200)] = None,
    kind: Literal["user", "group", "service"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ids: Annotated[
        str | None, Query(description="Comma-separated ids to resolve; ignores q and limit")
    ] = None,
) -> dict[str, Any]:
    if ids is not None:
        wanted = [i.strip() for i in ids.split(",") if i.strip()][:500]
        stmt = select(Principal).where(Principal.id.in_(wanted))
        if kind:
            stmt = stmt.where(Principal.kind == kind)
        rows = (await db.scalars(stmt)).all()
        by_id = {p.id: p for p in rows}
        return {"items": [_ref(by_id[i]) for i in dict.fromkeys(wanted) if i in by_id]}
    stmt = select(Principal).where(Principal.is_active.is_(True))
    if kind:
        stmt = stmt.where(Principal.kind == kind)
    if q and q.strip():
        pattern = f"%{_like_escape(q.strip())}%"
        stmt = stmt.where(
            or_(
                func.lower(Principal.display_name).like(pattern, escape="\\"),
                func.lower(Principal.email).like(pattern, escape="\\"),
                func.lower(Principal.username).like(pattern, escape="\\"),
            )
        )
    rows = (
        await db.scalars(stmt.order_by(func.lower(Principal.display_name), Principal.id).limit(limit))
    ).all()
    return {"items": [_ref(p) for p in rows]}
