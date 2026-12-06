"""Database engine, base model and portable column types (SQLite and PostgreSQL)."""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, MetaData, String, TypeDecorator, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

JSONType = JSON().with_variant(JSONB(), "postgresql")


class UTCDateTime(TypeDecorator[datetime]):
    """Timezone-aware UTC datetimes on both backends (SQLite drops tzinfo)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime passed to UTCDateTime")
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        dict[str, Any]: JSONType,
        list[Any]: JSONType,
        list[str]: JSONType,
        datetime: UTCDateTime(),
        str: String(),
    }


def utcnow() -> datetime:
    return datetime.now(UTC)


def uuid7() -> str:
    """RFC 9562 UUIDv7 as canonical string (time-ordered, index friendly)."""
    ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10))
    value = (ms & ((1 << 48) - 1)) << 80
    value |= 0x7 << 76
    value |= ((rand >> 62) & 0xFFF) << 64
    value |= 0b10 << 62
    value |= rand & ((1 << 62) - 1)
    h = f"{value:032x}"
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


class Database:
    """Owns the engine and session factory.

    SQLite allows one writer at a time. Writes go through ``write_session()``, which serialises
    writers in-process (standalone mode runs a single replica) so read-then-write transactions
    never hit ``SQLITE_BUSY_SNAPSHOT`` and the history hash chain stays linear. On PostgreSQL
    the chain is serialised with an advisory transaction lock instead (see ``core.history``).
    """

    def __init__(self, url: str, *, echo: bool = False) -> None:
        self.url = url
        self.is_sqlite = url.startswith("sqlite")
        kwargs: dict[str, Any] = {"echo": echo}
        if self.is_sqlite:
            kwargs["connect_args"] = {"timeout": 30}
        else:
            kwargs["pool_pre_ping"] = True
        self.engine: AsyncEngine = create_async_engine(url, **kwargs)
        if self.is_sqlite:
            self._install_sqlite_pragmas()
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False, autoflush=False)
        self._write_lock = asyncio.Lock()

    def _install_sqlite_pragmas(self) -> None:
        memory = ":memory:" in self.url or "mode=memory" in self.url

        @event.listens_for(self.engine.sync_engine, "connect")
        def _pragmas(dbapi_conn: Any, _record: Any) -> None:
            cur = dbapi_conn.cursor()
            if not memory:
                cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.execute("PRAGMA synchronous=NORMAL")
            cur.close()

    async def session(self) -> AsyncGenerator[AsyncSession]:
        async with self.sessionmaker() as s:
            yield s

    async def write_session(self) -> AsyncGenerator[AsyncSession]:
        """Session for mutating requests. Caller commits explicitly; uncommitted work is rolled back."""
        if self.is_sqlite:
            async with self._write_lock, self.sessionmaker() as s:
                yield s
        else:
            async with self.sessionmaker() as s:
                yield s

    @asynccontextmanager
    async def writing(self) -> AsyncIterator[AsyncSession]:
        """``write_session()`` as an async context manager (jobs, runner, CLI)."""
        if self.is_sqlite:
            async with self._write_lock, self.sessionmaker() as s:
                yield s
        else:
            async with self.sessionmaker() as s:
                yield s

    async def dispose(self) -> None:
        await self.engine.dispose()
