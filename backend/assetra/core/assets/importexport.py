"""CSV and JSON import/export of assets.

Export streams in batches; CSV cells that a spreadsheet would treat as a formula are prefixed with ``'``.
Import maps source columns to asset fields, runs every row through the asset service in one transaction
(dry run or apply) and reports per-row errors; applying is all or nothing.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import history
from assetra.core.assets import query as asset_query
from assetra.core.assets.service import (
    AssetState,
    WriteOptions,
    can_read_confidential,
    create_asset,
    dumps,
    patch_asset,
    read_filter,
    serialize_assets,
    source_key,
    state_diff,
)
from assetra.core.errors import AssetraError, ValidationFailed
from assetra.core.models import Asset, OrgUnit, Principal
from assetra.core.rbac import AuthContext
from assetra.core.types.fields import FieldDef, FieldError, coerce_value, format_value
from assetra.core.types.registry import TypeRegistry, get_registry

CORE_COLUMNS = ("id", "type_key", "name", "status", "owner", "org_unit", "location", "criticality", "tags")
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
IMPORT_TARGETS = ("id", "name", "status", "owner", "org_unit", "location", "criticality", "tags")
PREVIEW_ROWS = 100
_BATCH = 500

# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


def escape_cell(value: str) -> str:
    """Neutralise spreadsheet formulas (CSV injection)."""
    return "'" + value if value.startswith(FORMULA_PREFIXES) else value


def _csv_line(cells: Sequence[str]) -> str:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\r\n").writerow([escape_cell(c) for c in cells])
    return buf.getvalue()


async def _export_rows(
    session: AsyncSession, ctx: AuthContext, query: asset_query.AssetQuery
) -> AsyncIterator[list[Asset]]:
    reg = await get_registry(session)
    conds = asset_query.conditions(session, ctx, reg, query)
    last_id: str | None = None
    while True:
        stmt = select(Asset).where(*conds)
        if last_id is not None:
            stmt = stmt.where(Asset.id > last_id)
        rows = list((await session.scalars(stmt.order_by(Asset.id).limit(_BATCH))).all())
        if not rows:
            return
        yield rows
        last_id = rows[-1].id


def _attribute_columns(reg: TypeRegistry, type_keys: Sequence[str]) -> list[tuple[str, FieldDef]]:
    seen: dict[str, FieldDef] = {}
    for key in reg.tree_order(type_keys):
        for f in reg.effective_fields(key):
            seen.setdefault(f.name, f.definition)
    return list(seen.items())


async def export_assets(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    fmt: str,
    type_key: str | None = None,
    filter_expr: str | None = None,
    q: str | None = None,
) -> AsyncIterator[str]:
    """Stream assets visible to ``ctx`` as CSV or JSON text chunks (``fmt``: ``csv`` or ``json``).

    Confidential values are exported only where the caller may read them (empty/null otherwise).
    """
    if fmt not in ("csv", "json"):
        raise ValidationFailed(
            "invalid format", errors=[{"field": "format", "message": "must be csv or json"}]
        )
    reg = await get_registry(session)
    query = asset_query.AssetQuery(
        simple={"type": type_key} if type_key else {}, filter=filter_expr or None, q=q or None
    )
    conds = asset_query.conditions(session, ctx, reg, query)  # validates the filter before streaming

    if fmt == "json":
        yield "["
        first = True
        async for rows in _export_rows(session, ctx, query):
            for item in await serialize_assets(session, ctx, rows, reg):
                yield ("" if first else ",") + "\n" + dumps(item)
                first = False
        yield "\n]\n"
        return

    present = (await session.scalars(select(Asset.type_key).where(*conds).distinct())).all()
    attr_cols = _attribute_columns(
        reg, [*present, *([type_key] if type_key and type_key in reg.types else [])]
    )
    yield _csv_line([*CORE_COLUMNS, *(f"attr.{n}" for n, _ in attr_cols)])
    async for rows in _export_rows(session, ctx, query):
        items = await serialize_assets(session, ctx, rows, reg)
        for row, item in zip(rows, items, strict=True):
            owner = item["owner"]
            cells = [
                row.id,
                row.type_key,
                row.name,
                row.status,
                (owner["email"] or owner["id"]) if owner else "",
                item["org_unit"]["name"] if item["org_unit"] else "",
                item["location"]["name"] if item["location"] else "",
                row.criticality or "",
                ", ".join(t["name"] for t in item["tags"]),
            ]
            attrs = item["attributes"]
            cells.extend(format_value(fdef, attrs.get(name)) for name, fdef in attr_cols)
            yield _csv_line(cells)


async def count_export(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    type_key: str | None = None,
    filter_expr: str | None = None,
    q: str | None = None,
) -> int:
    """Number of assets ``export_assets`` returns for the same arguments."""
    reg = await get_registry(session)
    query = asset_query.AssetQuery(
        simple={"type": type_key} if type_key else {}, filter=filter_expr or None, q=q or None
    )
    conds = asset_query.conditions(session, ctx, reg, query)
    return int(await session.scalar(select(func.count()).select_from(Asset).where(*conds)) or 0)


async def record_export(
    session: AsyncSession,
    ctx: AuthContext,
    *,
    fmt: str,
    type_key: str | None,
    filter_expr: str | None,
    q: str | None,
    rows: int,
) -> None:
    """Audit an export (API, UI and CLI alike): who, format, selection and row count. Caller commits."""
    await history.record(
        session,
        ctx,
        entity_type="export",
        action="exported",
        diff={"format": fmt, "type": type_key, "filter": filter_expr, "q": q, "rows": rows},
    )


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


@dataclass
class ImportOptions:
    type_key: str
    fmt: Literal["csv", "json"]
    mapping: dict[str, str] | None = None
    mode: Literal["create", "upsert"] = "create"
    match_on: str | None = None
    dry_run: bool = True


@dataclass
class ImportResult:
    dry_run: bool
    total: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    preview: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def _unescape(value: Any) -> Any:
    """Reverse ``escape_cell`` so exported files import unchanged."""
    if (
        isinstance(value, str)
        and len(value) > 1
        and value[0] == "'"
        and value[1:].startswith(FORMULA_PREFIXES)
    ):
        return value[1:]
    return value


def parse_records(content: bytes, fmt: str) -> list[dict[str, Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationFailed(
            "file is not UTF-8", errors=[{"field": "file", "message": "must be UTF-8"}]
        ) from None
    if fmt == "json":
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise ValidationFailed("invalid JSON", errors=[{"field": "file", "message": str(exc)}]) from None
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            data = data["items"]
        if not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            raise ValidationFailed(
                "invalid JSON",
                errors=[{"field": "file", "message": "expected a list of objects or {items: [...]}"}],
            )
        return data
    sample = text[:4096]
    try:
        dialect: Any = csv.Sniffer().sniff(sample.splitlines()[0] if sample else ",", delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    if not reader.fieldnames:
        raise ValidationFailed("empty file", errors=[{"field": "file", "message": "no header row"}])
    return [{k.strip(): _unescape(v) for k, v in row.items() if k is not None} for row in reader]


def _default_target(column: str, reg: TypeRegistry, type_key: str) -> str:
    col = column.strip()
    if col in IMPORT_TARGETS or col.startswith("attr."):
        return col
    if col in reg.field_map(type_key):
        return f"attr.{col}"
    if col in ("owner_id", "org_unit_id", "location_id"):
        return col[: -len("_id")]
    return ""


def _check_mapping(reg: TypeRegistry, type_key: str, mapping: Mapping[str, str]) -> None:
    fields = reg.field_map(type_key)
    errors = []
    for column, target in mapping.items():
        if target == "" or target in IMPORT_TARGETS:
            continue
        if target.startswith("attr.") and target[5:] in fields:
            continue
        errors.append({"field": "mapping", "message": f"column {column!r}: unknown target {target!r}"})
    if errors:
        raise ValidationFailed("invalid mapping", errors=errors)


async def _resolve_principal(session: AsyncSession, value: str) -> str | None:
    pid = await session.scalar(
        select(Principal.id)
        .where(or_(Principal.id == value, func.lower(Principal.email) == value.lower()))
        .limit(1)
    )
    return pid


async def _resolve_org_unit(session: AsyncSession, value: str) -> str | None:
    ids = (
        await session.scalars(
            select(OrgUnit.id)
            .where(or_(OrgUnit.id == value, func.lower(OrgUnit.name) == value.lower()))
            .limit(2)
        )
    ).all()
    return ids[0] if len(ids) == 1 else None


async def _resolve_location(session: AsyncSession, reg: TypeRegistry, value: str) -> str | None:
    ids = (
        await session.scalars(
            select(Asset.id)
            .where(
                Asset.type_key.in_(sorted(reg.expand_types(["location"]))),
                Asset.deleted_at.is_(None),
                or_(Asset.id == value, func.lower(Asset.name) == value.lower()),
            )
            .limit(2)
        )
    ).all()
    return ids[0] if len(ids) == 1 else None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    s = value if isinstance(value, str) else str(value)
    s = s.strip()
    return s or None


async def _row_data(
    session: AsyncSession,
    reg: TypeRegistry,
    type_key: str,
    record: Mapping[str, Any],
    mapping: Mapping[str, str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Translate one source record into ``AssetCreate``-like data. Only mapped targets appear as keys."""
    fields = reg.field_map(type_key)
    data: dict[str, Any] = {}
    attributes: dict[str, Any] = {}
    errors: list[dict[str, Any]] = []
    for column, target in mapping.items():
        if not target or column not in record:
            continue
        raw = record[column]
        if target == "id":
            data["id"] = _text(raw)
        elif target in ("name", "status", "criticality"):
            data[target] = _text(raw)
        elif target == "tags":
            if isinstance(raw, list):
                data["tags"] = [str(t) for t in raw]
            else:
                data["tags"] = [t.strip() for t in (_text(raw) or "").split(",") if t.strip()]
        elif target in ("owner", "org_unit", "location"):
            value = raw.get("id") if isinstance(raw, dict) else _text(raw)
            if value is None:
                data[f"{target}_id"] = None
                continue
            if target == "owner":
                resolved = await _resolve_principal(session, value)
            elif target == "org_unit":
                resolved = await _resolve_org_unit(session, value)
            else:
                resolved = await _resolve_location(session, reg, value)
            if resolved is None:
                errors.append({"field": target, "message": f"{value!r} not found or ambiguous"})
            data[f"{target}_id"] = resolved
        elif target.startswith("attr."):
            name = target[5:]
            f = fields.get(name)
            if f is None:
                errors.append({"field": target, "message": "unknown field"})
                continue
            try:
                attributes[name] = coerce_value(f.definition, raw)
            except FieldError as exc:
                errors.append({"field": target, "message": str(exc)})
    if attributes:
        data["attributes"] = attributes
    return data, errors


async def _find_existing(
    session: AsyncSession,
    ctx: AuthContext,
    reg: TypeRegistry,
    type_key: str,
    match_on: str,
    data: Mapping[str, Any],
) -> Asset | Literal["ambiguous"] | None:
    """Live asset matching the row, among the assets the caller can read (``assets:read`` scopes).

    Assets outside the caller's read scope are invisible, exactly as ``GET /assets/{id}`` answers 404: they
    never match, so neither an "ambiguous match" nor a scope error reveals that they exist.
    """
    types = sorted(reg.expand_types([type_key]))
    stmt = select(Asset).where(Asset.type_key.in_(types), Asset.deleted_at.is_(None))
    visible = read_filter(ctx, reg)
    if visible is not None:
        stmt = stmt.where(visible)
    if match_on == "id":
        if not data.get("id"):
            return None
        stmt = stmt.where(Asset.id == data["id"])
    elif match_on == "name":
        if not data.get("name"):
            return None
        stmt = stmt.where(func.lower(Asset.name) == str(data["name"]).lower())
    else:
        name = match_on[5:]
        value = (data.get("attributes") or {}).get(name)
        if value is None:
            return None
        ftype = reg.field_map(type_key)[name].definition.type
        col: Any = (
            Asset.attributes[name].as_integer()
            if ftype == "int"
            else Asset.attributes[name].as_float()
            if ftype == "decimal"
            else Asset.attributes[name].as_string()
        )
        stmt = stmt.where(col == value)
    rows = (await session.scalars(stmt.limit(2))).all()
    if len(rows) > 1:
        return "ambiguous"
    return rows[0] if rows else None


def _check_match_on(reg: TypeRegistry, type_key: str, match_on: str | None, mode: str) -> str | None:
    if mode == "create":
        return None
    match_on = match_on or "id"
    if match_on in ("id", "name"):
        return match_on
    if match_on.startswith("attr."):
        f = reg.field_map(type_key).get(match_on[5:])
        if f is not None and f.definition.unique:
            return match_on
    raise ValidationFailed(
        "invalid match_on",
        errors=[{"field": "match_on", "message": "must be id, name or attr.<unique field>"}],
    )


def _preview_changes(diff: Mapping[str, Any], redact: set[str]) -> dict[str, Any]:
    out = {}
    for k, v in diff.items():
        if source_key(k) in redact and k.startswith("attributes."):
            out[k] = {"old": None, "new": None}
        else:
            out[k] = {"old": v["old"], "new": v["new"]}
    return out


async def import_assets(
    session: AsyncSession, ctx: AuthContext, content: bytes, opts: ImportOptions
) -> ImportResult:
    """Run the import in the caller's write session. Never commits.

    Dry run: the caller rolls back. Apply: raises ``ValidationFailed`` (``errors[].row``) when any row
    failed, so the caller rolls back; otherwise the caller commits. Rows are numbered from 1 (first data
    row; in a CSV file that is line 2).
    """
    reg = await get_registry(session)
    info = reg.types.get(opts.type_key)
    if info is None:
        raise ValidationFailed(
            "unknown type", errors=[{"field": "type_key", "message": f"unknown type {opts.type_key!r}"}]
        )
    match_on = _check_match_on(reg, opts.type_key, opts.match_on, opts.mode)
    records = parse_records(content, opts.fmt)
    columns: list[str] = []
    for r in records:
        for k in r:
            if k not in columns:
                columns.append(k)
    mapping = (
        {c: _default_target(c, reg, opts.type_key) for c in columns}
        if opts.mapping is None
        else {k: v.strip() for k, v in opts.mapping.items()}
    )
    _check_mapping(reg, opts.type_key, mapping)
    if "name" not in mapping.values() and opts.mode == "create":
        raise ValidationFailed(
            "mapping lacks a name column", errors=[{"field": "mapping", "message": "map a column to 'name'"}]
        )

    import_ctx = dataclasses.replace(ctx, source="import")
    result = ImportResult(dry_run=opts.dry_run, total=len(records))
    wopts = WriteOptions(perm="assets:import", source="import")
    confidential = reg.confidential_fields(opts.type_key)

    for index, record in enumerate(records, start=1):
        data, row_errors = await _row_data(session, reg, opts.type_key, record, mapping)
        action: str = "error"
        asset_id: str | None = None
        changes: dict[str, Any] = {}
        name = str(data.get("name") or "")
        if not row_errors:
            try:
                existing = (
                    await _find_existing(session, ctx, reg, opts.type_key, match_on, data)
                    if match_on
                    else None
                )
                if existing == "ambiguous":
                    raise ValidationFailed(
                        "ambiguous match", errors=[{"field": match_on, "message": "matches several assets"}]
                    )
                if match_on and data.get("id"):
                    # ``id`` only identifies an asset; it is never written
                    by_id = (
                        existing
                        if match_on == "id"
                        else await _find_existing(session, ctx, reg, opts.type_key, "id", data)
                    )
                    if by_id is None:
                        raise ValidationFailed(
                            "unknown id",
                            errors=[
                                {"field": "id", "message": f"no asset of type {opts.type_key!r} with this id"}
                            ],
                        )
                    if existing is not by_id:
                        raise ValidationFailed(
                            "id mismatch",
                            errors=[
                                {"field": "id", "message": f"does not match the asset found by {match_on}"}
                            ],
                        )
                if existing is None:
                    payload = {k: v for k, v in data.items() if k != "id"}
                    payload["type_key"] = opts.type_key
                    row = await create_asset(session, import_ctx, payload, wopts)
                    action, asset_id = "create", row.id
                    changes = state_diff(None, AssetState.of(row))
                    result.created += 1
                else:
                    before = AssetState.of(existing)
                    patch = {k: v for k, v in data.items() if k != "id"}
                    old_version = existing.version
                    row = await patch_asset(
                        session, import_ctx, existing.id, existing.version, patch, wopts, row=existing
                    )
                    asset_id, name = row.id, row.name
                    if row.version == old_version:
                        action = "unchanged"
                        result.unchanged += 1
                    else:
                        action = "update"
                        changes = state_diff(before, AssetState.of(row))
                        result.updated += 1
                if action != "error":
                    redact = set() if can_read_confidential(ctx, reg, row) else confidential
                    changes = _preview_changes(changes, redact)
            except AssetraError as exc:
                row_errors = list(exc.errors or [{"field": None, "message": exc.detail}])
        if row_errors:
            action = "error"
            result.failed += 1
            result.errors.extend(
                {"row": index, "field": e.get("field"), "message": e.get("message", "")} for e in row_errors
            )
        if len(result.preview) < PREVIEW_ROWS:
            result.preview.append(
                {"row": index, "action": action, "id": asset_id, "name": name, "changes": changes}
            )
    if not opts.dry_run and result.errors:
        raise ValidationFailed(
            f"{result.failed} of {result.total} rows failed; nothing was imported", errors=result.errors
        )
    return result
