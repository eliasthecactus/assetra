"""SSRF protection for outbound HTTP calls (OIDC discovery, JWKS, token and userinfo endpoints).

Identity providers commonly live on internal networks, so private and loopback addresses stay allowed.
Blocked are link-local ranges (incl. the cloud metadata address 169.254.169.254 and its IPv6
counterparts), well-known metadata host names, multicast, unspecified and reserved addresses. Every
address a host name resolves to must pass, so a name cannot smuggle a metadata address next to a
legitimate one. The check runs right before each request.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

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


def address_blocked(addr: IPAddress) -> str | None:
    """Reason why ``addr`` is not a permitted destination, or None."""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return address_blocked(addr.ipv4_mapped)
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
    try:
        literal: IPAddress | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = await resolve(host, parts.port or (443 if parts.scheme == "https" else 80))
        except OSError as exc:
            raise BlockedDestination(f"cannot resolve {host}: {exc}") from exc
        if not addresses:
            raise BlockedDestination(f"{host} does not resolve")
    for raw in addresses:
        reason = address_blocked(ipaddress.ip_address(raw.split("%", 1)[0]))
        if reason:
            raise BlockedDestination(f"{host} resolves to {raw} ({reason})")
