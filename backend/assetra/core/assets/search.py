"""Search adapter: SQLite FTS5 or PostgreSQL full-text search over ``asset.name`` + ``asset.search_text``.

Both backends tokenise on non-alphanumeric characters and match every query token as a prefix, so
results agree between standalone and production deployments.

* SQLite: ``asset_fts`` (FTS5, own content) keyed by ``asset_fts_map.id``; triggers on ``asset`` keep it
  in sync (see the core migration).
* PostgreSQL: GIN index on ``to_tsvector('simple', ...)`` of the same expression used here.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import ColumnElement, bindparam, column, func, literal_column, select, table, true
from sqlalchemy.sql.elements import ColumnElement as _CE

from assetra.core.models import Asset

TOKEN_RE = re.compile(r"[^\W_]+")
MAX_TOKENS = 16

FTS_TABLE = table("asset_fts", column("rowid"), column("name"), column("search_text"))
FTS_MAP = table("asset_fts_map", column("id"), column("asset_id"))

# Must match the expression of the GIN index created by the core migration (PostgreSQL).
PG_DOCUMENT_SQL = (
    "to_tsvector('simple'::regconfig, regexp_replace(coalesce(asset.name, '') || ' ' || "
    "coalesce(asset.search_text, ''), '[^[:alnum:]]+', ' ', 'g'))"
)


def tokens(q: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(q)][:MAX_TOKENS]


def _fts5_query(toks: list[str]) -> str:
    return " AND ".join(f'"{t}"*' for t in toks)


def _pg_query(toks: list[str]) -> str:
    return " & ".join(f"{t}:*" for t in toks)


def _pg_document() -> ColumnElement[Any]:
    return literal_column(PG_DOCUMENT_SQL)


def _pg_tsquery(toks: list[str]) -> ColumnElement[Any]:
    return func.to_tsquery(
        literal_column("'simple'::regconfig"), bindparam(None, _pg_query(toks), unique=True)
    )


def match_predicate(dialect: str, q: str) -> ColumnElement[bool]:
    """``Asset`` rows whose name or search text match every token of ``q`` as prefix."""
    toks = tokens(q)
    if not toks:
        return true()
    if dialect == "postgresql":
        pred: _CE[bool] = _pg_document().op("@@")(_pg_tsquery(toks))
        return pred
    sub = (
        select(FTS_MAP.c.asset_id)
        .join(FTS_TABLE, FTS_TABLE.c.rowid == FTS_MAP.c.id)
        .where(literal_column("asset_fts").op("MATCH")(bindparam(None, _fts5_query(toks), unique=True)))
    )
    return Asset.id.in_(sub)


def ranked_select(dialect: str, q: str) -> tuple[Any, ColumnElement[Any]] | None:
    """(select of Asset ordered-by-able rank column, rank) for the search endpoint, best first via ``rank``.

    Returns None when ``q`` has no searchable token. The caller adds filters, ordering and limit.
    The rank column is ascending-is-better on both backends.
    """
    toks = tokens(q)
    if not toks:
        return None
    if dialect == "postgresql":
        rank = -func.ts_rank(_pg_document(), _pg_tsquery(toks))
        stmt = select(Asset, rank.label("rank")).where(_pg_document().op("@@")(_pg_tsquery(toks)))
        return stmt, rank
    rank = func.bm25(literal_column("asset_fts"), 10.0, 1.0)  # type: ignore[assignment]
    stmt = (
        select(Asset, rank.label("rank"))
        .join(FTS_MAP, FTS_MAP.c.asset_id == Asset.id)
        .join(FTS_TABLE, FTS_TABLE.c.rowid == FTS_MAP.c.id)
        .where(literal_column("asset_fts").op("MATCH")(bindparam(None, _fts5_query(toks), unique=True)))
    )
    return stmt, rank


def snippet(text: str, q: str, width: int = 120) -> str:
    """Plain-text excerpt of ``text`` around the first query token (no markup, safe to render)."""
    clean = " ".join(text.split())
    if not clean:
        return ""
    low = clean.lower()
    positions = [low.find(t) for t in tokens(q)]
    hits = [p for p in positions if p >= 0]
    start = max(0, min(hits) - width // 3) if hits else 0
    end = min(len(clean), start + width)
    excerpt = clean[start:end]
    return ("…" if start > 0 else "") + excerpt + ("…" if end < len(clean) else "")
