"""Asset list queries: simple filters, filter expressions, free text, scopes, sort and keyset cursors."""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.assets import filters, search
from assetra.core.assets.service import CONFIDENTIAL_READ, dialect_name, read_filter
from assetra.core.errors import ValidationFailed
from assetra.core.models import Asset
from assetra.core.rbac import AuthContext
from assetra.core.types.registry import TypeRegistry, get_registry

DEFAULT_LIMIT = 50
MAX_LIMIT = 500
SORTS = (
    "name",
    "-name",
    "updated_at",
    "-updated_at",
    "created_at",
    "-created_at",
    "type_key",
    "status",
    "criticality",
)
DEFAULT_SORT = "name"
# Simple query parameters and the filter-expression field they map to.
SIMPLE_PARAMS = {
    "type": "type",
    "status": "status",
    "owner": "owner",
    "org_unit": "org_unit",
    "location": "location",
    "tag": "tag",
    "criticality": "criticality",
    "stale": "stale",
    "connector": "connector",
}


@dataclass
class AssetQuery:
    simple: dict[str, str] = field(default_factory=dict)  # type/status/... → value(s), comma separated
    attrs: dict[str, str] = field(default_factory=dict)  # attr.<f>=v
    q: str | None = None
    filter: str | None = None
    include_deleted: bool = False
    sort: str = DEFAULT_SORT
    limit: int = DEFAULT_LIMIT
    cursor: str | None = None


def query_from_params(params: Mapping[str, str], **known: Any) -> AssetQuery:
    """Build an ``AssetQuery`` from request query parameters (``attr.<f>`` keys are collected)."""
    simple = {k: v for k, v in known.items() if k in SIMPLE_PARAMS and v not in (None, "")}
    attrs = {k: v for k, v in params.items() if k.startswith("attr.") and len(k) > 5}
    return AssetQuery(
        simple=simple,
        attrs=attrs,
        q=known.get("q") or None,
        filter=known.get("filter") or None,
        include_deleted=bool(known.get("include_deleted")),
        sort=known.get("sort") or DEFAULT_SORT,
        limit=int(known.get("limit") or DEFAULT_LIMIT),
        cursor=known.get("cursor") or None,
    )


def compile_context(session: AsyncSession, ctx: AuthContext, reg: TypeRegistry) -> filters.CompileContext:
    return filters.CompileContext(
        registry=reg,
        dialect=dialect_name(session),
        principal_id=ctx.principal_id,
        allow_confidential=ctx.has_unscoped(CONFIDENTIAL_READ),
    )


def _param_predicate(
    cctx: filters.CompileContext, name: str, raw: str, *, split: bool = True
) -> ColumnElement[bool]:
    """Equality on ``name``; with ``split`` comma-separated values are alternatives (OR)."""
    values = [v.strip() for v in raw.split(",") if v.strip()] if split else [raw]
    if not values:
        return true()
    nodes = [filters.Cmp(name, ":", v, 0) for v in values]
    try:
        preds = [filters.compile_node(n, cctx) for n in nodes]
    except filters.FilterError as exc:
        message = exc.errors[0]["message"].rsplit(" at position", 1)[0] if exc.errors else exc.detail
        raise ValidationFailed(f"{name}: {message}", errors=[{"field": name, "message": message}]) from None
    return preds[0] if len(preds) == 1 else or_(*preds)


def conditions(
    session: AsyncSession, ctx: AuthContext, reg: TypeRegistry, query: AssetQuery
) -> list[ColumnElement[bool]]:
    """WHERE conditions for ``query`` incl. role scopes (``assets:read``) and soft-delete filtering."""
    cctx = compile_context(session, ctx, reg)
    conds: list[ColumnElement[bool]] = []
    scope = read_filter(ctx, reg)
    if scope is not None:
        conds.append(scope)
    if not query.include_deleted:
        conds.append(Asset.deleted_at.is_(None))
    for key, value in query.simple.items():
        conds.append(_param_predicate(cctx, SIMPLE_PARAMS[key], value))
    for key, value in query.attrs.items():
        conds.append(_param_predicate(cctx, key, value, split=False))
    if query.q:
        conds.append(search.match_predicate(cctx.dialect, query.q))
    if query.filter:
        conds.append(filters.compile_filter(query.filter, cctx))
    return conds


# -- sorting and cursors ------------------------------------------------------------------


def _sort_column(key: str) -> ColumnElement[Any]:
    match key:
        case "name":
            return func.lower(Asset.name)
        case "updated_at":
            return Asset.updated_at  # type: ignore[return-value]
        case "created_at":
            return Asset.created_at  # type: ignore[return-value]
        case "type_key":
            return Asset.type_key  # type: ignore[return-value]
        case "status":
            return Asset.status  # type: ignore[return-value]
        case "criticality":
            return filters._criticality_rank(Asset.criticality)
    raise AssertionError(key)


def _cursor_value(key: str, row: Asset) -> Any:
    match key:
        case "name":
            return row.name.lower()
        case "updated_at":
            return row.updated_at.isoformat()
        case "created_at":
            return row.created_at.isoformat()
        case "type_key":
            return row.type_key
        case "status":
            return row.status
        case "criticality":
            return filters.CRITICALITY.index(row.criticality) + 1 if row.criticality else 0
    raise AssertionError(key)


def encode_cursor(value: Any, last_id: str) -> str:
    raw = json.dumps([value, last_id], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[Any, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value, last_id = json.loads(raw)
        if not isinstance(last_id, str):
            raise ValueError
    except (ValueError, binascii.Error, TypeError):
        raise ValidationFailed(
            "invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}]
        ) from None
    return value, last_id


def apply_sort(stmt: Select[Any], query: AssetQuery) -> Select[Any]:
    if query.sort not in SORTS:
        raise ValidationFailed(
            "invalid sort", errors=[{"field": "sort", "message": f"must be one of: {', '.join(SORTS)}"}]
        )
    desc = query.sort.startswith("-")
    key = query.sort.lstrip("-")
    col = _sort_column(key)
    if query.cursor:
        value, last_id = decode_cursor(query.cursor)
        if key in ("updated_at", "created_at"):
            try:
                value = datetime.fromisoformat(str(value))
            except ValueError:
                raise ValidationFailed(
                    "invalid cursor", errors=[{"field": "cursor", "message": "invalid cursor"}]
                ) from None
        if desc:
            stmt = stmt.where(or_(col < value, and_(col == value, Asset.id < last_id)))
        else:
            stmt = stmt.where(or_(col > value, and_(col == value, Asset.id > last_id)))
    if desc:
        return stmt.order_by(col.desc(), Asset.id.desc())
    return stmt.order_by(col.asc(), Asset.id.asc())


@dataclass
class AssetPage:
    rows: Sequence[Asset]
    next_cursor: str | None
    total: int


async def list_assets(session: AsyncSession, ctx: AuthContext, query: AssetQuery) -> AssetPage:
    if not 1 <= query.limit <= MAX_LIMIT:
        raise ValidationFailed(
            "invalid limit", errors=[{"field": "limit", "message": f"must be between 1 and {MAX_LIMIT}"}]
        )
    reg = await get_registry(session)
    conds = conditions(session, ctx, reg, query)
    total = int(await session.scalar(select(func.count()).select_from(Asset).where(*conds)) or 0)
    stmt = apply_sort(select(Asset).where(*conds), query).limit(query.limit + 1)
    rows = list((await session.scalars(stmt)).all())
    next_cursor = None
    if len(rows) > query.limit:
        rows = rows[: query.limit]
        last = rows[-1]
        next_cursor = encode_cursor(_cursor_value(query.sort.lstrip("-"), last), last.id)
    return AssetPage(rows=rows, next_cursor=next_cursor, total=total)
