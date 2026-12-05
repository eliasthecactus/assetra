"""Personal API tokens of the caller."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from assetra.api.deps import Session, WriteSession, get_rt, require
from assetra.api.schemas.auth import TokenCreate, TokenCreated, TokenList
from assetra.core import events
from assetra.core.auth import audit, tokens
from assetra.core.db import utcnow
from assetra.core.errors import Forbidden, NotFound, ValidationFailed
from assetra.core.models import ApiToken, Principal
from assetra.core.rbac import CORE_PERMISSIONS, AuthContext
from assetra.core.runtime import Runtime

router = APIRouter(prefix="/tokens", tags=["tokens"])

Rt = Annotated[Runtime, Depends(get_rt)]
TokenCtx = Annotated[AuthContext, Depends(require("tokens:manage"))]


def token_out(row: ApiToken) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "prefix": row.prefix,
        "scopes": list(row.scopes or []),
        "expires_at": row.expires_at,
        "last_used_at": row.last_used_at,
        "created_at": row.created_at,
        "revoked_at": row.revoked_at,
    }


@router.get("", response_model=TokenList, operation_id="tokens_list")
async def tokens_list(ctx: TokenCtx, db: Session) -> dict[str, Any]:
    if ctx.principal_id is None:
        raise Forbidden("personal tokens need a user")
    return {"items": [token_out(t) for t in await tokens.list_for(db, ctx.principal_id)]}


@router.post("", response_model=TokenCreated, status_code=201, operation_id="tokens_create")
async def tokens_create(body: TokenCreate, ctx: TokenCtx, db: WriteSession, rt: Rt) -> dict[str, Any]:
    if ctx.token_id is not None or ctx.session_id is None:
        raise Forbidden(
            "personal tokens can only be created from an interactive session; tokens cannot create tokens"
        )
    owner = await db.get(Principal, ctx.principal_id) if ctx.principal_id else None
    if owner is None or owner.kind != "user":
        raise ValidationFailed("personal tokens belong to users; use service accounts for automation")
    scopes = tokens.validate_scopes(body.scopes, rt.modules.all_permissions(CORE_PERMISSIONS))
    tokens.check_subset_of_owner(scopes, ctx)
    issued = await tokens.issue(
        db, owner, name=body.name, scopes=scopes, expires_in_days=body.expires_in_days
    )
    await audit.record(
        db,
        ctx,
        "token_created",
        subject_id=owner.id,
        diff={
            "token_id": issued.row.id,
            "name": body.name,
            "scopes": scopes,
            "expires_in_days": body.expires_in_days,
        },
    )
    await events.commit(db)
    return {**token_out(issued.row), "token": issued.token}


@router.delete("/{token_id}", status_code=204, response_class=Response, operation_id="tokens_revoke")
async def tokens_revoke(token_id: str, ctx: TokenCtx, db: WriteSession) -> Response:
    row = await db.get(ApiToken, token_id)
    if row is None or row.principal_id != ctx.principal_id:
        raise NotFound("token not found")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        await audit.record(
            db, ctx, "token_revoked", subject_id=row.principal_id, diff={"token_id": row.id, "name": row.name}
        )
        await events.commit(db)
    return Response(status_code=204)
