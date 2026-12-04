"""API tokens: ``ast_`` prefixed (secret scanning), SHA-256 at rest, scoped, expiring, revocable."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.db import utcnow
from assetra.core.errors import Forbidden, ValidationFailed
from assetra.core.models import ApiToken, Principal
from assetra.core.rbac import ADMIN_WILDCARD, AuthContext

TOKEN_PREFIX = "ast_"  # noqa: S105 (not a secret)  # nosec B105
_DISPLAY_PREFIX_LEN = 12  # "ast_" + 8 chars
_TOUCH_INTERVAL = timedelta(seconds=60)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


@dataclass(frozen=True)
class IssuedToken:
    token: str
    row: ApiToken


def validate_scopes(scopes: list[str], catalog: dict[str, str]) -> list[str]:
    cleaned = sorted({s.strip() for s in scopes if s.strip()})
    if not cleaned:
        raise ValidationFailed(
            "at least one scope is required", errors=[{"field": "scopes", "message": "empty"}]
        )
    unknown = [s for s in cleaned if s != ADMIN_WILDCARD and s not in catalog]
    if unknown:
        raise ValidationFailed(
            f"unknown scopes: {', '.join(unknown)}",
            errors=[{"field": "scopes", "message": f"unknown permission {s!r}"} for s in unknown],
        )
    return cleaned


def check_subset_of_owner(scopes: list[str], owner: AuthContext) -> None:
    """Personal token scopes must be held by the owner (in at least one role scope)."""
    missing = [s for s in scopes if not owner.has(s)]
    if missing:
        raise Forbidden(f"token scopes exceed your permissions: {', '.join(missing)}", missing=missing)


async def issue(
    db: AsyncSession, principal: Principal, *, name: str, scopes: list[str], expires_in_days: int
) -> IssuedToken:
    token = generate()
    now = utcnow()
    row = ApiToken(
        principal_id=principal.id,
        name=name,
        prefix=token[:_DISPLAY_PREFIX_LEN],
        token_hash=hash_token(token),
        scopes=scopes,
        expires_at=now + timedelta(days=expires_in_days),
        created_at=now,
    )
    db.add(row)
    await db.flush()
    return IssuedToken(token, row)


async def lookup(db: AsyncSession, token: str) -> tuple[ApiToken, Principal] | None:
    """Active token and its owner, or None (unknown, revoked, expired, owner inactive)."""
    if not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        return None
    found = (
        await db.execute(
            select(ApiToken, Principal)
            .join(Principal, Principal.id == ApiToken.principal_id)
            .where(ApiToken.token_hash == hash_token(token))
        )
    ).first()
    if found is None:
        return None
    row, owner = found
    now = utcnow()
    if row.revoked_at is not None or (row.expires_at is not None and row.expires_at <= now):
        return None
    if not owner.is_active:
        return None
    if row.last_used_at is None or now - row.last_used_at >= _TOUCH_INTERVAL:
        row.last_used_at = now
    return row, owner


async def list_for(db: AsyncSession, principal_id: str) -> list[ApiToken]:
    return list(
        (
            await db.scalars(
                select(ApiToken)
                .where(ApiToken.principal_id == principal_id)
                .order_by(ApiToken.created_at.desc())
            )
        ).all()
    )
