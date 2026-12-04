"""Grants of a principal: its role assignments plus those of the groups it belongs to."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.models import GroupMembership, Role, RoleAssignment
from assetra.core.rbac import Grant, Scope, permission_matches


@dataclass(frozen=True)
class AssignmentInfo:
    id: str
    role_key: str
    role_name: str
    scope: dict[str, Any] | None
    source: str
    permissions: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role_key": self.role_key,
            "role_name": self.role_name,
            "scope": self.scope,
            "source": self.source,
        }


async def assignments_for(session: AsyncSession, principal_id: str) -> list[AssignmentInfo]:
    groups = select(GroupMembership.group_id).where(GroupMembership.member_id == principal_id)
    rows = (
        await session.execute(
            select(RoleAssignment, Role)
            .join(Role, Role.key == RoleAssignment.role_key)
            .where(or_(RoleAssignment.principal_id == principal_id, RoleAssignment.principal_id.in_(groups)))
            .order_by(RoleAssignment.created_at, RoleAssignment.id)
        )
    ).all()
    out = []
    for ra, role in rows:
        scope = Scope.from_json(ra.scope)
        out.append(
            AssignmentInfo(
                id=ra.id,
                role_key=role.key,
                role_name=role.name,
                scope=scope.to_json() if scope else None,
                source=ra.source,
                permissions=tuple(role.permissions or ()),
            )
        )
    return out


def grants_from(assignments: Iterable[AssignmentInfo]) -> list[Grant]:
    return [
        Grant(frozenset(a.permissions), Scope.from_json(a.scope), role_key=a.role_key) for a in assignments
    ]


async def grants_for(session: AsyncSession, principal_id: str) -> list[Grant]:
    return grants_from(await assignments_for(session, principal_id))


def intersect_permissions(granted: Iterable[str], scopes: Iterable[str]) -> frozenset[str]:
    """Permissions allowed by both sets, honouring wildcards on either side.

    ``{"*"} ∩ {"assets:read"} = {"assets:read"}``; ``{"assets:read", "assets:write"} ∩ {"*"}`` keeps both.
    """
    granted = tuple(granted)
    out: set[str] = set()
    for s in scopes:
        for g in granted:
            if permission_matches(g, s):
                out.add(s)
            elif permission_matches(s, g):
                out.add(g)
    return frozenset(out)


def restrict_grants(grants: Iterable[Grant], scopes: Iterable[str]) -> list[Grant]:
    """Token rights: each owner grant narrowed to the token scopes (role scopes stay in force)."""
    scopes = tuple(scopes)
    out = []
    for g in grants:
        perms = intersect_permissions(g.permissions, scopes)
        if perms:
            out.append(Grant(perms, g.scope, role_key=g.role_key))
    return out
