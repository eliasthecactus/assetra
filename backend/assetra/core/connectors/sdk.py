"""Connector SDK: what a connector kind implements and the plain data it reports.

Kinds come from modules (``Registry.connector(KindClass)``) and use only this module and the context the
framework passes in; they never open sockets or HTTP clients themselves. Everything a kind reports is plain,
JSON-serialisable data, so later extension connectors can stream it over RPC.
"""

from __future__ import annotations

import asyncio
import ssl
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Literal, Protocol

import httpx
from pydantic import BaseModel

Normalizer = Literal["exact", "lower", "hex"]


@dataclass(frozen=True)
class Target:
    """An asset type a kind writes: which fields, how it matches existing assets, which relations."""

    type_key: str
    fields: frozenset[str]  # writable: core keys (name, status, ...) and attribute names
    create_only: frozenset[str] = frozenset({"name"})
    match_rules: tuple[tuple[str, ...], ...] = ()  # defaults; the external id link is always tried first
    normalize: Mapping[str, Normalizer] = field(default_factory=dict)  # for matching; name: "lower"
    relations: frozenset[str] = frozenset()  # relation type keys the kind may create


@dataclass(frozen=True)
class OutboundPolicy:
    http_hosts: frozenset[str] = frozenset()  # for ctx.http; https only unless allow_http
    tcp_endpoints: frozenset[tuple[str, int]] = frozenset()  # for ctx.open_tcp
    dns_servers: frozenset[str] = frozenset()  # resolver IPs, or "system"
    dynamic: str | None = None  # description of hosts added with ctx.allow_http_host
    allow_http: bool = False


@dataclass(frozen=True)
class ObjectRef:
    """Another object of the same run."""

    type_key: str
    external_id: str


@dataclass(frozen=True)
class AssetRef:
    """A known asset id."""

    asset_id: str


@dataclass(frozen=True)
class MatchRef:
    """An existing live asset found by one field value (e.g. domain_name == host)."""

    type_key: str
    field: str
    value: Any


@dataclass
class ExternalRelation:
    type_key: str
    target: ObjectRef | AssetRef | MatchRef
    direction: Literal["out", "in"] = "out"  # out: this object -> target


@dataclass
class ExternalObject:
    type_key: str
    external_id: str  # stable id in the source, at most 500 characters
    fields: dict[str, Any]  # key absent = not reported; None = reported empty
    asset_id: str | None = None  # inventory-driven object: this is the asset (no matching)
    match: dict[str, Any] = field(default_factory=dict)  # match-only values (not written)
    relations: list[ExternalRelation] = field(default_factory=list)
    scope: str | None = None  # partition that reported it, e.g. "endpoint:web1:443"
    scopes: list[str] = field(default_factory=list)  # further partitions (an object served by several)
    context: dict[str, Any] = field(default_factory=dict)  # shown on the link, at most 4 KiB


@dataclass
class ScopeFailed:
    """A source partition could not be read: its objects and relations do not count as missed."""

    key: str
    message: str


@dataclass
class RunScope:
    asset_ids: list[str] | None = None  # partial run; None = complete run

    @property
    def partial(self) -> bool:
        return self.asset_ids is not None


@dataclass
class TestResult:
    ok: bool
    message: str
    details: list[tuple[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class InventoryAsset:
    id: str
    type_key: str
    name: str
    status: str
    attributes: dict[str, Any]


class RunLog(Protocol):
    def debug(self, message: str, external_id: str | None = None) -> None: ...
    def info(self, message: str, external_id: str | None = None) -> None: ...
    def warning(self, message: str, external_id: str | None = None) -> None: ...
    def error(self, message: str, external_id: str | None = None) -> None: ...


class ConnectorContext(Protocol):
    instance_id: str
    instance_name: str
    run_id: str | None
    dry_run: bool
    now: datetime

    @property
    def log(self) -> RunLog: ...

    @property
    def http(self) -> httpx.AsyncClient: ...

    async def open_tcp(
        self,
        host: str,
        port: int,
        *,
        tls: ssl.SSLContext | None = None,
        server_name: str | None = None,
        timeout: float = 10,  # noqa: ASYNC109 (part of the SDK interface)
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]: ...

    def allow_http_host(self, host: str, reason: str) -> None: ...

    def check_dns_server(self, server: str) -> None:
        """Raise unless ``server`` (a resolver IP or "system") is allowed by the outbound policy."""
        ...

    def inventory(
        self,
        type_key: str,
        *,
        fields: Sequence[str] = (),
        filter: str | None = None,
        asset_ids: Sequence[str] | None = None,
    ) -> AsyncIterator[InventoryAsset]: ...

    def cancelled(self) -> bool: ...


class ValidateContext(Protocol):
    """Database-aware checks at save time (``ConnectorKind.validate``)."""

    async def asset_readable(self, asset_id: str, type_keys: Sequence[str] = ()) -> bool: ...


class ConnectorKind(ABC):
    key: ClassVar[str]
    name: ClassVar[str]
    description: ClassVar[str] = ""
    version: ClassVar[str] = "1"
    config_model: ClassVar[type[BaseModel]]
    secrets_model: ClassVar[type[BaseModel] | None] = None  # fields: SecretStr only
    targets: ClassVar[tuple[Target, ...]]
    default_schedule: ClassVar[str | None] = None
    default_timeout: ClassVar[int] = 3600
    supports_test: ClassVar[bool] = True
    supports_partial: ClassVar[bool] = False
    max_objects: ClassVar[int] = 100_000
    outbound_summary: ClassVar[str] = ""

    @abstractmethod
    def outbound(self, config: Any) -> OutboundPolicy: ...

    async def validate(self, ctx: ValidateContext, config: Any) -> list[tuple[str, str]]:
        """Database-aware checks at save time: (config path, message). Default: none."""
        return []

    async def test(self, ctx: ConnectorContext, config: Any, secrets: Any | None) -> TestResult:
        raise NotImplementedError

    @abstractmethod
    def fetch(
        self, ctx: ConnectorContext, config: Any, secrets: Any | None, scope: RunScope
    ) -> AsyncIterator[ExternalObject | ScopeFailed]: ...

    def target(self, type_key: str) -> Target | None:
        return next((t for t in self.targets if t.type_key == type_key), None)
