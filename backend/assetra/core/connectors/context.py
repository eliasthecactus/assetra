"""The context the framework hands to a connector kind: bounded run log, guarded outbound access, inventory.

Outbound rules: HTTP only to hosts of the instance's policy (or added at run time with ``allow_http_host``
when the kind declares a dynamic policy), https unless the policy allows http, then the SSRF guard with IP
pinning. TCP only to the configured ``(host, port)`` pairs, resolved once and vetted. DNS servers only from
the policy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import ssl
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from assetra.core import outbound
from assetra.core.connectors.sdk import InventoryAsset, OutboundPolicy
from assetra.core.models import Asset
from assetra.core.types.registry import get_registry

log = logging.getLogger("assetra.connectors")

LOG_MAX_LINES = 1000
LOG_MAX_CHARS = 2000
RESPONSE_MAX_BYTES = 4 * 1024 * 1024
LEVELS = ("debug", "info", "warning", "error")

# Tests plug an ``httpx.MockTransport`` in here; the allowlist hook still runs.
transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None


class OutboundRefused(Exception):
    """A connector tried to reach a destination outside its policy or blocked by the SSRF guard."""


@dataclass
class LogLine:
    seq: int
    at: datetime
    level: str
    message: str
    external_id: str | None


@dataclass
class RunLog:
    """Bounded run log (at most 1'000 stored lines, each at most 2'000 characters)."""

    now: Callable[[], datetime]
    lines: list[LogLine] = field(default_factory=list)
    total: int = 0
    warnings: int = 0
    flushed: int = 0  # lines already written to the database

    def _add(self, level: str, message: str, external_id: str | None) -> None:
        self.total += 1
        if level == "warning":
            self.warnings += 1
        if len(self.lines) < LOG_MAX_LINES:
            self.lines.append(
                LogLine(
                    self.total,
                    self.now(),
                    level,
                    str(message)[:LOG_MAX_CHARS],
                    external_id and external_id[:500],
                )
            )

    def debug(self, message: str, external_id: str | None = None) -> None:
        self._add("debug", message, external_id)

    def info(self, message: str, external_id: str | None = None) -> None:
        self._add("info", message, external_id)

    def warning(self, message: str, external_id: str | None = None) -> None:
        self._add("warning", message, external_id)

    def error(self, message: str, external_id: str | None = None) -> None:
        self._add("error", message, external_id)

    @property
    def truncated(self) -> bool:
        return self.total > len(self.lines)


def _norm_host(host: str) -> str:
    return host.strip("[]").rstrip(".").lower()


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


class RunContext:
    """``ConnectorContext`` implementation for runs and connection tests."""

    def __init__(
        self,
        *,
        rt: Any,
        instance_id: str,
        instance_name: str,
        run_id: str | None,
        dry_run: bool,
        now: datetime,
        policy: OutboundPolicy,
        log: RunLog,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self.rt = rt
        self.instance_id = instance_id
        self.instance_name = instance_name
        self.run_id = run_id
        self.dry_run = dry_run
        self.now = now
        self.policy = policy
        self.log = log
        self._cancelled = cancelled
        self._extra_hosts: set[str] = set()
        self._http: httpx.AsyncClient | None = None

    # -- HTTP -------------------------------------------------------------------------------

    @property
    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            transport = transport_factory() if transport_factory is not None else outbound.guarded_transport()
            self._http = httpx.AsyncClient(
                transport=transport,
                timeout=httpx.Timeout(10.0),
                follow_redirects=False,
                event_hooks={"request": [self._check_request], "response": [self._check_response]},
            )
        return self._http

    def http_allowed(self, url: str) -> str | None:
        """Reason why ``url`` is refused, or None."""
        parts = urlsplit(url)
        host = _norm_host(parts.hostname or "")
        if parts.scheme not in ("https", "http"):
            return f"scheme {parts.scheme!r} is not allowed"
        if parts.scheme == "http" and not self.policy.allow_http:
            return "plain http is not allowed for this connector"
        allowed = {_norm_host(h) for h in self.policy.http_hosts} | self._extra_hosts
        if host not in allowed:
            return f"host {host} is not in the connector's outbound allowlist"
        return None

    async def _check_request(self, request: httpx.Request) -> None:
        reason = self.http_allowed(str(request.url))
        if reason:
            raise OutboundRefused(reason)
        if transport_factory is None:
            try:
                await outbound.check_url(str(request.url))
            except outbound.BlockedDestination as exc:
                raise OutboundRefused(str(exc)) from None

    async def _check_response(self, response: httpx.Response) -> None:
        length = response.headers.get("content-length")
        if length and length.isdigit() and int(length) > RESPONSE_MAX_BYTES:
            await response.aclose()
            raise OutboundRefused(f"response larger than {RESPONSE_MAX_BYTES} bytes")
        size = 0
        chunks: list[bytes] = []
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > RESPONSE_MAX_BYTES:
                await response.aclose()
                raise OutboundRefused(f"response larger than {RESPONSE_MAX_BYTES} bytes")
            chunks.append(chunk)
        response._content = b"".join(chunks)  # read once (decoded), bounded

    def allow_http_host(self, host: str, reason: str) -> None:
        if self.policy.dynamic is None:
            raise OutboundRefused("this connector cannot add hosts at run time")
        host = _norm_host(host)
        if host and host not in self._extra_hosts:
            self._extra_hosts.add(host)
            self.log.debug(f"allowed host {host} ({reason})")

    # -- TCP --------------------------------------------------------------------------------

    async def open_tcp(
        self,
        host: str,
        port: int,
        *,
        tls: ssl.SSLContext | None = None,
        server_name: str | None = None,
        timeout: float = 10,  # noqa: ASYNC109 (part of the SDK interface)
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        h = _norm_host(host)
        allowed = {(_norm_host(a), int(p)) for a, p in self.policy.tcp_endpoints}
        if (h, int(port)) not in allowed:
            raise OutboundRefused(f"{h}:{port} is not a configured endpoint of this connector")
        try:
            addresses = await outbound.vetted_addresses(h, port)
        except outbound.BlockedDestination as exc:
            raise OutboundRefused(str(exc)) from None
        error: Exception | None = None
        for address in addresses:
            try:
                return await asyncio.wait_for(
                    asyncio.open_connection(
                        address,
                        port,
                        ssl=tls,
                        server_hostname=(server_name or "") if tls is not None else None,
                    ),
                    timeout=timeout,
                )
            except (OSError, TimeoutError, ssl.SSLError) as exc:
                error = exc
        raise error or OSError(f"cannot connect to {h}:{port}")

    # -- DNS --------------------------------------------------------------------------------

    def check_dns_server(self, server: str) -> None:
        """Raise ``OutboundRefused`` unless ``server`` (an IP or "system") is allowed by the policy."""
        if server not in self.policy.dns_servers:
            raise OutboundRefused(f"DNS server {server} is not in the connector's policy")
        if server == "system":
            return
        try:
            addr = ipaddress.ip_address(server)
        except ValueError:
            raise OutboundRefused(f"DNS server {server} is not an IP address") from None
        reason = outbound.address_blocked(addr)
        if reason:
            raise OutboundRefused(f"DNS server {server} is blocked ({reason})")

    # -- inventory --------------------------------------------------------------------------

    async def inventory(
        self,
        type_key: str,
        *,
        fields: Sequence[str] = (),
        filter: str | None = None,
        asset_ids: Sequence[str] | None = None,
    ) -> AsyncIterator[InventoryAsset]:
        """Live assets of ``type_key`` (subtypes included), read as the system, in batches."""
        async with self.rt.db.sessionmaker() as s:
            reg = await get_registry(s)
            if type_key not in reg.types:
                return
            types = sorted(reg.expand_types([type_key]))
            conds: list[Any] = [Asset.type_key.in_(types), Asset.deleted_at.is_(None)]
            if filter:
                from assetra.core.assets import filters

                cctx = filters.CompileContext(
                    registry=reg,
                    dialect=s.get_bind().dialect.name,
                    principal_id=None,
                    allow_confidential=True,
                )
                conds.append(filters.compile_filter(filter, cctx))
            ids = list(asset_ids) if asset_ids is not None else None
            last = ""
            while True:
                stmt = select(Asset.id, Asset.type_key, Asset.name, Asset.status, Asset.attributes).where(
                    *conds, Asset.id > last
                )
                if ids is not None:
                    stmt = stmt.where(Asset.id.in_(ids))
                rows = (await s.execute(stmt.order_by(Asset.id).limit(500))).all()
                if not rows:
                    return
                for aid, tkey, name, status, attrs in rows:
                    data = dict(attrs or {})
                    yield InventoryAsset(
                        id=aid,
                        type_key=tkey,
                        name=name,
                        status=status,
                        attributes={k: data.get(k) for k in fields} if fields else data,
                    )
                last = rows[-1][0]

    def cancelled(self) -> bool:
        return self._cancelled()

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None


class SessionValidateContext:
    """``ValidateContext``: database-aware checks at save time, with the caller's read scope."""

    def __init__(self, session: Any, ctx: Any) -> None:
        self.session = session
        self.ctx = ctx

    async def asset_readable(self, asset_id: str, type_keys: Sequence[str] = ()) -> bool:
        from assetra.core.assets.service import load_asset
        from assetra.core.errors import NotFound

        try:
            row = await load_asset(self.session, self.ctx, asset_id, include_deleted=False)
        except NotFound:
            return False
        if type_keys:
            reg = await get_registry(self.session)
            return reg.is_a(row.type_key, list(type_keys))
        return True
