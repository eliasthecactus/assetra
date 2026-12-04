"""Relation endpoints not nested under an asset."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from assetra.api.deps import WriteSession, require
from assetra.api.idempotency import finish
from assetra.core.assets import relations
from assetra.core.rbac import AuthContext

router = APIRouter(tags=["relations"])

Writer = Annotated[AuthContext, Depends(require("assets:read", "assets:write"))]


@router.delete("/relations/{relation_id}", status_code=204, operation_id="relations_delete")
async def relations_delete(
    relation_id: str,
    db: WriteSession,
    ctx: Writer,
    reason: Annotated[str | None, Query(max_length=2000)] = None,
) -> Response:
    await relations.delete_relation(db, ctx, relation_id, reason=reason)
    await finish(db, None, None)
    return Response(status_code=204)
