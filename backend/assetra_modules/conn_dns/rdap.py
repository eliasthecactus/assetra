"""RDAP lookups of registered domains (bootstrap registry, then the TLD's RDAP server)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from assetra.core.connectors.sdk import ConnectorContext

MAX_BYTES = 1024 * 1024
ACCEPT = {"Accept": "application/rdap+json"}


class RdapError(Exception):
    pass


@dataclass
class RdapResult:
    registered: bool
    fields: dict[str, Any] = field(default_factory=dict)


def _vcard_fn(entity: dict[str, Any]) -> str | None:
    card = entity.get("vcardArray")
    if not isinstance(card, list) or len(card) < 2 or not isinstance(card[1], list):
        return None
    for prop in card[1]:
        if isinstance(prop, list) and len(prop) >= 4 and prop[0] == "fn" and isinstance(prop[3], str):
            return prop[3]
    return None


def parse_domain(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for entity in data.get("entities") or []:
        if isinstance(entity, dict) and "registrar" in (entity.get("roles") or []):
            fn = _vcard_fn(entity)
            if fn:
                out["registrar"] = fn[:200]
            break
    for event in data.get("events") or []:
        if isinstance(event, dict) and event.get("eventAction") == "expiration" and event.get("eventDate"):
            try:
                when = datetime.fromisoformat(str(event["eventDate"]).replace("Z", "+00:00"))
            except ValueError:
                continue
            if when.tzinfo is not None:
                when = when.astimezone(UTC)
            out["expires_on"] = when.date().isoformat()
            break
    servers = sorted(
        {
            str(ns["ldhName"]).rstrip(".").lower()
            for ns in data.get("nameservers") or []
            if isinstance(ns, dict) and ns.get("ldhName")
        }
    )
    out["nameservers"] = servers
    secure = data.get("secureDNS")
    if isinstance(secure, dict) and "delegationSigned" in secure:
        out["dnssec"] = bool(secure["delegationSigned"])
    status = data.get("status")
    if isinstance(status, list):
        out["registry_status"] = [str(s)[:200] for s in status if isinstance(s, str)]
    return out


class Rdap:
    """Per run: the bootstrap registry once, servers that answered 429 are not asked again."""

    def __init__(self, ctx: ConnectorContext, bootstrap_url: str) -> None:
        self.ctx = ctx
        self.bootstrap_url = bootstrap_url
        self._services: list[tuple[str, str]] | None = None  # (tld, base url), longest tld first
        self.throttled: set[str] = set()

    async def _get(self, url: str) -> httpx.Response:
        resp = await self.ctx.http.get(url, headers=ACCEPT)
        if len(resp.content) > MAX_BYTES:
            raise RdapError(f"answer of {urlsplit(url).hostname} is larger than 1 MiB")
        return resp

    async def services(self) -> list[tuple[str, str]]:
        if self._services is None:
            resp = await self._get(self.bootstrap_url)
            if resp.status_code != 200:
                raise RdapError(f"bootstrap registry answered HTTP {resp.status_code}")
            try:
                data = resp.json()
            except ValueError as exc:
                raise RdapError("bootstrap registry is not JSON") from exc
            pairs: list[tuple[str, str]] = []
            for entry in data.get("services") or []:
                if not (isinstance(entry, list) and len(entry) == 2):
                    continue
                tlds, urls = entry
                base = next((u for u in urls if isinstance(u, str) and u.startswith("https://")), None)
                if base is None:
                    continue
                pairs += [
                    (str(t).lower().strip("."), base if base.endswith("/") else base + "/") for t in tlds
                ]
            pairs.sort(key=lambda p: -len(p[0]))
            self._services = pairs
        return self._services

    async def lookup(self, name: str) -> RdapResult | None:
        """``None``: no RDAP server for the TLD, or the server is throttled for this run."""
        base = next((b for tld, b in await self.services() if name == tld or name.endswith("." + tld)), None)
        if base is None:
            self.ctx.log.info(f"no RDAP server for {name}", name)
            return None
        host = urlsplit(base).hostname or ""
        if host in self.throttled:
            return None
        self.ctx.allow_http_host(host, "RDAP server from the IANA bootstrap registry")
        resp = await self._get(f"{base}domain/{name}")
        if resp.status_code == 404:
            self.ctx.log.info(f"{name} is not registered at the registry (RDAP 404)", name)
            return RdapResult(registered=False)
        if resp.status_code == 429:
            self.throttled.add(host)
            retry = resp.headers.get("Retry-After")
            self.ctx.log.warning(
                f"RDAP server {host} rate-limits; no further queries this run"
                + (f" (Retry-After {retry})" if retry else ""),
                name,
            )
            return None
        if resp.status_code != 200:
            raise RdapError(f"RDAP server {host} answered HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise RdapError(f"RDAP answer of {host} is not JSON") from exc
        return RdapResult(registered=True, fields=parse_domain(data))
