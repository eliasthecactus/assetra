"""conn_tls against local TLS servers: mapping, matching, relations, failures, renewal, outbound policy."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from fastapi import FastAPI
from sqlalchemy import select

from assetra.api.deps import get_auth
from assetra.core import clock, outbound
from assetra.core.connectors.context import OutboundRefused, RunContext, RunLog
from assetra.core.connectors.sdk import OutboundPolicy
from assetra.core.models import Asset, ConnectorLink, Relation
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime
from assetra_modules.conn_tls.kind import colon_hex, fingerprint
from assetra_modules.conn_tls.tests.certs import Issued, Pki, TlsServer, ec_key, issue, rsa_key
from tests.connectors.connkit import make_instance, patch_instance, run_connector

API = "/api/v1"
NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
ADMIN = AuthContext.system(source="api", name="test-admin")


@pytest.fixture(autouse=True)
def fixed_clock() -> Iterator[clock.FakeClock]:
    c = clock.FakeClock(NOW)
    clock.set_clock(c)
    yield c
    clock.set_clock(None)


@pytest.fixture(scope="module")
def pki() -> Pki:
    return Pki(NOW)


@pytest.fixture
async def servers() -> AsyncIterator[list[TlsServer]]:
    started: list[TlsServer] = []
    yield started
    for s in started:
        await s.stop()


@pytest.fixture
def api(app: FastAPI, client: httpx.AsyncClient) -> httpx.AsyncClient:
    async def _ctx() -> AuthContext:
        return ADMIN

    app.dependency_overrides[get_auth] = _ctx
    return client


async def serve(servers: list[TlsServer], issued: Issued, **kw: Any) -> int:
    srv = await TlsServer(issued, **kw).start()
    servers.append(srv)
    return srv.port


def ep(port: int, **kw: Any) -> dict[str, Any]:
    return {"host": "127.0.0.1", "port": port, **kw}


async def certs(rt: Runtime) -> dict[str, Asset]:
    async with rt.db.sessionmaker() as s:
        rows = (await s.scalars(select(Asset).where(Asset.type_key == "tls_certificate"))).all()
    return {str(a.attributes["subject"]).split("CN=")[1].split(",")[0]: a for a in rows}


async def test_mapping_key_types_chain_and_status(
    api: httpx.AsyncClient, runtime: Runtime, pki: Pki, servers: list[TlsServer]
) -> None:
    leaves = {
        "rsa.example.test": pki.leaf("rsa.example.test", sans=["rsa.example.test", "10.1.2.3"]),
        "p256.example.test": pki.leaf("p256.example.test", key=ec_key(ec.SECP256R1())),
        "p384.example.test": pki.leaf("p384.example.test", key=ec_key(ec.SECP384R1())),
        "ed.example.test": pki.leaf("ed.example.test", key=ed25519.Ed25519PrivateKey.generate()),
        "old.example.test": pki.leaf("old.example.test", days_before=400, days_after=-5),
        "soon.example.test": pki.leaf("soon.example.test", days_after=10),
        "self.example.test": issue("self.example.test", now=NOW, key=ed25519.Ed25519PrivateKey.generate()),
    }
    endpoints = [ep(await serve(servers, issued)) for issued in leaves.values()]
    await make_instance(runtime, "tls1", kind="tls", config={"endpoints": endpoints})
    run = await run_connector(runtime, "tls1")
    assert run.status == "succeeded", (run.error, run.counts)
    assert run.counts["created"] == 7
    found = await certs(runtime)
    rsa_cert = found["rsa.example.test"]
    a = rsa_cert.attributes
    der = leaves["rsa.example.test"].cert.public_bytes(
        __import__("cryptography").hazmat.primitives.serialization.Encoding.DER
    )
    assert a["fingerprint_sha256"] == colon_hex(fingerprint(der)) and len(a["fingerprint_sha256"]) == 95
    assert a["key_type"] == "RSA-2048" and a["self_signed"] is False
    assert a["signature_algorithm"] == "sha256WithRSAEncryption"
    assert a["sans"] == ["rsa.example.test", "10.1.2.3"]
    assert a["issuer"] == "CN=Test Intermediate,O=Assetra Test"
    assert a["chain"] == ["CN=Test Intermediate,O=Assetra Test", "CN=Test Root CA,O=Assetra Test"]
    assert a["certificate_serial"] == format(leaves["rsa.example.test"].cert.serial_number, "X")
    assert rsa_cert.name == f"rsa.example.test ({(NOW + timedelta(days=365)).date().isoformat()})"
    assert rsa_cert.status == "active"
    assert {
        k: found[k].attributes["key_type"]
        for k in ("p256.example.test", "p384.example.test", "ed.example.test")
    } == {
        "p256.example.test": "ECDSA-P256",
        "p384.example.test": "ECDSA-P384",
        "ed.example.test": "Ed25519",
    }
    assert found["old.example.test"].status == "expired"
    assert found["soon.example.test"].status == "expiring"
    assert found["self.example.test"].attributes["self_signed"] is True
    assert found["self.example.test"].attributes["signature_algorithm"] == "ed25519"
    assert found["self.example.test"].attributes.get("chain", []) == []
    # unchanged second run: nothing written
    again = await run_connector(runtime, "tls1")
    assert again.counts["unchanged"] == 7 and again.counts["updated"] == 0


async def test_weak_rsa_key_and_legacy_tls(
    api: httpx.AsyncClient, runtime: Runtime, pki: Pki, servers: list[TlsServer]
) -> None:
    weak = pki.leaf("weak.example.test", key=rsa_key(1024))
    port = await serve(servers, weak, legacy_only=True)
    await make_instance(runtime, "tls1", kind="tls", config={"endpoints": [ep(port)]})
    run = await run_connector(runtime, "tls1")
    assert (
        run.status == "completed_with_errors" and run.failed_scopes[0]["key"] == f"endpoint:127.0.0.1:{port}"
    )
    await patch_instance(runtime, "tls1", config={"endpoints": [ep(port)], "allow_legacy_tls": True})
    run = await run_connector(runtime, "tls1")
    assert run.status == "succeeded", (run.error, run.failed_scopes)
    assert (await certs(runtime))["weak.example.test"].attributes["key_type"] == "RSA-1024"


async def test_matching_manual_certificates(
    api: httpx.AsyncClient, runtime: Runtime, pki: Pki, servers: list[TlsServer]
) -> None:
    from cryptography.hazmat.primitives.serialization import Encoding

    one = pki.leaf("one.example.test")
    two = pki.leaf("two.example.test")
    three = pki.leaf("three.example.test")
    fp_one = fingerprint(one.cert.public_bytes(Encoding.DER))
    manual = []
    for label, attrs in (
        ("Manual one", {"subject": "CN=one", "fingerprint_sha256": colon_hex(fp_one)}),
        (
            "Manual two",
            {"subject": "CN=two", "fingerprint_sha256": fingerprint(two.cert.public_bytes(Encoding.DER))},
        ),
        (
            "Manual three",
            {
                "subject": "CN=three",
                "certificate_serial": ":".join(
                    f"{three.cert.serial_number:X}"[i : i + 2] for i in range(0, 8, 2)
                )
                + f"{three.cert.serial_number:X}"[8:].lower(),
                "issuer": "CN=Test Intermediate,O=Assetra Test",
            },
        ),
    ):
        r = await api.post(
            f"{API}/assets", json={"type_key": "tls_certificate", "name": label, "attributes": attrs}
        )
        assert r.status_code == 201, r.text
        manual.append(r.json())
    endpoints = [ep(await serve(servers, c)) for c in (one, two, three)]
    await make_instance(runtime, "tls1", kind="tls", config={"endpoints": endpoints})
    run = await run_connector(runtime, "tls1")
    assert run.status == "succeeded", run.counts
    assert run.counts["created"] == 0 and run.counts["matched"] == 3
    async with runtime.db.sessionmaker() as s:
        links = {lk.asset_id for lk in (await s.scalars(select(ConnectorLink))).all()}
        names = {a.id: a.name for a in (await s.scalars(select(Asset))).all()}
    assert links == {m["id"] for m in manual}
    assert {names[i] for i in links} == {"Manual one", "Manual two", "Manual three"}  # name is create-only


async def test_relations_failures_and_renewal(
    api: httpx.AsyncClient, runtime: Runtime, pki: Pki, servers: list[TlsServer]
) -> None:
    web = (
        await api.post(
            f"{API}/assets",
            json={"type_key": "domain", "name": "shop", "attributes": {"domain_name": "shop.example.test"}},
        )
    ).json()
    app_asset = (
        await api.post(
            f"{API}/assets",
            json={
                "type_key": "domain",
                "name": "portal",
                "attributes": {"domain_name": "portal.example.test"},
            },
        )
    ).json()
    old = pki.leaf("shop.example.test")
    port = await serve(servers, old, by_sni={"shop.example.test": old})
    down = await serve(servers, pki.leaf("down.example.test"))
    await servers[-1].stop()
    servers.pop()
    config = {
        "endpoints": [ep(port, sni="shop.example.test", asset_id=app_asset["id"]), ep(down)],
    }
    await make_instance(
        runtime, "tls1", kind="tls", config=config, stale_after_runs=1, stale_guard_percent=None
    )
    run = await run_connector(runtime, "tls1")
    assert run.status == "completed_with_errors"
    assert [f["key"] for f in run.failed_scopes] == [f"endpoint:127.0.0.1:{down}"]
    assert run.counts["relations_created"] == 2
    cert = (await certs(runtime))["shop.example.test"]
    async with runtime.db.sessionmaker() as s:
        rels = {(r.from_id, r.to_id, r.type_key) for r in (await s.scalars(select(Relation))).all()}
    assert rels == {(web["id"], cert.id, "secured_by"), (app_asset["id"], cert.id, "secured_by")}

    # renewal: a new certificate on the same endpoint is a new asset; the old one goes stale, its relations go
    servers[0]._server.close()  # type: ignore[union-attr]
    await servers[0]._server.wait_closed()  # type: ignore[union-attr]
    new = pki.leaf("shop.example.test", days_after=400)
    port2 = await serve(servers, new, by_sni={"shop.example.test": new})
    config["endpoints"][0]["port"] = port2
    await patch_instance(runtime, "tls1", config=config)
    run = await run_connector(runtime, "tls1")
    assert run.counts["created"] == 1 and run.counts["stale"] == 1
    assert run.counts["relations_removed"] == 2
    async with runtime.db.sessionmaker() as s:
        old_row = await s.get(Asset, cert.id)
        assert old_row is not None and old_row.deleted_at is None  # stale, not deleted
        stale = (await s.scalars(select(ConnectorLink).where(ConnectorLink.asset_id == cert.id))).one()
        assert stale.stale is True
        targets = {r.to_id for r in (await s.scalars(select(Relation))).all()}
    assert cert.id not in targets


async def test_connection_test_and_outbound_policy(
    api: httpx.AsyncClient, runtime: Runtime, pki: Pki, servers: list[TlsServer]
) -> None:
    port = await serve(servers, pki.leaf("t.example.test"))
    r = await api.post(f"{API}/connector-kinds/tls/test", json={"config": {"endpoints": [ep(port)]}})
    assert r.status_code == 200 and r.json()["ok"] is True, r.text
    labels = [d["label"] for d in r.json()["details"]]
    assert f"127.0.0.1:{port} subject" in labels and f"127.0.0.1:{port} TLS version" in labels
    r = await api.post(
        f"{API}/connector-kinds/tls/test", json={"config": {"endpoints": [ep(port), ep(port)]}}
    )
    assert r.status_code == 422
    r = await api.get(f"{API}/connector-kinds/tls")
    kind = r.json()
    assert (
        kind["module"] == "conn_tls"
        and kind["default_schedule"] == "0 */6 * * *"
        and kind["secrets_schema"] is None
    )
    assert (
        kind["config_schema"]["properties"]["endpoints"]["items"]["properties"]["asset_id"]["format"]
        == "asset-ref"
    )

    ctx = RunContext(
        rt=runtime,
        instance_id="x",
        instance_name="x",
        run_id=None,
        dry_run=False,
        now=NOW,
        policy=OutboundPolicy(tcp_endpoints=frozenset({("127.0.0.1", port)})),
        log=RunLog(clock.now),
    )
    with pytest.raises(OutboundRefused, match="not a configured endpoint"):
        await ctx.open_tcp("127.0.0.1", port + 1)
    with pytest.raises(OutboundRefused, match="not in the connector's outbound allowlist"):
        await ctx.http.get("https://elsewhere.example.test/")
    outbound.set_deny_cidrs(["127.0.0.0/8"])
    try:
        with pytest.raises(OutboundRefused, match="DENY_CIDRS"):
            await ctx.open_tcp("127.0.0.1", port)
        r = await api.post(f"{API}/connector-kinds/tls/test", json={"config": {"endpoints": [ep(port)]}})
        assert r.json()["ok"] is False and "DENY_CIDRS" in r.text
    finally:
        outbound.set_deny_cidrs([])
        await ctx.aclose()


async def test_disabling_the_module_cancels_queued_runs(api: httpx.AsyncClient, runtime: Runtime) -> None:
    from assetra.core.connectors import instances, runs
    from assetra.core.models import ConnectorRun, JobRun

    await make_instance(runtime, "tls1", kind="tls", config={"endpoints": [ep(1)]})
    async with runtime.db.writing() as s:
        inst = await instances.get_instance(s, "tls1", for_update=True)
        run = await runs.start_run(
            s, runtime.modules, inst, ctx=None, trigger="manual", dry_run=False, scope=None
        )
        run_id, job_id = run.id, run.job_run_id
        await s.commit()
    r = await api.post(f"{API}/admin/modules/conn_tls/disable")
    assert r.status_code == 200, r.text
    async with runtime.db.sessionmaker() as s:
        crun = await s.get(ConnectorRun, run_id)
        job = await s.get(JobRun, job_id)
    assert crun is not None and crun.status == "cancelled" and crun.error == "module conn_tls was disabled"
    assert job is not None and job.status == "cancelled"
    r = await api.get(f"{API}/connectors/tls1")
    assert r.json()["kind_available"] is False
    r = await api.post(f"{API}/connectors/tls1/run", json={})
    assert r.status_code == 409 and r.json()["code"] == "kind_unavailable"
