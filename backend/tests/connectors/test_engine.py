"""Reconciliation engine with the fake kind: identity, merge rules, idempotency, stale handling, relations."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from assetkit import API, create, patch
from connkit import ADMIN, count, make_instance, patch_instance, run_connector
from fakekind import FEED, Hook, obj
from sqlalchemy import select

from assetra.core.connectors.sdk import AssetRef, ExternalObject, ExternalRelation, ObjectRef, ScopeFailed
from assetra.core.models import (
    Asset,
    AttributeSource,
    ChangeEvent,
    ConnectorLink,
    ConnectorRunItem,
    ConnectorRunLog,
    EventOutbox,
    Relation,
    RelationSource,
)
from assetra.core.runtime import Runtime


async def assets_by_name(rt: Runtime) -> dict[str, Asset]:
    async with rt.db.sessionmaker() as s:
        return {a.name: a for a in (await s.scalars(select(Asset).where(Asset.deleted_at.is_(None)))).all()}


async def items(rt: Runtime, run_id: str) -> list[ConnectorRunItem]:
    async with rt.db.sessionmaker() as s:
        return list(
            (
                await s.scalars(
                    select(ConnectorRunItem)
                    .where(ConnectorRunItem.run_id == run_id)
                    .order_by(ConnectorRunItem.seq)
                )
            ).all()
        )


async def links(rt: Runtime, instance_id: str = "fake1") -> dict[str, ConnectorLink]:
    async with rt.db.sessionmaker() as s:
        rows = (await s.scalars(select(ConnectorLink).where(ConnectorLink.instance_id == instance_id))).all()
        return {r.external_id: r for r in rows}


async def test_create_then_idempotent_second_run(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime)
    FEED["fake1"] = [
        obj("a", name="Alpha", serial="AA:01", os="Linux", ram_gb=8),
        obj("b", name="Bravo", serial="BB-02", os="Windows"),
        obj("s1", "service", name="Web", url="https://web.example.internal"),
    ]
    run = await run_connector(runtime)
    assert run.status == "succeeded", run.error
    assert run.counts["created"] == 3 and run.counts["seen"] == 3 and run.counts["errors"] == 0
    assert run.stale_phase == "applied"
    found = await assets_by_name(runtime)
    assert found["Alpha"].attributes["serial"] == "AA:01"
    assert found["Alpha"].status  # default status
    run_items = await items(runtime, run.id)
    assert [i.action for i in run_items] == ["create", "create", "create"]
    assert run_items[0].changes["attributes.serial"] == {"old": None, "new": "AA:01"}
    async with runtime.db.sessionmaker() as s:
        ev = (
            await s.scalars(
                select(ChangeEvent).where(
                    ChangeEvent.asset_id == found["Alpha"].id, ChangeEvent.action == "created"
                )
            )
        ).one()
        assert ev.source == "connector:fake1"
        assert (
            ev.context is not None
            and ev.context["run_id"] == run.id
            and ev.context["connector_id"] == "fake1"
        )
        src = await s.get(AttributeSource, (found["Alpha"].id, "serial"))
        assert src is not None and src.source == "connector:fake1" and src.run_id == run.id

    before = {
        m: await count(runtime, m) for m in (ChangeEvent, EventOutbox, Asset, Relation, AttributeSource)
    }
    run2 = await run_connector(runtime)
    assert run2.status == "succeeded"
    assert run2.counts["unchanged"] == 3 and run2.counts["created"] == 0 and run2.counts["updated"] == 0
    after = {m: await count(runtime, m) for m in (ChangeEvent, EventOutbox, Asset, Relation, AttributeSource)}
    # only the run's own "finished" history row and its event are new
    assert after[ChangeEvent] == before[ChangeEvent] + 2  # run_requested + finished
    assert after[EventOutbox] == before[EventOutbox] + 1
    assert after[Asset] == before[Asset] and after[Relation] == before[Relation]
    assert after[AttributeSource] == before[AttributeSource]
    assert await items(runtime, run2.id) == []


async def test_match_rule_with_hex_normaliser_and_ambiguity(api: httpx.AsyncClient, runtime: Runtime) -> None:
    manual = await create(api, type_key="appliance", name="Manual box", attributes={"serial": "ab:cd:01"})
    await create(api, type_key="appliance", name="Twin 1", attributes={"serial": "ff-01"})
    await create(api, type_key="workstation", name="Twin 2", attributes={"serial": "FF:01-x"})
    await make_instance(runtime)
    FEED["fake1"] = [obj("m", name="Reported", serial="ABCD01", os="Linux"), obj("x", serial="ff01")]
    run = await run_connector(runtime)
    assert run.status == "succeeded", run.error
    assert run.counts["matched"] == 2 and run.counts["created"] == 0
    lk = await links(runtime)
    assert lk["m"].asset_id == manual["id"]
    found = await assets_by_name(runtime)
    assert "Manual box" in found  # name is create-only
    assert found["Manual box"].attributes["os"] == "Linux"
    assert lk["x"].asset_id == found["Twin 1"].id  # workstations are not appliances
    by_action = {i.external_id: i for i in await items(runtime, run.id)}
    assert by_action["m"].action == "link" and by_action["m"].message == "matched on [serial]"


async def test_ambiguous_match_is_an_error(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await create(api, type_key="appliance", name="One", attributes={"serial": "AB-12"})
    await create(api, type_key="appliance", name="Two", attributes={"serial": "ab:12"})
    await make_instance(runtime)
    FEED["fake1"] = [obj("q", serial="AB12")]
    run = await run_connector(runtime)
    assert run.status == "completed_with_errors"
    assert run.counts["errors"] == 1 and run.counts["created"] == 0
    (item,) = await items(runtime, run.id)
    assert item.action == "error" and item.message == "ambiguous match on [serial]: 2 assets"


async def test_merge_rules_locks_and_clearing(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime)
    FEED["fake1"] = [obj("a", name="Alpha", serial="S1", os="Linux", ram_gb=8, contact="ops@example.com")]
    await run_connector(runtime)
    alpha = (await assets_by_name(runtime))["Alpha"]
    # a person changes os (manual value) and locks ram_gb
    r = await patch(api, {"id": alpha.id, "version": alpha.version}, attributes={"os": "Windows"})
    assert r.status_code == 200, r.text
    r = await api.post(f"{API}/assets/{alpha.id}/locks", json={"lock": ["ram_gb"], "reason": "sized by hand"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sources"]["ram_gb"]["locked"] is True
    assert body["sources"]["ram_gb"]["lock_reason"] == "sized by hand"
    FEED["fake1"] = [obj("a", name="Alpha renamed", serial="S1", os="Linux", ram_gb=16, contact=None)]
    run = await run_connector(runtime)
    assert run.status == "succeeded", run.error
    assert run.counts["fields_locked"] == 1 and run.counts["updated"] == 1
    fresh = (await assets_by_name(runtime))["Alpha"]  # name is create-only
    assert fresh.attributes["os"] == "Linux"  # manual value overwritten (rule 7)
    assert fresh.attributes["ram_gb"] == 8  # locked
    assert "contact" not in fresh.attributes  # cleared: written by this instance (rule 8)
    # a value not written by the instance is not cleared by a reported null
    r = await patch(api, {"id": fresh.id, "version": fresh.version}, attributes={"contact": "me@example.com"})
    assert r.status_code == 200
    FEED["fake1"] = [obj("a", serial="S1", os="Linux", ram_gb=16, contact=None, admin_note="x")]
    await run_connector(runtime)
    fresh = (await assets_by_name(runtime))["Alpha"]
    assert fresh.attributes["contact"] == "me@example.com"
    assert fresh.attributes["admin_note"] == "x"


async def test_source_of_truth_and_incumbent(api: httpx.AsyncClient, runtime: Runtime) -> None:
    r = await api.get(f"{API}/types/machine")
    machine = r.json()
    fields = machine["fields"]
    fields["os"]["source_of_truth"] = "manual"
    r = await api.patch(
        f"{API}/types/machine", json={"fields": fields}, headers={"If-Match": f'"{machine["version"]}"'}
    )
    assert r.status_code == 200, r.text
    bad = dict(fields)
    bad["os"] = {**fields["os"], "source_of_truth": "somebody"}
    r = await api.patch(
        f"{API}/types/machine", json={"fields": bad}, headers={"If-Match": f'"{r.json()["version"]}"'}
    )
    assert r.status_code == 422
    assert any(e["field"].endswith("os.source_of_truth") for e in r.json()["errors"])

    await make_instance(runtime, "one")
    await make_instance(runtime, "two")
    FEED["one"] = [obj("x", name="Shared", serial="Z1", os="Linux", ram_gb=4)]
    FEED["two"] = [obj("x2", serial="Z1", os="Windows", ram_gb=32)]
    await run_connector(runtime, "one")
    run = await run_connector(runtime, "two")
    shared = (await assets_by_name(runtime))["Shared"]
    assert shared.attributes.get("os") is None  # source_of_truth manual: never written by connectors
    assert shared.attributes["ram_gb"] == 4  # incumbent "one" keeps the field
    assert run.counts["fields_conflicting"] >= 1
    await patch_instance(runtime, "one", enabled=False)
    await run_connector(runtime, "two")
    shared = (await assets_by_name(runtime))["Shared"]
    assert shared.attributes["ram_gb"] == 32  # incumbent disabled: the other instance may write


async def test_stale_detection_failed_scopes_guard_and_unstale(
    api: httpx.AsyncClient, runtime: Runtime
) -> None:
    await make_instance(runtime, stale_after_runs=2, stale_guard_percent=None)
    a = ExternalObject("appliance", "a", {"name": "A", "serial": "1"}, scope="site:1")
    b = ExternalObject("appliance", "b", {"name": "B", "serial": "2"}, scope="site:2")
    FEED["fake1"] = [a, b]
    await run_connector(runtime)
    FEED["fake1"] = [a, ScopeFailed("site:2", "unreachable")]
    run = await run_connector(runtime)
    assert run.status == "completed_with_errors"
    assert run.failed_scopes == [{"key": "site:2", "message": "unreachable"}]
    assert (await links(runtime))["b"].missed_runs == 0  # covered by the failed scope
    FEED["fake1"] = [a]
    await run_connector(runtime)
    assert (await links(runtime))["b"].missed_runs == 1
    run = await run_connector(runtime)
    lk = (await links(runtime))["b"]
    assert lk.stale is True and lk.stale_since is not None and run.counts["stale"] == 1
    r = await api.get(f"{API}/assets", params={"stale": "true"})
    assert [x["name"] for x in r.json()["items"]] == ["B"]
    assert r.json()["items"][0]["stale"] is True
    r = await api.get(f"{API}/assets", params={"filter": "connector:fake1 AND stale:false"})
    assert [x["name"] for x in r.json()["items"]] == ["A"]
    FEED["fake1"] = [a, b]
    run = await run_connector(runtime)
    assert run.counts["unstale"] == 1
    assert (await links(runtime))["b"].stale is False
    actions = [i.action for i in await items(runtime, run.id)]
    assert "unstale" in actions
    # partial runs never count as complete
    run = await run_connector(runtime, scope={"asset_ids": [(await links(runtime))["a"].asset_id]})
    assert run.stale_phase == "skipped_partial"


async def test_stale_guard(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, stale_after_runs=1, stale_guard_percent=50)
    FEED["fake1"] = [obj(f"o{i}", name=f"O{i}", serial=f"{i}") for i in range(12)]
    await run_connector(runtime)
    FEED["fake1"] = [obj("o0", name="O0", serial="0")]
    run = await run_connector(runtime)
    assert run.stale_phase == "skipped_guard"
    assert run.counts["warnings"] >= 1 and run.counts["stale"] == 0


async def test_relations_created_kept_and_removed(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, stale_after_runs=1, stale_guard_percent=None)
    server = ExternalObject("appliance", "srv", {"name": "Server", "serial": "S"})
    web = ExternalObject(
        "service",
        "web",
        {"name": "Web", "url": "https://web.example.internal"},
        relations=[ExternalRelation("hosted_on", ObjectRef("appliance", "srv"))],
    )
    FEED["fake1"] = [web, server]
    run = await run_connector(runtime)
    assert run.counts["relations_created"] == 1, run.counts
    async with runtime.db.sessionmaker() as s:
        rel = (await s.scalars(select(Relation))).one()
        assert rel.origin == "connector:fake1"
        assert (await s.scalars(select(RelationSource))).one().relation_id == rel.id
    found = await assets_by_name(runtime)
    r = await api.get(f"{API}/assets/{found['Web'].id}/relations")
    view = r.json()["items"][0]
    assert view["origin"] == "connector" and view["reported_by"][0]["id"] == "fake1"
    # a manual relation reported by the connector stays manual and is never removed
    other = await create(api, type_key="appliance", name="Peer", attributes={"serial": "P"})
    r = await api.post(
        f"{API}/assets/{found['Server'].id}/relations",
        json={"type_key": "paired_with", "target_id": other["id"], "direction": "out"},
    )
    assert r.status_code == 201, r.text
    server.relations = [ExternalRelation("paired_with", AssetRef(other["id"]))]
    FEED["fake1"] = [web, server]
    run = await run_connector(runtime)
    assert run.counts["relations_created"] == 0
    # the relation disappears from the source: the connector relation goes, the manual one stays
    web.relations = []
    server.relations = []
    run = await run_connector(runtime)
    assert run.counts["relations_removed"] == 1, run.counts
    async with runtime.db.sessionmaker() as s:
        left = (await s.scalars(select(Relation))).all()
        assert [r.type_key for r in left] == ["paired_with"] and left[0].origin is None


async def test_propose_accept_reject(api: httpx.AsyncClient, runtime: Runtime) -> None:
    existing = await create(api, type_key="appliance", name="Known", attributes={"serial": "K1"})
    await make_instance(runtime, mode="propose")
    FEED["fake1"] = [obj("n", name="New one", serial="N1", os="Linux"), obj("k", serial="K1", os="macOS")]
    run = await run_connector(runtime)
    assert run.counts["proposed"] == 2 and run.counts["created"] == 0
    r = await api.get(f"{API}/connector-proposals")
    props = {p["external_id"]: p for p in r.json()["items"]}
    assert props["n"]["kind"] == "create" and props["n"]["values"]["serial"] == "N1"
    assert props["k"]["kind"] == "link" and props["k"]["target"]["id"] == existing["id"]
    assert props["k"]["changes"]["attributes.os"] == {"old": None, "new": "macOS"}
    r = await api.post(
        f"{API}/connector-proposals/{props['n']['id']}/accept", json={"overrides": {"name": "Renamed"}}
    )
    assert r.status_code == 200, r.text
    created = r.json()["asset"]
    assert created["name"] == "Renamed" and created["attributes"]["serial"] == "N1"
    assert created["sources"]["serial"]["source"] == "connector:fake1"
    assert created["sources"]["name"]["source"] == "api"
    r = await api.post(f"{API}/connector-proposals/{props['n']['id']}/accept", json={})
    assert r.status_code == 409
    r = await api.post(f"{API}/connector-proposals/{props['k']['id']}/reject", json={"comment": "not ours"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    # the next run: the accepted object is linked, the rejected one is not proposed again
    run = await run_connector(runtime)
    assert run.counts["proposed"] == 0 and run.counts["unchanged"] == 1, run.counts
    r = await api.get(f"{API}/connector-proposals", params={"status": "all"})
    assert {p["status"] for p in r.json()["items"]} == {"accepted", "rejected"}


async def test_dry_run_matches_real_run_and_writes_nothing(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await create(api, type_key="appliance", name="Known", attributes={"serial": "K1"})
    await make_instance(runtime)
    FEED["fake1"] = [
        obj("k", serial="K1", os="Linux"),
        obj("n", name="New", serial="N1"),
        obj("dup", name="Dup", serial="N1"),  # same unique serial as "n": matches the planned asset
        ExternalObject(
            "service",
            "web",
            {"name": "Web", "url": "https://w.example.internal"},
            relations=[ExternalRelation("hosted_on", ObjectRef("appliance", "n"))],
        ),
    ]
    before = {m: await count(runtime, m) for m in (Asset, ConnectorLink, Relation)}
    dry = await run_connector(runtime, dry_run=True)
    assert dry.status in ("succeeded", "completed_with_errors"), dry.error
    assert {m: await count(runtime, m) for m in (Asset, ConnectorLink, Relation)} == before
    real = await run_connector(runtime)

    def shape(rows: list[ConnectorRunItem]) -> list[tuple[Any, ...]]:
        return [(i.action, i.type_key, i.external_id, i.message) for i in rows]

    assert shape(await items(runtime, dry.id)) == shape(await items(runtime, real.id))
    assert dry.counts == real.counts


async def test_unique_conflict_replans_to_link(
    api: httpx.AsyncClient, runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    from assetra.core.connectors.engine import run as engine_run

    monkeypatch.setattr(engine_run, "BATCH", 1)
    await make_instance(runtime)

    async def create_manual() -> None:
        await create(api, type_key="appliance", name="Typed by hand", attributes={"serial": "u1"})

    FEED["fake1"] = [
        obj("first", name="First", serial="F"),
        Hook(create_manual),
        obj("u", name="U", serial="u1"),
    ]
    run = await run_connector(runtime)
    assert run.status == "succeeded", (run.error, run.counts)
    lk = await links(runtime)
    found = await assets_by_name(runtime)
    assert lk["u"].asset_id == found["Typed by hand"].id
    assert "U" not in found


async def test_fetch_failure_and_object_errors(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime)
    FEED["fake1"] = [
        obj("a", name="A", serial="1"),
        obj("bad", "nonsense", name="X"),
        RuntimeError("source down"),
    ]
    run = await run_connector(runtime)
    assert run.status == "failed" and "source down" in (run.error or "")
    assert run.stale_phase == "skipped_failed"
    assert run.counts["created"] == 1 and run.counts["errors"] == 1
    async with runtime.db.sessionmaker() as s:
        lines = (await s.scalars(select(ConnectorRunLog).where(ConnectorRunLog.run_id == run.id))).all()
        assert any(ln.level == "error" for ln in lines)


async def test_soft_deleted_asset_is_skipped(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime)
    FEED["fake1"] = [obj("a", name="A", serial="1")]
    await run_connector(runtime)
    a = (await assets_by_name(runtime))["A"]
    r = await api.delete(f"{API}/assets/{a.id}")
    assert r.status_code == 204
    run = await run_connector(runtime)
    assert run.counts["skipped"] == 1
    assert [i.message for i in await items(runtime, run.id)] == ["asset is deleted"]
    assert ADMIN.kind == "system"
