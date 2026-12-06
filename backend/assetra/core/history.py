"""Append-only, hash-chained change history (also the audit log).

hash = sha256(prev_hash || canonical_json(event fields)). Rows are only ever inserted. Writers are
serialised so the chain stays linear: SQLite via ``Database.write_session`` (single writer), PostgreSQL
via a transaction-scoped advisory lock taken before reading the chain head.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.db import utcnow
from assetra.core.models import ChangeEvent
from assetra.core.rbac import AuthContext

GENESIS_HASH = "0" * 64
_ADVISORY_LOCK_ID = 0x41535354  # "ASST"
_HEAD = "assetra_history_head"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def compute_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + _canonical(fields)).encode()).hexdigest()


def _hashed_fields(ev: ChangeEvent) -> dict[str, Any]:
    """Hashed content. ``context`` (since 1.2) is included only when set, so older rows hash as before."""
    fields: dict[str, Any] = {
        "entity_type": ev.entity_type,
        "entity_id": ev.entity_id,
        "asset_id": ev.asset_id,
        "actor_id": ev.actor_id,
        "actor_name": ev.actor_name,
        "source": ev.source,
        "action": ev.action,
        "severity": ev.severity,
        "diff": ev.diff,
        "reason": ev.reason,
        "token_id": ev.token_id,
        "at": ev.at.isoformat(),
    }
    if ev.context is not None:
        fields["context"] = ev.context
    return fields


async def _chain_head(session: AsyncSession) -> str:
    head: str | None = session.info.get(_HEAD)
    if head is not None:
        return head
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _ADVISORY_LOCK_ID})
    last = await session.scalar(select(ChangeEvent.hash).order_by(ChangeEvent.id.desc()).limit(1))
    return last or GENESIS_HASH


async def record(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    entity_type: str,
    action: str,
    entity_id: str | None = None,
    asset_id: str | None = None,
    diff: dict[str, Any] | None = None,
    reason: str | None = None,
    source: str | None = None,
    severity: str = "info",
    at: datetime | None = None,
    context: dict[str, Any] | None = None,
) -> ChangeEvent:
    """Append one event in the caller's transaction. ``source`` defaults to ``ctx.source``.

    ``context`` (since 1.2) links the event to a connector run, proposal or job run; it is hash-chained.
    """
    prev = await _chain_head(session)
    ev = ChangeEvent(
        entity_type=entity_type,
        entity_id=entity_id,
        asset_id=asset_id,
        actor_id=ctx.principal_id,
        actor_name=ctx.display_name,
        source=source or ctx.source,
        action=action,
        severity=severity,
        diff=diff or {},
        reason=reason,
        token_id=ctx.token_id,
        prev_hash=prev,
        at=at or utcnow(),
        context=context or None,
    )
    ev.hash = compute_hash(prev, _hashed_fields(ev))
    session.add(ev)
    session.info[_HEAD] = ev.hash
    _reset_head_on_end(session)
    return ev


def _reset_head_on_end(session: AsyncSession) -> None:
    from sqlalchemy import event

    sync = session.sync_session
    if sync.info.get("assetra_history_listener"):
        return
    sync.info["assetra_history_listener"] = True

    @event.listens_for(sync, "after_commit")
    def _after_commit(s: Any) -> None:
        s.info.pop(_HEAD, None)

    @event.listens_for(sync, "after_rollback")
    def _after_rollback(s: Any) -> None:
        s.info.pop(_HEAD, None)


def diff_dicts(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """{"field": {"old": x, "new": y}} for changed keys only."""
    out: dict[str, Any] = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old != new:
            out[key] = {"old": old, "new": new}
    return out


@dataclass
class VerifyResult:
    """``checked`` events verified up to the head (``last_*``: the newest verified event).

    The chain proves that no event was changed, inserted or removed *before* the head. Removing the newest
    events (tail truncation) leaves a valid shorter chain; it is only detectable by comparing the head with
    a copy kept outside the database (an earlier verify result, an exported audit log).
    """

    ok: bool
    checked: int
    first_bad_id: int | None = None
    problem: str | None = None
    last_id: int | None = None
    last_hash: str | None = None
    last_at: datetime | None = None


async def iter_events(session: AsyncSession, batch: int = 1000) -> AsyncIterator[ChangeEvent]:
    last_id = 0
    while True:
        rows = (
            await session.scalars(
                select(ChangeEvent).where(ChangeEvent.id > last_id).order_by(ChangeEvent.id).limit(batch)
            )
        ).all()
        if not rows:
            return
        for row in rows:
            yield row
        last_id = rows[-1].id


async def verify_chain(session: AsyncSession) -> VerifyResult:
    prev = GENESIS_HASH
    checked = 0
    last: ChangeEvent | None = None

    def result(ok: bool, bad: int | None = None, problem: str | None = None) -> VerifyResult:
        return VerifyResult(
            ok,
            checked,
            bad,
            problem,
            last_id=last.id if last else None,
            last_hash=last.hash if last else None,
            last_at=last.at if last else None,
        )

    async for ev in iter_events(session):
        if ev.prev_hash != prev:
            return result(False, ev.id, "prev_hash does not match previous event")
        if compute_hash(prev, _hashed_fields(ev)) != ev.hash:
            return result(False, ev.id, "hash does not match event content")
        prev = ev.hash
        checked += 1
        last = ev
    return result(True)
