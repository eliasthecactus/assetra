"""conn_dns with a fake resolver and RDAP through httpx.MockTransport (the allowlist hook still runs)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from assetra.api.deps import get_auth
from assetra.core import clock
from assetra.core.connectors import context as connector_context
from assetra.core.jobs.runner import JobRunner
from assetra.core.models import Asset, ConnectorLink, ConnectorRun, EventDelivery, Relation
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime
from assetra_modules.conn_dns import resolve
from assetra_modules.conn_dns.rdap import parse_domain
from tests.connectors.connkit import make_instance, patch_instance, run_connector

API = "/api/v1"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
ADMIN = AuthContext.system(source="api", name="test-admin")

BOOTSTRAP: dict[str, Any] = {
    "version": "1.0",
    "services": [
        [["test"], ["https://rdap.registry.test/"]],
        [["co.test"], ["https://rdap.co-registry.test/rdap"]],
    ],
}


def rdap_domain(name: str, *, expires: str, signed: bool = True) -> dict[str, Any]:
    return {
        "objectClassName": "domain",
        "ldhName": name.upper(),
        "status": ["client transfer prohibited", "active"],
        "entities": [
            {"roles": ["registrant"], "vcardArray": ["vcard", [["fn", {}, "text", "Somebody"]]]},
            {
                "roles": ["registrar"],
                "vcardArray": [
                    "vcard",
                    [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Registrar AG"]],
                ],
            },
        ],
        "events": [
            {"eventAction": "registration", "eventDate": "2010-01-01T00:00:00Z"},
            {"eventAction": "expiration", "eventDate": expires},
        ],
        "nameservers": [{"ldhName": "NS2.EXAMPLE.TEST."}, {"ldhName": "ns1.example.test"}],
        "secureDNS": {"delegationSigned": signed},
    }


class FakeResolver:
    answers: dict[tuple[str, str], list[str] | Exception] = {}

    async def query(self, name: str, rtype: str) -> list[str]:
        value = self.answers.get((name, rtype), [])
        if isinstance(value, Exception):
            raise value
        return list(value)


@pytest.fixture(autouse=True)
def fakes(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    c = clock.FakeClock(NOW)
    clock.set_clock(c)
    state: dict[str, Any] = {
        "requests": [],
        "domains": {
            "shop.test": rdap_domain("shop.test", expires="2027-03-01T00:00:00Z"),
            "soon.test": rdap_domain("soon.test", expires="2026-06-20T00:00:00Z", signed=False),
            "brand.co.test": rdap_domain("brand.co.test", expires="2026-05-01T23:00:00Z"),
        },
        "throttle": False,
    }
    FakeResolver.answers = {
        ("shop.test", "CNAME"): [],
        ("shop.test", "A"): ["192.0.2.10", "192.0.2.11"],
        ("shop.test", "AAAA"): ["2001:db8:0:0::1"],
        ("shop.test", "MX"): ["20 mx2.shop.test", "10 mx1.shop.test"],
        ("www.shop.test", "CNAME"): ["shop.test"],
        ("www.shop.test", "A"): ["192.0.2.10"],
        ("soon.test", "A"): ["192.0.2.20"],
        ("broken.test", "CNAME"): resolve.ResolveFailed(
            "CNAME broken.test: no name server answered (SERVFAIL)"
        ),
        ("slow.test", "A"): resolve.ResolveFailed("A slow.test: timed out"),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append(str(request.url))
        if request.url.host == "data.iana.org":
            return httpx.Response(200, json=BOOTSTRAP)
        name = request.url.path.rsplit("/", 1)[-1]
        if state["throttle"] and request.url.host == "rdap.registry.test":
            return httpx.Response(429, headers={"Retry-After": "60"})
        if name in state["domains"]:
            return httpx.Response(200, content=json.dumps(state["domains"][name]).encode())
        return httpx.Response(404, json={"errorCode": 404})

    monkeypatch.setattr(connector_context, "transport_factory", lambda: httpx.MockTransport(handler))
    monkeypatch.setattr(resolve, "make_resolver", lambda servers, timeout: FakeResolver())
    yield state
    clock.set_clock(None)


@pytest.fixture
def api(app: FastAPI, client: httpx.AsyncClient) -> httpx.AsyncClient:
    async def _ctx() -> AuthContext:
        return ADMIN

    app.dependency_overrides[get_auth] = _ctx
    return client


async def by_type(rt: Runtime, type_key: str) -> dict[str, Asset]:
    async with rt.db.sessionmaker() as s:
        rows = (
            await s.scalars(select(Asset).where(Asset.type_key == type_key, Asset.deleted_at.is_(None)))
        ).all()
    return {a.name: a for a in rows}


async def relations(rt: Runtime) -> set[tuple[str, str]]:
    async with rt.db.sessionmaker() as s:
        names = {a.id: a.name for a in (await s.scalars(select(Asset))).all()}
        return {(names[r.from_id], names[r.to_id]) for r in (await s.scalars(select(Relation))).all()}


def test_rdap_parsing() -> None:
    out = parse_domain(rdap_domain("x.test", expires="2027-01-01T05:00:00+02:00"))
    assert out == {
        "registrar": "Example Registrar AG",
        "expires_on": "2027-01-01",
        "nameservers": ["ns1.example.test", "ns2.example.test"],
        "dnssec": True,
        "registry_status": ["client transfer prohibited", "active"],
    }


async def test_domains_ips_relations_and_rdap(
    api: httpx.AsyncClient, runtime: Runtime, fakes: dict[str, Any]
) -> None:
    r = await api.post(
        f"{API}/assets",
        json={"type_key": "domain", "name": "Shop", "attributes": {"domain_name": "shop.test"}},
    )
    assert r.status_code == 201
    existing_ip = (
        await api.post(
            f"{API}/assets",
            json={"type_key": "ip_address", "name": "web-1", "attributes": {"address": "192.0.2.11"}},
        )
    ).json()
    await make_instance(
        runtime,
        "dns1",
        kind="dns",
        config={
            "domains": ["www.shop.test", "soon.test", "brand.co.test", "Unknown.TEST."],
            "record_types": ["A", "AAAA", "CNAME", "MX"],
        },
        stale_after_runs=1,
        stale_guard_percent=None,
    )
    run = await run_connector(runtime, "dns1")
    assert run.status == "succeeded", (run.error, run.counts, run.failed_scopes)
    domains = await by_type(runtime, "domain")
    assert set(domains) == {"Shop", "www.shop.test", "soon.test", "brand.co.test", "unknown.test"}
    shop = domains["Shop"].attributes
    assert shop["registrar"] == "Example Registrar AG" and shop["expires_on"] == "2027-03-01"
    assert shop["nameservers"] == ["ns1.example.test", "ns2.example.test"] and shop["dnssec"] is True
    assert shop["registry_status"] == ["client transfer prohibited", "active"]
    assert shop["mail_servers"] == ["mx1.shop.test", "mx2.shop.test"]
    assert domains["Shop"].status == "active"
    assert domains["www.shop.test"].attributes["cname"] == "shop.test"
    assert domains["soon.test"].status == "expiring" and domains["soon.test"].attributes["dnssec"] is False
    assert domains["brand.co.test"].status == "expired"  # 01.05.2026 23.00 UTC
    assert "registrar" not in domains["unknown.test"].attributes  # RDAP 404: a host name, no RDAP fields
    ips = await by_type(runtime, "ip_address")
    assert set(ips) == {
        "web-1",
        "192.0.2.10",
        "192.0.2.20",
        "2001:db8::1",
    }  # 192.0.2.11 matched the existing IP
    assert ips["web-1"].id == existing_ip["id"]
    assert await relations(runtime) == {
        ("Shop", "192.0.2.10"),
        ("Shop", "web-1"),
        ("Shop", "2001:db8::1"),
        ("www.shop.test", "192.0.2.10"),
        ("soon.test", "192.0.2.20"),
    }
    assert any("rdap.co-registry.test/rdap/domain/brand.co.test" in u for u in fakes["requests"])
    # the answer changes: the old relation goes after stale_after_runs (here 1) complete runs
    FakeResolver.answers[("soon.test", "A")] = ["192.0.2.21"]
    run = await run_connector(runtime, "dns1")
    assert run.counts["relations_removed"] == 1 and run.counts["relations_created"] == 1
    assert ("soon.test", "192.0.2.21") in await relations(runtime)
    assert ("soon.test", "192.0.2.20") not in await relations(runtime)


async def test_failures_keep_links_and_relations(
    api: httpx.AsyncClient, runtime: Runtime, fakes: dict[str, Any]
) -> None:
    await make_instance(
        runtime,
        "dns1",
        kind="dns",
        config={"domains": ["shop.test", "broken.test", "slow.test"], "include_domain_assets": False},
        stale_after_runs=1,
        stale_guard_percent=None,
    )
    run = await run_connector(runtime, "dns1")
    assert run.status == "completed_with_errors"
    assert sorted(f["key"] for f in run.failed_scopes) == ["domain:broken.test", "domain:slow.test"]
    FakeResolver.answers[("shop.test", "A")] = resolve.ResolveFailed("A shop.test: timed out")
    before = await relations(runtime)
    run = await run_connector(runtime, "dns1")
    assert run.stale_phase == "done" or run.stale_phase is not None
    async with runtime.db.sessionmaker() as s:
        links = (await s.scalars(select(ConnectorLink))).all()
    assert all(not lk.stale and lk.missed_runs == 0 for lk in links)  # covered by the failed scope
    assert await relations(runtime) == before
    # RDAP throttling: one 429, then no further queries to that server
    fakes["throttle"] = True
    FakeResolver.answers[("shop.test", "A")] = ["192.0.2.10"]
    fakes["requests"].clear()
    await patch_instance(
        runtime, "dns1", config={"domains": ["shop.test", "soon.test"], "include_domain_assets": False}
    )
    run = await run_connector(runtime, "dns1")
    assert run.status == "succeeded"
    assert sum("rdap.registry.test" in u for u in fakes["requests"]) == 1


async def test_skip_listed_domains_propose_mode_and_policy(
    api: httpx.AsyncClient, runtime: Runtime, fakes: dict[str, Any]
) -> None:
    await make_instance(
        runtime,
        "dns1",
        kind="dns",
        config={"domains": ["shop.test"], "create_domains": False, "include_domain_assets": False},
    )
    run = await run_connector(runtime, "dns1")
    assert run.counts["created"] == 0 and run.counts["warnings"] == 1
    await patch_instance(
        runtime, "dns1", config={"domains": ["shop.test"], "include_domain_assets": False}, mode="propose"
    )
    run = await run_connector(runtime, "dns1")
    assert run.counts["proposed"] >= 1 and run.counts["created"] == 0
    r = await api.post(f"{API}/connector-kinds/dns/test", json={"config": {"domains": ["shop.test"]}})
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    assert ["shop.test A", "192.0.2.10, 192.0.2.11"] in [
        [d["label"], d["value"]] for d in r.json()["details"]
    ]
    r = await api.post(
        f"{API}/connector-kinds/dns/test", json={"config": {"domains": [], "include_domain_assets": False}}
    )
    assert r.status_code == 422
    r = await api.post(
        f"{API}/connector-kinds/dns/test",
        json={"config": {"domains": ["x.test"], "resolvers": ["169.254.169.254"]}},
    )
    assert r.json()["ok"] is False and "blocked" in r.text
    # dynamic allowlist: an RDAP host outside the bootstrap file is refused
    fakes["domains"]["evil.test"] = {}
    BOOTSTRAP["services"].append([["evil"], ["https://rdap.evil.example/"]])
    try:
        from assetra.core.connectors.context import OutboundRefused, RunContext, RunLog
        from assetra.core.connectors.sdk import OutboundPolicy

        ctx = RunContext(
            rt=runtime,
            instance_id="x",
            instance_name="x",
            run_id=None,
            dry_run=False,
            now=NOW,
            policy=OutboundPolicy(http_hosts=frozenset({"data.iana.org"})),
            log=RunLog(clock.now),
        )
        with pytest.raises(OutboundRefused, match="cannot add hosts"):
            ctx.allow_http_host("rdap.evil.example", "test")
        with pytest.raises(OutboundRefused, match="allowlist"):
            await ctx.http.get("https://rdap.evil.example/domain/x.evil")
        await ctx.aclose()
    finally:
        BOOTSTRAP["services"].pop()


async def test_new_domain_subscriber_starts_partial_run(
    api: httpx.AsyncClient, runtime: Runtime, fakes: dict[str, Any]
) -> None:
    await make_instance(runtime, "dns1", kind="dns", config={"domains": []})
    runner = JobRunner(runtime, worker_id="t")
    r = await api.post(
        f"{API}/assets",
        json={"type_key": "domain", "name": "Shop", "attributes": {"domain_name": "shop.test"}},
    )
    assert r.status_code == 201
    await runner.run_until_idle()
    async with runtime.db.sessionmaker() as s:
        run = (await s.scalars(select(ConnectorRun))).one()
        assert run.trigger == "event" and run.partial is True and run.status == "succeeded"
        assert run.scope == {"asset_ids": [r.json()["id"]]}
    assert (await by_type(runtime, "domain"))["Shop"].attributes["registrar"] == "Example Registrar AG"
    # created by the connector itself: no event-triggered run
    FakeResolver.answers[("new.test", "A")] = []
    await patch_instance(runtime, "dns1", config={"domains": ["new.test"]})
    await run_connector(runtime, "dns1")
    await runner.run_until_idle()
    async with runtime.db.sessionmaker() as s:
        triggers = sorted(r.trigger for r in (await s.scalars(select(ConnectorRun))).all())
    assert triggers == ["event", "manual"]
    # busy instance: the delivery is retried later
    async with runtime.db.writing() as s:
        from assetra.core.connectors import instances, runs

        inst = await instances.get_instance(s, "dns1", for_update=True)
        await runs.start_run(s, runtime.modules, inst, ctx=None, trigger="manual", dry_run=False, scope=None)
        await s.commit()
    r = await api.post(
        f"{API}/assets",
        json={"type_key": "domain", "name": "Other", "attributes": {"domain_name": "other.test"}},
    )
    outbox = runner.outbox
    await outbox.fan_out()
    await outbox.deliver_due()
    await outbox.wait_idle()
    async with runtime.db.sessionmaker() as s:
        pending = (
            await s.scalars(
                select(EventDelivery).where(
                    EventDelivery.subscriber_id == "conn_dns.new-domain", EventDelivery.status == "pending"
                )
            )
        ).all()
    assert len(pending) == 1 and "retry later" in (pending[0].last_error or "")
