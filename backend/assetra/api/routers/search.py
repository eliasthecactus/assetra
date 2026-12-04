"""Global search (command palette): prefix match over names and searchable attributes, ranked."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from assetra.api.deps import Session, require
from assetra.api.schemas.assets import SearchResult
from assetra.core.assets import search as search_adapter
from assetra.core.assets.service import dialect_name, read_filter
from assetra.core.models import Asset
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import get_registry

router = APIRouter(tags=["search"])

Reader = Annotated[AuthContext, Depends(require("assets:read"))]


@router.get("/search", response_model=SearchResult, operation_id="search_assets")
async def search_assets(
    db: Session,
    ctx: Reader,
    q: Annotated[str, Query(max_length=500)] = "",
    types: Annotated[str | None, Query(description="Comma-separated type keys (subtypes included)")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    reg = await get_registry(db)
    ranked = search_adapter.ranked_select(dialect_name(db), q)
    if ranked is None:
        return {"items": []}
    stmt, rank = ranked
    stmt = stmt.where(Asset.deleted_at.is_(None))
    scope = read_filter(ctx, reg)
    if scope is not None:
        stmt = stmt.where(scope)
    if types:
        keys = [t.strip() for t in types.split(",") if t.strip()]
        stmt = stmt.where(Asset.type_key.in_(sorted(reg.expand_types(keys))))
    rows = (await db.execute(stmt.order_by(rank, Asset.name).limit(limit))).all()
    items = []
    for row in rows:
        asset: Asset = row[0]
        info = reg.types.get(asset.type_key)
        items.append(
            {
                "id": asset.id,
                "name": asset.name,
                "type_key": asset.type_key,
                "type_name": info.name if info else asset.type_key,
                "status": asset.status,
                "snippet": search_adapter.snippet(asset.search_text, q),
            }
        )
    return {"items": items}
