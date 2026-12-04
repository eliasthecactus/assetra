"""Auth events: history rows with ``entity_type='auth'`` plus a staged ``auth.<action>`` domain event."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import events, history
from assetra.core.models import Principal
from assetra.core.rbac import AuthContext


def actor(principal: Principal, *, source: str = "ui", auth_source: str | None = None) -> AuthContext:
    """Attribution context for events caused by ``principal`` before it holds a session (no grants)."""
    return AuthContext(
        principal_id=principal.id,
        display_name=principal.display_name,
        kind=principal.kind,
        source=source,
        auth_source=auth_source or principal.idp,
        is_break_glass=principal.is_break_glass,
    )


def anonymous(name: str = "anonymous", source: str = "ui") -> AuthContext:
    return AuthContext(principal_id=None, display_name=name, kind="anonymous", source=source)


async def record(
    session: AsyncSession,
    ctx: AuthContext,
    action: str,
    *,
    subject_id: str | None = None,
    diff: dict[str, Any] | None = None,
    severity: str = "info",
    reason: str | None = None,
    entity_type: str = "auth",
) -> None:
    await history.record(
        session,
        ctx,
        entity_type=entity_type,
        entity_id=subject_id,
        action=action,
        diff=diff or {},
        severity=severity,
        reason=reason,
    )
    events.stage(
        session,
        events.DomainEvent(
            name=f"{entity_type}.{action}",
            payload={"subject_id": subject_id, "severity": severity, **(diff or {})},
            actor_id=ctx.principal_id,
            source=ctx.source,
        ),
    )
