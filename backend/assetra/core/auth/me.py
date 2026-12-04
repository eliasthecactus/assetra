"""The ``Me`` document: who the caller is and what they may do."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.config import Settings
from assetra.core.auth.grants import assignments_for, grants_for
from assetra.core.auth.reauth import reauth_valid_until
from assetra.core.auth.sessions import IssuedSession
from assetra.core.errors import Unauthorized
from assetra.core.models import Principal
from assetra.core.modules import ModuleManager
from assetra.core.rbac import CORE_PERMISSIONS, AuthContext


async def build_me(
    db: AsyncSession, ctx: AuthContext, settings: Settings, modules: ModuleManager
) -> dict[str, Any]:
    if ctx.principal_id is None:
        raise Unauthorized("authentication required")
    principal = await db.get(Principal, ctx.principal_id)
    if principal is None:
        raise Unauthorized("authentication required")
    catalog = modules.all_permissions(CORE_PERMISSIONS)
    return {
        "id": principal.id,
        "kind": "service" if principal.kind == "service" else "user",
        "display_name": principal.display_name,
        "email": principal.email,
        "username": principal.username,
        "auth_source": ctx.auth_source or principal.idp,
        "permissions": ctx.effective_permissions(catalog),
        "roles": [a.as_dict() for a in await assignments_for(db, principal.id)],
        "is_break_glass": principal.is_break_glass,
        "totp_enabled": principal.totp_enabled,
        "reauth_valid_until": reauth_valid_until(ctx, settings),
    }


async def context_for_session(db: AsyncSession, principal: Principal, issued: IssuedSession) -> AuthContext:
    """``AuthContext`` for a session created in this request (login, setup verify, OIDC)."""
    await db.flush()
    return AuthContext(
        principal_id=principal.id,
        display_name=principal.display_name,
        kind=principal.kind,
        source="ui",
        grants=await grants_for(db, principal.id),
        session_id=issued.row.id,
        auth_source=issued.row.auth_source,
        reauth_at=issued.row.reauth_at,
        is_break_glass=principal.is_break_glass,
    )
