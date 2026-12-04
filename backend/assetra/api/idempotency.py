"""``Idempotency-Key`` support for POST endpoints and the shared "commit and respond" step of writes.

A replay with the same key and the same request returns the stored response; the same key with a
different request is a 409. Keys are per principal and kept for 24 hours.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, Header, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.api.deps import CurrentUser
from assetra.core import events
from assetra.core.db import utcnow
from assetra.core.errors import Conflict, ValidationFailed
from assetra.core.models import IdempotencyKey
from assetra.core.rbac import AuthContext

RETENTION = timedelta(hours=24)
MAX_KEY_LENGTH = 200


class Idempotency:
    def __init__(self, key: str, principal: str, method: str, path: str, request_hash: str) -> None:
        self.key = key
        self.principal = principal
        self.method = method
        self.path = path
        self.request_hash = request_hash

    async def replay(self, db: AsyncSession) -> Response | None:
        row = await db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.key == self.key,
                IdempotencyKey.principal_id == self.principal,
                IdempotencyKey.created_at >= utcnow() - RETENTION,
            )
        )
        if row is None:
            return None
        if row.request_hash != self.request_hash or row.method != self.method or row.path != self.path:
            raise Conflict("Idempotency-Key was already used for a different request")
        stored = row.response or {}
        return JSONResponse(
            stored.get("body"),
            status_code=row.status_code,
            headers={**stored.get("headers", {}), "Idempotent-Replayed": "true"},
        )

    async def store(self, db: AsyncSession, status: int, body: Any, headers: dict[str, str]) -> None:
        await db.execute(
            delete(IdempotencyKey).where(
                IdempotencyKey.principal_id == self.principal,
                IdempotencyKey.created_at < utcnow() - RETENTION,
            )
        )
        existing = await db.get(IdempotencyKey, (self.key, self.principal))
        if existing is not None:  # expired entry with the same key
            await db.delete(existing)
            await db.flush()
        db.add(
            IdempotencyKey(
                key=self.key,
                principal_id=self.principal,
                method=self.method,
                path=self.path,
                request_hash=self.request_hash,
                status_code=status,
                response={"body": body, "headers": headers},
                created_at=utcnow(),
            )
        )


IdempotencyKeyHeader = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        description="Replays with the same key and request return the stored response.",
    ),
]


def build_idempotency(
    request: Request, ctx: AuthContext, idempotency_key: str | None, body: bytes
) -> Idempotency | None:
    """``Idempotency`` for this request (``body``: the bytes that identify the request), or None."""
    if idempotency_key is None:
        return None
    key = idempotency_key.strip()
    if not key or len(key) > MAX_KEY_LENGTH:
        raise ValidationFailed(
            "invalid Idempotency-Key",
            errors=[{"field": "Idempotency-Key", "message": f"1 to {MAX_KEY_LENGTH} characters"}],
        )
    digest = hashlib.sha256()
    for part in (request.method.encode(), request.url.path.encode(), request.url.query.encode(), body):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    principal = ctx.principal_id or f"system:{ctx.display_name}"[:36]
    return Idempotency(key, principal, request.method, request.url.path, digest.hexdigest())


async def get_idempotency(
    request: Request, ctx: CurrentUser, idempotency_key: IdempotencyKeyHeader = None
) -> Idempotency | None:
    """Dependency for JSON POST endpoints (the raw body identifies the request)."""
    if idempotency_key is None:
        return None
    return build_idempotency(request, ctx, idempotency_key, await request.body())


Idem = Annotated[Idempotency | None, Depends(get_idempotency)]


async def finish(
    db: AsyncSession,
    idem: Idempotency | None,
    body: Any,
    *,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Store the idempotent response (same transaction), commit, publish events, respond."""
    headers = headers or {}
    if idem is not None:
        await idem.store(db, status, body, headers)
    try:
        await events.commit(db)
    except IntegrityError:
        events.discard(db)
        await db.rollback()
        if idem is not None:
            raise Conflict("a request with this Idempotency-Key is already being processed") from None
        raise
    return JSONResponse(body, status_code=status, headers=headers)


def etag(version: int) -> str:
    return f'"{version}"'
