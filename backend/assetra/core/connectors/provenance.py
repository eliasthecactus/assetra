"""Asset provenance: connector links of an asset and field locks (``/assets/{id}/sources``, ``/locks``)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, events, history
from assetra.core.assets import service as asset_service
from assetra.core.connectors.runs import link_out
from assetra.core.errors import Conflict, ValidationFailed
from assetra.core.models import Asset, AttributeSource, ConnectorInstance, ConnectorLink
from assetra.core.rbac import AuthContext
from assetra.core.types.fields import is_empty
from assetra.core.types.registry import get_registry

if TYPE_CHECKING:
    from assetra.core.modules import ModuleManager

REASON_MAX = 4000


async def asset_sources(
    session: AsyncSession, ctx: AuthContext, mm: ModuleManager, asset_id: str
) -> dict[str, Any]:
    row = await asset_service.load_asset(session, ctx, asset_id)
    pairs = (
        await session.execute(
            select(ConnectorLink, ConnectorInstance)
            .join(ConnectorInstance, ConnectorInstance.id == ConnectorLink.instance_id)
            .where(ConnectorLink.asset_id == row.id)
        )
    ).all()
    pairs = sorted(pairs, key=lambda p: (p[1].name.lower(), p[0].type_key, p[0].external_id))
    links = [link_out(link, inst, mm) for link, inst in pairs]
    flags = await asset_service.stale_flags(session, [row.id])
    fields = (await asset_service.field_provenance(session, [row.id])).get(row.id, {})
    return {"stale": flags.get(row.id, False), "links": links, "fields": fields}


def _lockable(reg: Any, row: Asset) -> set[str]:
    return set(asset_service.CORE_KEYS) | reg.lineage_field_names(row.type_key)


def _value(row: Asset, key: str) -> Any:
    if key in asset_service.CORE_KEYS:
        return getattr(row, key)
    return (row.attributes or {}).get(key)


async def change_locks(
    session: AsyncSession,
    ctx: AuthContext,
    asset_id: str,
    *,
    lock: Sequence[str] | None,
    unlock: Sequence[str] | None,
    reason: str | None,
) -> Asset:
    reg = await get_registry(session)
    row = await asset_service.load_asset(session, ctx, asset_id, reg=reg, for_update=True)
    lock_keys = list(dict.fromkeys(lock or []))
    unlock_keys = list(dict.fromkeys(unlock or []))
    errors: list[dict[str, Any]] = []
    if not lock_keys and not unlock_keys:
        errors.append({"field": "lock", "message": "lock or unlock must name at least one field"})
    both = set(lock_keys) & set(unlock_keys)
    if both:
        errors.append(
            {"field": "unlock", "message": f"fields both locked and unlocked: {', '.join(sorted(both))}"}
        )
    lockable = _lockable(reg, row)
    for name, keys in (("lock", lock_keys), ("unlock", unlock_keys)):
        bad = [k for k in keys if k not in lockable]
        if bad:
            errors.append({"field": name, "message": f"not lockable on this type: {', '.join(bad)}"})
    if reason is not None and len(reason) > REASON_MAX:
        errors.append({"field": "reason", "message": f"must be at most {REASON_MAX} characters"})
    if errors:
        raise ValidationFailed("invalid lock change", errors=errors)
    if row.deleted_at is not None:
        raise Conflict("asset is deleted; restore it first")
    asset_service._require_scope(
        ctx, reg, "assets:write", row.type_key, asset_service.AssetState.of(row), "before the change"
    )
    rows = {
        r.field: r
        for r in (
            await session.scalars(select(AttributeSource).where(AttributeSource.asset_id == row.id))
        ).all()
    }
    now = clock.now()
    locked: list[str] = []
    unlocked: list[str] = []
    for key in lock_keys:
        src = rows.get(key)
        if src is not None and src.locked:
            continue
        if src is None:
            src = AttributeSource(asset_id=row.id, field=key, source=ctx.source, observed_at=now)
            session.add(src)
        src.locked = True
        src.locked_by = ctx.principal_id
        src.locked_at = now
        src.lock_reason = reason
        locked.append(key)
    for key in unlock_keys:
        src = rows.get(key)
        if src is None or not src.locked:
            continue
        if is_empty(_value(row, key)):
            await session.delete(src)  # the row only carried the lock
        else:
            src.locked = False
            src.locked_by = None
            src.locked_at = None
            src.lock_reason = None
        unlocked.append(key)
    if not locked and not unlocked:
        return row
    await session.flush()
    for action, keys in (("fields_locked", locked), ("fields_unlocked", unlocked)):
        if keys:
            await history.record(
                session,
                ctx,
                entity_type="asset",
                entity_id=row.id,
                asset_id=row.id,
                action=action,
                diff={"fields": sorted(keys)},
                reason=reason,
            )
    # Locks change what a run may write: the unchanged-object shortcut must not skip this asset next time.
    await session.execute(
        update(ConnectorLink)
        .where(ConnectorLink.asset_id == row.id)
        .values(asset_version=None)
        .execution_options(synchronize_session=False)
    )
    events.stage(
        session,
        events.DomainEvent(
            name="asset.locks_changed",
            payload={
                "asset_id": row.id,
                "type_key": row.type_key,
                "locked": sorted(locked),
                "unlocked": sorted(unlocked),
            },
            actor_id=ctx.principal_id,
            source=ctx.source,
        ),
    )
    return row
