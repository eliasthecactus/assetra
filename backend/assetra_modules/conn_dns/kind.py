"""Kind ``dns``: registration data (RDAP) and DNS answers of domains, and the addresses they resolve to."""

from __future__ import annotations

import asyncio
import ipaddress
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from assetra.core.connectors.sdk import (
    ConnectorContext,
    ConnectorKind,
    ExternalObject,
    ExternalRelation,
    MatchRef,
    ObjectRef,
    OutboundPolicy,
    RunScope,
    ScopeFailed,
    Target,
    TestResult,
)
from assetra_modules.conn_dns import rdap, resolve

DOMAIN_FIELDS = frozenset(
    {
        "name",
        "domain_name",
        "status",
        "registrar",
        "expires_on",
        "nameservers",
        "dnssec",
        "registry_status",
        "cname",
        "mail_servers",
    }
)
RecordType = Literal["A", "AAAA", "CNAME", "MX"]
Fqdn = Annotated[str, Field(max_length=253, json_schema_extra={"format": "fqdn"})]
IpText = Annotated[str, Field(max_length=45, json_schema_extra={"format": "ip"})]
BOOTSTRAP = "https://data.iana.org/rdap/dns.json"


def norm_fqdn(value: str) -> str:
    v = value.strip().rstrip(".").lower()
    labels = v.split(".")
    if len(labels) < 2 or any(not lb or len(lb) > 63 for lb in labels) or len(v) > 253:
        raise ValueError(f"{value!r} is not a fully qualified domain name")
    if not all(c.isalnum() or c in "-_" for lb in labels for c in lb):
        raise ValueError(f"{value!r} is not a fully qualified domain name")
    return v


class DnsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domains: list[Fqdn] = Field(
        default_factory=list,
        title="Domains",
        max_length=5000,
        description="Domains to check in addition to the domain assets",
    )
    include_domain_assets: bool = Field(
        default=True, title="Include domain assets", description="Check every domain asset of the inventory"
    )
    create_domains: bool = Field(
        default=True,
        title="Create listed domains",
        description="Create assets for listed domains that do not exist",
    )
    rdap: bool = Field(default=True, title="Registration data (RDAP)")
    resolve: bool = Field(default=True, title="Resolve DNS records")
    record_types: list[RecordType] = Field(
        default_factory=lambda: list[RecordType](["A", "AAAA", "CNAME"]), title="Record types", min_length=1
    )
    create_ip_assets: bool = Field(
        default=True,
        title="Create IP address assets",
        description="Otherwise relate existing IP addresses only",
    )
    set_status: bool = Field(default=True, title="Set status", description="active, expiring or expired")
    expiring_days: int = Field(default=30, title="Expiring after (days)", ge=1, le=365)
    resolvers: list[IpText] = Field(
        default_factory=list,
        title="DNS servers",
        max_length=10,
        description="IP addresses of the resolvers to ask (empty: the system resolver)",
    )
    timeout_seconds: int = Field(default=5, title="Timeout per query (seconds)", ge=1, le=60)
    concurrency: int = Field(default=10, title="Parallel domains", ge=1, le=50)
    rdap_bootstrap_url: str = Field(
        default=BOOTSTRAP,
        title="RDAP bootstrap URL",
        max_length=500,
        description="IANA bootstrap registry or an internal mirror (https)",
        json_schema_extra={"format": "uri"},
    )

    @field_validator("domains")
    @classmethod
    def _domains(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(norm_fqdn(d) for d in v))

    @field_validator("resolvers")
    @classmethod
    def _resolvers(cls, v: list[str]) -> list[str]:
        return [str(ipaddress.ip_address(x.strip())) for x in v]

    @field_validator("record_types")
    @classmethod
    def _types(cls, v: list[RecordType]) -> list[RecordType]:
        return list(dict.fromkeys(v))

    @field_validator("rdap_bootstrap_url")
    @classmethod
    def _url(cls, v: str) -> str:
        parts = urlsplit(v)
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("must be an absolute https:// URL")
        return v

    @model_validator(mode="after")
    def _something(self) -> DnsConfig:
        if not self.domains and not self.include_domain_assets:
            raise ValueError("list domains or include the domain assets")
        return self


@dataclass
class Job:
    name: str
    asset_id: str | None


@dataclass
class Ip:
    address: str
    domains: list[str] = field(default_factory=list)


def norm_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def domain_status(expires: date, today: date, days: int) -> str:
    if expires < today:
        return "expired"
    if expires - today <= timedelta(days=days):
        return "expiring"
    return "active"


class DnsKind(ConnectorKind):
    key = "dns"
    name = "Domains (DNS and RDAP)"
    description = "Registration data and DNS records of domains, with the IP addresses they resolve to"
    version = "1.0.0"
    config_model = DnsConfig
    secrets_model = None
    targets = (
        Target(
            "domain",
            DOMAIN_FIELDS,
            create_only=frozenset({"name", "domain_name"}),
            match_rules=(("domain_name",),),
            normalize={"domain_name": "lower"},
            relations=frozenset({"resolves_to"}),
        ),
        Target(
            "ip_address",
            frozenset({"name", "address"}),
            create_only=frozenset({"name", "address"}),
            match_rules=(("address",),),
        ),
    )
    default_schedule = "30 4 * * *"
    default_timeout = 3600
    supports_test = True
    supports_partial = True
    max_objects = 50_000
    outbound_summary = (
        "DNS queries to the configured resolvers; RDAP over https to the bootstrap registry and TLD servers"
    )

    def outbound(self, config: DnsConfig) -> OutboundPolicy:
        return OutboundPolicy(
            http_hosts=frozenset({urlsplit(config.rdap_bootstrap_url).hostname or ""})
            if config.rdap
            else frozenset(),
            dns_servers=frozenset(config.resolvers or ["system"]),
            dynamic="RDAP servers listed in the IANA bootstrap registry" if config.rdap else None,
        )

    def _resolver(self, ctx: ConnectorContext, config: DnsConfig) -> resolve.Resolver:
        for server in config.resolvers or ["system"]:
            ctx.check_dns_server(server)
        return resolve.make_resolver(config.resolvers, config.timeout_seconds)

    async def test(self, ctx: ConnectorContext, config: DnsConfig, secrets: Any | None) -> TestResult:
        details: list[tuple[str, str]] = []
        ok = True
        names = list(config.domains[:3])
        if not names:
            async for a in ctx.inventory("domain", fields=["domain_name"]):
                if a.attributes.get("domain_name"):
                    names.append(str(a.attributes["domain_name"]))
                if len(names) >= 3:
                    break
        resolver = self._resolver(ctx, config) if config.resolve else None
        lookup = rdap.Rdap(ctx, config.rdap_bootstrap_url) if config.rdap else None
        if lookup is not None:
            try:
                services = await lookup.services()
                details.append(("RDAP bootstrap", f"{len(services)} TLDs"))
            except Exception as exc:
                ok = False
                details.append(("RDAP bootstrap", f"failed: {exc}"))
        for name in names:
            if resolver is not None:
                try:
                    answers = await resolver.query(name, "A")
                    details.append((f"{name} A", ", ".join(answers) or "no address"))
                except resolve.ResolveFailed as exc:
                    ok = False
                    details.append((f"{name} A", f"failed: {exc}"))
        if not names:
            details.append(("Domains", "none configured yet"))
        return TestResult(ok, "lookups succeeded" if ok else "some lookups failed", details)

    async def _jobs(self, ctx: ConnectorContext, config: DnsConfig, scope: RunScope) -> list[Job]:
        known: dict[str, str] = {}
        async for a in ctx.inventory("domain", fields=["domain_name"], asset_ids=scope.asset_ids):
            name = str(a.attributes.get("domain_name") or "").rstrip(".").lower()
            if name:
                known.setdefault(name, a.id)
        jobs: list[Job] = []
        if scope.partial:
            return [Job(n, aid) for n, aid in sorted(known.items())]
        if config.include_domain_assets:
            jobs += [Job(n, aid) for n, aid in sorted(known.items())]
        for name in config.domains:
            if name in known:
                if not config.include_domain_assets:
                    jobs.append(Job(name, known[name]))
                continue
            if not config.create_domains:
                ctx.log.warning(f"{name} has no domain asset and create_domains is off; skipped", name)
                continue
            jobs.append(Job(name, None))
        return jobs

    async def fetch(
        self, ctx: ConnectorContext, config: DnsConfig, secrets: Any | None, scope: RunScope
    ) -> AsyncIterator[ExternalObject | ScopeFailed]:
        resolver = self._resolver(ctx, config) if config.resolve else None
        lookup = rdap.Rdap(ctx, config.rdap_bootstrap_url) if config.rdap else None
        jobs = await self._jobs(ctx, config, scope)
        sem = asyncio.Semaphore(config.concurrency)
        ips: dict[str, Ip] = {}

        async def one(job: Job) -> ExternalObject | ScopeFailed:
            async with sem:
                return await self._domain(ctx, config, job, resolver, lookup, ips)

        tasks = [asyncio.ensure_future(one(j)) for j in jobs]
        try:
            for fut in asyncio.as_completed(tasks):
                yield await fut
        finally:
            for t in tasks:
                t.cancel()
        if config.create_ip_assets:
            for addr, ip in sorted(ips.items()):
                yield ExternalObject(
                    type_key="ip_address",
                    external_id=addr,
                    fields={"name": addr, "address": addr},
                    scopes=sorted(f"domain:{d}" for d in ip.domains),
                    context={"resolved_from": sorted(ip.domains)[:50]},
                )

    async def _domain(
        self,
        ctx: ConnectorContext,
        config: DnsConfig,
        job: Job,
        resolver: resolve.Resolver | None,
        lookup: rdap.Rdap | None,
        ips: dict[str, Ip],
    ) -> ExternalObject | ScopeFailed:
        name = job.name
        scope = f"domain:{name}"
        fields: dict[str, Any] = {}
        if job.asset_id is None:
            fields.update(name=name, domain_name=name)
        relations: list[ExternalRelation] = []
        if resolver is not None:
            try:
                addresses: list[str] = []
                if "CNAME" in config.record_types:
                    cnames = await resolver.query(name, "CNAME")
                    fields["cname"] = cnames[0].lower() if cnames else None
                for rtype in ("A", "AAAA"):
                    if rtype in config.record_types:
                        addresses += [a for a in (norm_ip(x) for x in await resolver.query(name, rtype)) if a]
                if "MX" in config.record_types:
                    mx: list[tuple[int, str]] = []
                    for line in await resolver.query(name, "MX"):
                        pref, _, target = line.partition(" ")
                        if target and target != ".":
                            mx.append((int(pref) if pref.isdigit() else 0, target.lower()))
                    fields["mail_servers"] = list(dict.fromkeys(t for _, t in sorted(mx)))
            except resolve.ResolveFailed as exc:
                return ScopeFailed(scope, str(exc)[:500])
            for addr in dict.fromkeys(addresses):
                if config.create_ip_assets:
                    ips.setdefault(addr, Ip(addr)).domains.append(name)
                    relations.append(ExternalRelation("resolves_to", ObjectRef("ip_address", addr)))
                else:
                    relations.append(ExternalRelation("resolves_to", MatchRef("ip_address", "address", addr)))
        if lookup is not None:
            try:
                result = await lookup.lookup(name)
            except Exception as exc:  # RDAP problems never fail the domain
                ctx.log.warning(f"RDAP lookup of {name} failed: {exc}", name)
                result = None
            if result is not None and result.registered:
                fields.update(result.fields)
                expires = result.fields.get("expires_on")
                if config.set_status and expires:
                    fields["status"] = domain_status(
                        date.fromisoformat(expires), ctx.now.date(), config.expiring_days
                    )
        return ExternalObject(
            type_key="domain",
            external_id=name,
            fields=fields,
            asset_id=job.asset_id,
            relations=relations,
            scope=scope,
        )
