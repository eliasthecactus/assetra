"""SSRF protection for outbound HTTP calls (OIDC discovery, JWKS, token and userinfo endpoints).

Identity providers commonly live on internal networks, so private and loopback addresses stay allowed.
Blocked are link-local ranges (incl. the cloud metadata address 169.254.169.254 and its IPv6
counterparts), well-known metadata host names, multicast, unspecified and reserved addresses. Every
address a host name resolves to must pass, so a name cannot smuggle a metadata address next to a
legitimate one. The check runs right before each request (``check_url``, for a clear error), and again
inside the connection itself: ``guarded_transport`` connects only to the addresses that passed, so a host
name that resolves differently the second time (DNS rebinding) cannot redirect the request. TLS still
uses the original host name for SNI and certificate verification, and the Host header is unchanged.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpcore
import httpx

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

BLOCKED_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.com",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
_METADATA_ADDRESSES = frozenset(
    ipaddress.ip_address(a)
    for a in ("169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254", "fd00:ec2::23")
)


class BlockedDestination(ValueError):
    """The URL points at an address outbound calls must not reach."""


IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
# Extra blocked ranges from ASSETRA_OUTBOUND_DENY_CIDRS (set at start by ``set_deny_cidrs``).
_deny_networks: tuple[IPNetwork, ...] = ()


def set_deny_cidrs(cidrs: Iterable[str]) -> None:
    """Block these ranges for every outbound call (OIDC and connectors) in addition to the built-in rules."""
    global _deny_networks
    _deny_networks = tuple(ipaddress.ip_network(c, strict=False) for c in cidrs)


def address_blocked(addr: IPAddress) -> str | None:
    """Reason why ``addr`` is not a permitted destination, or None."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return address_blocked(addr.ipv4_mapped)
    for net in _deny_networks:
        if addr.version == net.version and addr in net:
            return "address in ASSETRA_OUTBOUND_DENY_CIDRS"
    if addr in _METADATA_ADDRESSES:
        return "cloud metadata address"
    if addr.is_link_local:
        return "link-local address"
    if addr.is_multicast:
        return "multicast address"
    if addr.is_unspecified:
        return "unspecified address"
    if addr.is_reserved:
        return "reserved address"
    return None


async def resolve(host: str, port: int) -> list[str]:
    """All addresses ``host`` resolves to (module-level so tests can substitute a resolver)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


async def check_url(url: str) -> None:
    """Raise ``BlockedDestination`` unless ``url`` is http(s) and every resolved address is allowed."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise BlockedDestination(f"only http and https URLs are allowed, got {parts.scheme or 'none'!r}")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise BlockedDestination("URL has no host")
    if host in BLOCKED_HOSTNAMES:
        raise BlockedDestination(f"{host} is a cloud metadata host")
    if parts.username or parts.password:
        raise BlockedDestination("credentials in URLs are not allowed")
    await vetted_addresses(host, parts.port or (443 if parts.scheme == "https" else 80))


async def vetted_addresses(host: str, port: int) -> list[str]:
    """Addresses of ``host`` (an IP literal or a name); ``BlockedDestination`` if any is not allowed."""
    host = host.strip("[]").rstrip(".").lower()
    if host in BLOCKED_HOSTNAMES:
        raise BlockedDestination(f"{host} is a cloud metadata host")
    try:
        literal: IPAddress | None = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [host]
    else:
        try:
            addresses = await resolve(host, port)
        except OSError as exc:
            raise BlockedDestination(f"cannot resolve {host}: {exc}") from exc
        if not addresses:
            raise BlockedDestination(f"{host} does not resolve")
    for raw in addresses:
        reason = address_blocked(ipaddress.ip_address(raw.split("%", 1)[0]))
        if reason:
            raise BlockedDestination(f"{host} resolves to {raw} ({reason})")
    return addresses


class GuardedNetworkBackend(httpcore.AsyncNetworkBackend):
    """Network backend that resolves the host itself and connects only to vetted addresses."""

    def __init__(self, inner: httpcore.AsyncNetworkBackend | None = None) -> None:
        self._inner = inner or httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 (httpcore's interface)
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            addresses = await vetted_addresses(host, port)
        except BlockedDestination as exc:
            raise httpcore.ConnectError(f"refusing to connect: {exc}") from exc
        error: Exception | None = None
        for address in addresses:
            try:
                return await self._inner.connect_tcp(
                    address, port, timeout=timeout, local_address=local_address, socket_options=socket_options
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        raise error or httpcore.ConnectError(f"cannot connect to {host}")

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 (httpcore's interface)
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("unix sockets are not allowed for outbound calls")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def guarded_transport() -> httpx.AsyncHTTPTransport:
    """httpx transport whose connections go only to addresses that pass the SSRF check."""
    transport = httpx.AsyncHTTPTransport()
    # httpx has no network_backend option; replace its connection pool by one using the guarded backend.
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=httpx.create_ssl_context(),
        network_backend=GuardedNetworkBackend(),
        max_connections=100,
        max_keepalive_connections=20,
        keepalive_expiry=5.0,
    )
    return transport
