"""Filter expression language (see docs/api-contract.md) → SQLAlchemy predicate on ``Asset``.

One parser for API, UI, saved views, MCP and AI. Attribute access uses JSON extraction that works on
SQLite (``json_extract``) and PostgreSQL (``->>``); list membership uses ``json_each`` / ``@>``.

Empty values: SQL comparisons with NULL are unknown, which would silently drop assets from ``!=`` and
``NOT``. Every negation therefore goes through ``_negate`` (unknown counts as "does not match", so the
negation includes assets whose field is empty), while positive comparisons (``=``, ``~``, ordering) never
match an empty field.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import (
    Boolean,
    ColumnElement,
    String,
    and_,
    case,
    cast,
    exists,
    false,
    func,
    literal,
    not_,
    or_,
    select,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

from assetra.core.assets import search
from assetra.core.errors import ValidationFailed
from assetra.core.models import Asset, AssetTag, OrgUnit, Principal, Tag
from assetra.core.types.fields import NUMERIC, FieldDef
from assetra.core.types.registry import TypeRegistry

CORE_FIELDS = (
    "type",
    "status",
    "name",
    "owner",
    "org_unit",
    "location",
    "criticality",
    "tag",
    "created_at",
    "updated_at",
    "stale",
    "connector",
)
OPERATORS = ("=", "!=", ">=", "<=", ">", "<", "~")
CRITICALITY = ("low", "medium", "high", "very_high")
KEYWORDS = ("AND", "OR", "NOT")


class FilterError(ValidationFailed):
    def __init__(self, message: str, pos: int) -> None:
        super().__init__(
            f"filter: {message} at position {pos}",
            errors=[{"field": "filter", "message": f"{message} at position {pos}"}],
            position=pos,
        )


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

TokKind = Literal["word", "string", "lparen", "rparen", "op", "colon", "eof"]


@dataclass(frozen=True)
class Tok:
    kind: TokKind
    value: str
    pos: int


_SPECIAL = set('()":=<>~')


def tokenize(src: str) -> list[Tok]:
    out: list[Tok] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
        elif c == "(":
            out.append(Tok("lparen", c, i))
            i += 1
        elif c == ")":
            out.append(Tok("rparen", c, i))
            i += 1
        elif c == ":":
            out.append(Tok("colon", c, i))
            i += 1
        elif c == '"':
            start = i
            i += 1
            buf: list[str] = []
            while i < n and src[i] != '"':
                if src[i] == "\\" and i + 1 < n:
                    i += 1
                buf.append(src[i])
                i += 1
            if i >= n:
                raise FilterError("unterminated string", start)
            i += 1
            out.append(Tok("string", "".join(buf), start))
        elif src.startswith(("!=", ">=", "<="), i):
            out.append(Tok("op", src[i : i + 2], i))
            i += 2
        elif c in "=<>~":
            out.append(Tok("op", c, i))
            i += 1
        else:
            start = i
            while i < n and not src[i].isspace() and src[i] not in _SPECIAL and not src.startswith("!=", i):
                i += 1
            out.append(Tok("word", src[start:i], start))
    out.append(Tok("eof", "", n))
    return out


# ---------------------------------------------------------------------------
# AST and parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class And:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Or:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Not:
    item: Node


@dataclass(frozen=True)
class Cmp:
    field: str
    op: str  # ":" or one of OPERATORS
    value: str
    pos: int


@dataclass(frozen=True)
class Has:
    field: str
    present: bool
    pos: int


@dataclass(frozen=True)
class Text:
    value: str
    pos: int


Node = And | Or | Not | Cmp | Has | Text


def _check_field(name: str, pos: int) -> str:
    if name in CORE_FIELDS:
        return name
    if name.startswith("attr.") and len(name) > 5:
        return name
    raise FilterError(f"unknown field {name!r}", pos)


class _Parser:
    def __init__(self, src: str) -> None:
        self.toks = tokenize(src)
        self.i = 0

    @property
    def cur(self) -> Tok:
        return self.toks[self.i]

    def peek(self, k: int = 1) -> Tok:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def take(self) -> Tok:
        t = self.toks[self.i]
        self.i += 1
        return t

    def is_kw(self, kw: str) -> bool:
        return self.cur.kind == "word" and self.cur.value == kw

    def parse(self) -> Node:
        if self.cur.kind == "eof":
            raise FilterError("empty expression", 0)
        node = self.parse_or()
        if self.cur.kind != "eof":
            raise FilterError(f"unexpected {self.cur.value!r}", self.cur.pos)
        return node

    def parse_or(self) -> Node:
        items = [self.parse_and()]
        while self.is_kw("OR"):
            self.take()
            items.append(self.parse_and())
        return items[0] if len(items) == 1 else Or(tuple(items))

    def _starts_unary(self) -> bool:
        t = self.cur
        if t.kind in ("lparen", "string"):
            return True
        return t.kind == "word" and t.value not in ("AND", "OR")

    def parse_and(self) -> Node:
        items = [self.parse_unary()]
        while True:
            if self.is_kw("AND"):
                self.take()
                items.append(self.parse_unary())
            elif self._starts_unary():
                items.append(self.parse_unary())
            else:
                break
        return items[0] if len(items) == 1 else And(tuple(items))

    def parse_unary(self) -> Node:
        t = self.cur
        if self.is_kw("NOT"):
            self.take()
            return Not(self.parse_unary())
        if t.kind == "lparen":
            self.take()
            node = self.parse_or()
            if self.cur.kind != "rparen":
                raise FilterError("expected ')'", self.cur.pos)
            self.take()
            return node
        return self.parse_term()

    def _value(self) -> Tok:
        t = self.cur
        if t.kind not in ("word", "string"):
            raise FilterError("expected a value", t.pos)
        return self.take()

    def parse_term(self) -> Node:
        t = self.cur
        if t.kind == "string":
            self.take()
            return Text(t.value, t.pos)
        if t.kind != "word":
            raise FilterError(f"unexpected {t.value or 'end of expression'!r}", t.pos)
        nxt = self.peek()
        if nxt.kind == "colon":
            self.take()
            self.take()
            if t.value in ("has", "missing"):
                f = self.cur
                if f.kind != "word":
                    raise FilterError("expected a field name", f.pos)
                self.take()
                return Has(_check_field(f.value, f.pos), t.value == "has", t.pos)
            name = _check_field(t.value, t.pos)
            return Cmp(name, ":", self._value().value, t.pos)
        if nxt.kind == "op":
            name = _check_field(t.value, t.pos)
            self.take()
            op = self.take().value
            return Cmp(name, op, self._value().value, t.pos)
        self.take()
        return Text(t.value, t.pos)


def parse(src: str) -> Node:
    return _Parser(src).parse()


# ---------------------------------------------------------------------------
# Compiler
# ---------------------------------------------------------------------------


@dataclass
class CompileContext:
    registry: TypeRegistry
    dialect: str
    principal_id: str | None
    allow_confidential: bool = True  # False: filtering on confidential attributes is refused
    location_alias: Any = field(default_factory=lambda: aliased(Asset, name="loc"))


AttrKind = Literal["string", "number", "bool", "list", "json"]


def _attr_kind(defs: list[FieldDef]) -> AttrKind:
    if not defs:
        return "string"
    if any(d.many or d.type == "multi_enum" for d in defs):
        return "list" if all(d.many or d.type == "multi_enum" for d in defs) else "json"
    if all(d.type in NUMERIC for d in defs):
        return "number"
    if all(d.type == "bool" for d in defs):
        return "bool"
    if any(d.type == "money" for d in defs):
        return "json"
    return "string"


def _json_path(name: str) -> str:
    return f'$."{name}"'


def _attr_text(name: str) -> ColumnElement[Any]:
    return Asset.attributes[name].as_string()


def _attr_number(ctx: CompileContext, name: str) -> ColumnElement[Any]:
    if ctx.dialect == "postgresql":
        return case(
            (func.jsonb_typeof(Asset.attributes[name]) == "number", Asset.attributes[name].as_float())
        )
    return case(
        (
            func.json_type(Asset.attributes, _json_path(name)).in_(("integer", "real")),
            func.json_extract(Asset.attributes, _json_path(name)),
        )
    )


def _attr_bool_is(ctx: CompileContext, name: str, want: bool) -> ColumnElement[bool]:
    """Attribute holds the JSON boolean ``want``."""
    literal_text = "true" if want else "false"
    if ctx.dialect == "postgresql":
        return and_(
            func.jsonb_typeof(Asset.attributes[name]) == "boolean",
            cast(Asset.attributes[name], String) == literal_text,
        )
    return func.json_type(Asset.attributes, _json_path(name)) == literal_text


def _attr_json_text(ctx: CompileContext, name: str) -> ColumnElement[Any]:
    if ctx.dialect == "postgresql":
        return cast(Asset.attributes[name], String)
    return func.json_extract(Asset.attributes, _json_path(name))


def _list_contains(ctx: CompileContext, name: str, value: Any) -> ColumnElement[bool]:
    if ctx.dialect == "postgresql":
        return Asset.attributes[name].op("@>", is_comparison=True)(cast(literal(json.dumps([value])), JSONB))
    each = func.json_each(Asset.attributes, _json_path(name)).table_valued("value")
    return exists(select(literal(1)).select_from(each).where(each.c.value == value))


def _criticality_rank(col: Any) -> ColumnElement[int]:
    return case({c: i + 1 for i, c in enumerate(CRITICALITY)}, value=col, else_=0)


def _negate(pred: ColumnElement[bool]) -> ColumnElement[bool]:
    """Two-valued NOT: a predicate that is unknown (NULL) for an asset counts as false, so its negation
    matches that asset."""
    return not_(func.coalesce(pred, false(), type_=Boolean))


def _parse_time(value: str, pos: int) -> tuple[datetime, datetime]:
    """[start, end) covered by a date or timestamp literal."""
    try:
        if len(value) == 10:
            d = date.fromisoformat(value)
            start = datetime(d.year, d.month, d.day, tzinfo=UTC)
            return start, start + timedelta(days=1)
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise FilterError(f"invalid date {value!r}", pos) from None
    dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return dt, dt + timedelta(microseconds=1)


def _compare(col: Any, op: str, value: Any) -> Any:
    match op:
        case ":" | "=":
            return col == value
        case "!=":
            return col != value
        case ">":
            return col > value
        case ">=":
            return col >= value
        case "<":
            return col < value
        case "<=":
            return col <= value
    raise AssertionError(op)


def _like_escape(value: str) -> str:
    return value.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _contains(col: Any, value: str) -> ColumnElement[bool]:
    return func.lower(col).like(f"%{_like_escape(value)}%", escape="\\")


def _unsupported(node: Cmp) -> FilterError:
    return FilterError(f"operator {node.op!r} is not supported for {node.field}", node.pos)


def _tag_exists(value: str | None) -> ColumnElement[bool]:
    q = select(AssetTag.asset_id).where(AssetTag.asset_id == Asset.id)
    if value is not None:
        q = q.join(Tag, Tag.id == AssetTag.tag_id).where(func.lower(Tag.name) == value.lower())
    return exists(q)


def stale_predicate() -> ColumnElement[bool]:
    """``Asset.stale``: at least one connector link and every link stale."""
    from assetra.core.models import ConnectorLink

    linked = exists(select(ConnectorLink.id).where(ConnectorLink.asset_id == Asset.id))
    fresh = exists(
        select(ConnectorLink.id).where(ConnectorLink.asset_id == Asset.id, ConnectorLink.stale.is_(False))
    )
    return and_(linked, ~fresh)


def connector_predicate(instance_id: str) -> ColumnElement[bool]:
    from assetra.core.models import ConnectorLink

    return exists(
        select(ConnectorLink.id).where(
            ConnectorLink.asset_id == Asset.id, ConnectorLink.instance_id == instance_id
        )
    )


def _cmp_core(ctx: CompileContext, node: Cmp) -> ColumnElement[bool]:
    f, op, v = node.field, node.op, node.value
    eq = op in (":", "=")
    if f in ("stale", "connector"):
        if not (eq or op == "!="):
            raise _unsupported(node)
        if f == "stale":
            if v.lower() not in ("true", "false"):
                raise FilterError("stale expects true or false", node.pos)
            stale = stale_predicate()
            want = v.lower() == "true"
            if not eq:
                want = not want
            return stale if want else _negate(stale)
        linked = connector_predicate(v)
        return linked if eq else _negate(linked)
    if f == "type":
        if v not in ctx.registry.types:
            raise FilterError(f"unknown type {v!r}", node.pos)
        keys = sorted(ctx.registry.expand_types([v]))
        if eq:
            return Asset.type_key.in_(keys)
        if op == "!=":
            return Asset.type_key.not_in(keys)
        raise _unsupported(node)
    if f in ("status", "name"):
        col = Asset.status if f == "status" else Asset.name
        if op == "~":
            return _contains(col, v)
        if f == "name" and op in (":", "=", "!="):
            return _compare(func.lower(col), op, v.lower())
        return _compare(col, op, v)
    if f == "criticality":
        if v not in CRITICALITY:
            raise FilterError(f"criticality must be one of {', '.join(CRITICALITY)}", node.pos)
        if op == "~":
            raise _unsupported(node)
        if eq or op == "!=":
            expr = Asset.criticality == v
            return expr if eq else _negate(expr)
        # ordering never matches an unset (or unknown) criticality
        return and_(
            Asset.criticality.in_(CRITICALITY),
            _compare(_criticality_rank(Asset.criticality), op, CRITICALITY.index(v) + 1),
        )
    if f == "tag":
        if eq:
            return _tag_exists(v)
        if op == "!=":
            return _negate(_tag_exists(v))
        raise _unsupported(node)
    if f == "owner":
        if not (eq or op == "!="):
            raise _unsupported(node)
        if v == "me":
            pred: ColumnElement[bool] = Asset.owner_id == ctx.principal_id if ctx.principal_id else false()
        else:
            pred = Asset.owner_id.in_(
                select(Principal.id).where(or_(Principal.id == v, func.lower(Principal.email) == v.lower()))
            )
        return pred if eq else _negate(pred)
    if f == "org_unit":
        if not (eq or op == "!="):
            raise _unsupported(node)
        pred = Asset.org_unit_id.in_(
            select(OrgUnit.id).where(or_(OrgUnit.id == v, func.lower(OrgUnit.name) == v.lower()))
        )
        return pred if eq else _negate(pred)
    if f == "location":
        if not (eq or op == "!="):
            raise _unsupported(node)
        loc = ctx.location_alias
        pred = Asset.location_id.in_(
            select(loc.id).where(or_(loc.id == v, func.lower(loc.name) == v.lower()))
        )
        return pred if eq else _negate(pred)
    if f in ("created_at", "updated_at"):
        tcol = Asset.created_at if f == "created_at" else Asset.updated_at
        start, end = _parse_time(v, node.pos)
        match op:
            case ":" | "=":
                return and_(tcol >= start, tcol < end)
            case "!=":
                return or_(tcol < start, tcol >= end)
            case ">":
                return tcol >= end
            case ">=":
                return tcol >= start
            case "<":
                return tcol < start
            case "<=":
                return tcol < end
        raise _unsupported(node)
    raise AssertionError(f)


def _attr_defs(ctx: CompileContext, name: str, pos: int) -> list[FieldDef]:
    defs = ctx.registry.fields_named(name)
    if not defs:
        raise FilterError(f"unknown attribute {name!r}", pos)
    if not ctx.allow_confidential and any(d.sensitivity == "confidential" for d in defs):
        # Filtering would reveal values the caller may not read.
        raise FilterError(f"attribute {name!r} is confidential", pos)
    return defs


def _cmp_attr(ctx: CompileContext, node: Cmp) -> ColumnElement[bool]:
    name = node.field[5:]
    defs = _attr_defs(ctx, name, node.pos)
    kind = _attr_kind(defs)
    op, v = node.op, node.value
    eq = op in (":", "=")
    if kind == "number":
        try:
            num = float(v)
        except ValueError:
            raise FilterError(f"{name} expects a number", node.pos) from None
        if op == "~":
            raise _unsupported(node)
        col = _attr_number(ctx, name)
        if op == "!=":
            return _negate(col == num)
        return _compare(col, op, num)
    if kind == "bool":
        low = v.lower()
        if low not in ("true", "false") or not (eq or op == "!="):
            raise FilterError(f"{name} expects true or false with ':' or '!='", node.pos)
        matches = _attr_bool_is(ctx, name, low == "true")
        return matches if eq else _negate(matches)
    if kind == "list":
        if op == "~":
            return _contains(_attr_json_text(ctx, name), v)
        typed: Any = v
        if all(d.type in NUMERIC for d in defs):
            try:
                typed = float(v) if "." in v else int(v)
            except ValueError:
                raise FilterError(f"{name} expects a number", node.pos) from None
        if eq:
            return _list_contains(ctx, name, typed)
        if op == "!=":
            return _negate(_list_contains(ctx, name, typed))
        raise _unsupported(node)
    if kind == "json":
        if op == "~":
            return _contains(_attr_json_text(ctx, name), v)
        raise _unsupported(node)
    col = _attr_text(name)
    if op == "~":
        return _contains(col, v)
    if eq:
        return func.lower(col) == v.lower()
    if op == "!=":
        return _negate(func.lower(col) == v.lower())
    return _compare(col, op, v)


def _has(ctx: CompileContext, node: Has) -> ColumnElement[bool]:
    f = node.field
    if f in ("stale", "connector"):
        raise FilterError(f"has:/missing: do not apply to {f}", node.pos)
    if f.startswith("attr."):
        name = f[5:]
        _attr_defs(ctx, name, node.pos)
        pred: ColumnElement[bool] = _attr_json_text(ctx, name).is_not(None)
    elif f == "owner":
        pred = Asset.owner_id.is_not(None)
    elif f == "org_unit":
        pred = Asset.org_unit_id.is_not(None)
    elif f == "location":
        pred = Asset.location_id.is_not(None)
    elif f == "criticality":
        pred = Asset.criticality.is_not(None)
    elif f == "tag":
        pred = _tag_exists(None)
    else:  # type, status, name, created_at, updated_at are always set
        pred = true()
    return pred if node.present else _negate(pred)


def compile_node(node: Node, ctx: CompileContext) -> ColumnElement[bool]:
    match node:
        case And(items):
            return and_(*(compile_node(i, ctx) for i in items))
        case Or(items):
            return or_(*(compile_node(i, ctx) for i in items))
        case Not(item):
            return _negate(compile_node(item, ctx))
        case Has():
            return _has(ctx, node)
        case Text(value):
            return search.match_predicate(ctx.dialect, value)
        case Cmp(field=f):
            return _cmp_attr(ctx, node) if f.startswith("attr.") else _cmp_core(ctx, node)
    raise AssertionError(node)


def compile_filter(src: str, ctx: CompileContext) -> ColumnElement[bool]:
    return compile_node(parse(src), ctx)
