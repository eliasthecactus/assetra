"""Connector API: kinds, instances (secrets, reauth, versions), runs, links, sources, locks, review queue."""

from __future__ import annotations

import httpx
import pytest
from assetkit import API, create, make_principal, use, user_ctx
from connkit import make_instance, run_connector
from fakekind import FEED, FakeKind, obj
from fastapi import FastAPI
from sqlalchemy import select

from assetra.core.connectors.sdk import ExternalObject
from assetra.core.db import utcnow
from assetra.core.jobs.runner import JobRunner
from assetra.core.models import ConnectorInstance, ConnectorProposal
from assetra.core.rbac import AuthContext, Grant, Scope
from assetra.core.runtime import Runtime

BASE = {"id": "lab", "kind": "fake", "name": "Lab", "config": {"label": "lab"}}


def fresh_user(pid: str, perms: set[str], scope: dict[str, list[str]] | None = None) -> AuthContext:
    """A user that re-authenticated just now (sensitive actions pass)."""
    return AuthContext(
        principal_id=pid,
        display_name="user",
        kind="user",
        source="ui",
        grants=[Grant(frozenset(perms), Scope.from_json(scope))],
        auth_source="local",
        session_id="s1",
        reauth_at=utcnow(),
    )


async def drain(rt: Runtime) -> None:
    await JobRunner(rt, worker_id="t").run_until_idle()


# -- kinds -----------------------------------------------------------------------------------------


async def test_kinds_list_and_detail(api: httpx.AsyncClient) -> None:
    r = await api.get(f"{API}/connector-kinds")
    assert r.status_code == 200
    fake = next(k for k in r.json()["items"] if k["key"] == "fake")
    assert fake["module"] == "core" and fake["available"] is True and fake["supports_partial"] is True
    r = await api.get(f"{API}/connector-kinds/fake")
    kind = r.json()
    assert kind["config_schema"]["type"] == "object"
    box = kind["config_schema"]["properties"]["box_id"]
    assert box["format"] == "asset-ref" and box["x-assetra-asset-types"] == ["appliance", "service"]
    token = kind["secrets_schema"]["properties"]["token"]
    assert token["writeOnly"] is True and token["format"] == "password"
    targets = {t["type_key"]: t for t in kind["targets"]}
    assert targets["appliance"]["match_rules"] == [["serial"]]
    assert (await api.get(f"{API}/connector-kinds/nope")).status_code == 404
    r = await api.post(
        f"{API}/connector-kinds/fake/test", json={"config": {"label": "x"}, "secrets": {"token": "t"}}
    )
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["message"] == "hello x"
    assert ["Token set", "True"] in [[d["label"], d["value"]] for d in r.json()["details"]]
    r = await api.post(f"{API}/connector-kinds/fake/test", json={"config": {"label": "boom"}})
    assert r.json()["ok"] is False and "test exploded" in r.json()["message"]
    r = await api.post(f"{API}/connector-kinds/fake/test", json={"config": {"label": "x" * 60}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "config.label"


# -- instances -------------------------------------------------------------------------------------


async def test_create_get_patch_delete(api: httpx.AsyncClient, runtime: Runtime) -> None:
    r = await api.post(
        f"{API}/connectors", json={**BASE, "secrets": {"token": "s3cret"}, "schedule": "@daily"}
    )
    assert r.status_code == 201, r.text
    assert r.headers["Location"] == "/api/v1/connectors/lab" and r.headers["ETag"] == '"1"'
    inst = r.json()
    assert inst["secrets_set"] == ["token"] and "s3cret" not in r.text
    assert inst["next_run_at"] is not None and inst["module"] == "core" and inst["kind_available"] is True
    async with runtime.db.sessionmaker() as s:
        row = await s.get(ConnectorInstance, "lab")
        assert row is not None and "s3cret" not in str(row.secrets_enc)
    r = await api.post(f"{API}/connectors", json=BASE)
    assert r.status_code == 409 and r.json()["errors"][0]["field"] == "id"
    r = await api.post(f"{API}/connectors", json={**BASE, "id": "lab2"})
    assert r.status_code == 409 and r.json()["errors"][0]["field"] == "name"
    r = await api.post(
        f"{API}/connectors",
        json={**BASE, "id": "Bad Id", "kind": "fake", "config": {"label": 5, "extra": 1}, "schedule": "nope"},
    )
    assert r.status_code == 422
    fields = {e["field"] for e in r.json()["errors"]}
    assert {"id", "config.label", "config.extra", "schedule"} <= fields

    r = await api.patch(f"{API}/connectors/lab", json={"description": "x"})
    assert r.status_code == 428
    r = await api.patch(f"{API}/connectors/lab", json={"description": "x"}, headers={"If-Match": '"7"'})
    assert r.status_code == 409
    assert r.json()["code"] == "version_conflict" and r.json()["current_version"] == 1
    r = await api.patch(
        f"{API}/connectors/lab",
        json={"secrets": {"token": None}, "config": {"label": "new"}},
        headers={"If-Match": '"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["secrets_set"] == [] and r.json()["config"]["label"] == "new" and r.json()["version"] == 2
    r = await api.patch(f"{API}/connectors/lab", json={"kind": "other"}, headers={"If-Match": '"2"'})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "kind"
    r = await api.get(f"{API}/connectors")
    assert [i["id"] for i in r.json()["items"]] == ["lab"]
    r = await api.delete(f"{API}/connectors/lab")
    assert r.status_code == 204
    assert (await api.get(f"{API}/connectors/lab")).status_code == 404


async def test_asset_ref_config_is_validated(api: httpx.AsyncClient) -> None:
    box = await create(api, type_key="appliance", name="Box")
    ws = await create(api, type_key="workstation", name="Desk")
    r = await api.post(f"{API}/connectors", json={**BASE, "config": {"box_id": ws["id"]}})
    assert r.status_code == 422
    assert r.json()["errors"] == [
        {"field": "config.box_id", "message": "must be an asset of type appliance, service"}
    ]
    r = await api.post(
        f"{API}/connectors", json={**BASE, "config": {"asset_id": "01a00000-0000-7000-8000-000000000000"}}
    )
    assert r.json()["errors"] == [{"field": "config.asset_id", "message": "unknown or unreadable asset"}]
    r = await api.post(
        f"{API}/connectors", json={**BASE, "config": {"box_id": box["id"], "asset_id": ws["id"]}}
    )
    assert r.status_code == 201, r.text


async def test_reauth_and_permissions(app: FastAPI, client: httpx.AsyncClient, runtime: Runtime) -> None:
    pid = await make_principal(runtime, "Ops")
    manage = {"connectors:read", "connectors:manage"}
    use(app, user_ctx(pid, manage))
    r = await client.post(f"{API}/connectors", json=BASE)
    assert r.status_code == 403 and r.json()["type"].endswith("reauth-required")
    use(app, fresh_user(pid, manage))
    r = await client.post(f"{API}/connectors", json=BASE)
    assert r.status_code == 201, r.text
    use(app, user_ctx(pid, manage))
    r = await client.patch(f"{API}/connectors/lab", json={"description": "d"}, headers={"If-Match": '"1"'})
    assert r.status_code == 200  # not sensitive: no reauth
    r = await client.patch(
        f"{API}/connectors/lab", json={"config": {"label": "z"}}, headers={"If-Match": '"2"'}
    )
    assert r.status_code == 403
    use(app, user_ctx(pid, {"connectors:read"}))
    assert (await client.get(f"{API}/connectors/lab")).status_code == 200
    r = await client.post(f"{API}/connectors/lab/run", json={})
    assert r.status_code == 403
    use(app, user_ctx(pid, set()))
    assert (await client.get(f"{API}/connectors")).status_code == 403
    assert (await client.get(f"{API}/connector-proposals")).status_code == 403


async def test_unavailable_kind(app: FastAPI, api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, "lab")
    runtime.modules.kinds.pop("fake")
    try:
        r = await api.get(f"{API}/connectors/lab")
        assert r.status_code == 200 and r.json()["kind_available"] is False
        r = await api.patch(
            f"{API}/connectors/lab", json={"config": {"label": "x"}}, headers={"If-Match": '"1"'}
        )
        assert r.status_code == 409 and r.json()["code"] == "kind_unavailable"
        r = await api.patch(
            f"{API}/connectors/lab", json={"description": "still"}, headers={"If-Match": '"1"'}
        )
        assert r.status_code == 200
        r = await api.post(f"{API}/connectors/lab/run", json={})
        assert r.status_code == 409 and r.json()["code"] == "kind_unavailable"
        r = await api.post(f"{API}/connectors/lab/test", json={})
        assert r.status_code == 409 and r.json()["code"] == "kind_unavailable"
    finally:
        runtime.modules.kinds["fake"] = ("core", FakeKind)


# -- runs ------------------------------------------------------------------------------------------


async def test_run_lifecycle_items_log_and_links(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, "lab", config={"label": "lab"})
    FEED["lab"] = [obj("a", name="A", serial="1", os="Linux"), obj("bad", "nope", name="X")]
    r = await api.post(f"{API}/connectors/lab/run", json={})
    assert r.status_code == 202, r.text
    run = r.json()
    assert run["status"] == "queued" and run["trigger"] == "manual" and run["dry_run"] is False
    r = await api.post(f"{API}/connectors/lab/run", json={"dry_run": True})
    assert r.status_code == 409 and r.json()["code"] == "run_active" and r.json()["run_id"] == run["id"]
    await drain(runtime)
    r = await api.get(f"{API}/connector-runs/{run['id']}")
    done = r.json()
    assert done["status"] == "completed_with_errors" and done["counts"]["created"] == 1
    assert done["counts"]["errors"] == 1 and done["finished_at"] is not None
    r = await api.get(f"{API}/connector-runs/{run['id']}/items", params={"action": "create"})
    (item,) = r.json()["items"]
    assert item["external_id"] == "a" and item["asset"]["id"]
    r = await api.get(f"{API}/connector-runs/{run['id']}/items", params={"action": "error"})
    assert r.json()["items"][0]["external_id"] == "bad"
    r = await api.get(f"{API}/connector-runs/{run['id']}/log", params={"level": "error"})
    assert all(line["level"] == "error" for line in r.json()["items"]) and r.json()["items"]
    r = await api.get(f"{API}/connector-runs/{run['id']}/log", params={"level": "debug"})
    assert len(r.json()["items"]) >= 1
    r = await api.get(f"{API}/connectors/lab/runs")
    assert [x["id"] for x in r.json()["items"]] == [run["id"]]
    r = await api.get(f"{API}/connectors/lab/links", params={"q": "a"})
    (link,) = r.json()["items"]
    assert link["external_id"] == "a" and link["asset"]["name"] == "A" and link["stale"] is False

    asset_id = item["asset"]["id"]
    r = await api.get(f"{API}/assets/{asset_id}/sources")
    src = r.json()
    assert src["stale"] is False and src["links"][0]["connector"]["id"] == "lab"
    assert src["links"][0]["stale_since"] is None
    assert src["fields"]["os"]["source"] == "connector:lab" and src["fields"]["os"]["locked"] is False
    r = await api.get(f"{API}/connectors/lab")
    assert r.json()["last_run"]["id"] == run["id"] and r.json()["stats"]["links"] == 1


async def test_disabled_dry_run_and_cancel(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, "lab", enabled=False)
    r = await api.post(f"{API}/connectors/lab/run", json={})
    assert r.status_code == 409 and r.json()["code"] == "connector_disabled"
    r = await api.post(f"{API}/connectors/lab/run", json={"dry_run": True})
    assert r.status_code == 202
    run_id = r.json()["id"]
    r = await api.post(f"{API}/connector-runs/{run_id}/cancel")
    assert r.status_code == 202 and r.json()["status"] == "cancelled"
    r = await api.post(f"{API}/connector-runs/{run_id}/cancel")
    assert r.status_code == 409
    await drain(runtime)  # the cancelled job is not executed
    r = await api.get(f"{API}/connector-runs/{run_id}")
    assert r.json()["status"] == "cancelled"
    r = await api.post(f"{API}/connectors/lab/run", json={"dry_run": True, "scope": {"asset_ids": ["x"]}})
    assert r.status_code == 422


async def test_locks_keep_connector_values_out(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_instance(runtime, "lab")
    FEED["lab"] = [obj("a", name="A", serial="1", os="Linux")]
    await run_connector(runtime, "lab")
    r = await api.get(f"{API}/assets", params={"q": "A"})
    asset = next(a for a in r.json()["items"] if a["name"] == "A")
    r = await api.post(f"{API}/assets/{asset['id']}/locks", json={"lock": ["os"], "reason": "manual"})
    assert r.status_code == 200, r.text
    assert r.headers["ETag"]
    r = await api.post(f"{API}/assets/{asset['id']}/locks", json={"lock": ["nope"]})
    assert r.status_code == 422
    r = await api.patch(
        f"{API}/assets/{asset['id']}",
        json={"attributes": {"os": "macOS"}},
        headers={"If-Match": f'"{(await api.get(f"{API}/assets/{asset['id']}")).json()["version"]}"'},
    )
    assert r.status_code == 200, r.text
    FEED["lab"] = [obj("a", name="A", serial="1", os="Windows")]
    run = await run_connector(runtime, "lab")
    assert run.counts["fields_locked"] == 1
    assert (await api.get(f"{API}/assets/{asset['id']}")).json()["attributes"]["os"] == "macOS"
    src = (await api.get(f"{API}/assets/{asset['id']}/sources")).json()
    assert src["fields"]["os"]["locked"] is True
    r = await api.post(f"{API}/assets/{asset['id']}/locks", json={"unlock": ["os"]})
    assert r.status_code == 200
    await run_connector(runtime, "lab")
    assert (await api.get(f"{API}/assets/{asset['id']}")).json()["attributes"]["os"] == "Windows"


# -- review queue ----------------------------------------------------------------------------------


async def test_proposals_accept_partial_overrides_reject_and_bulk(
    app: FastAPI, api: httpx.AsyncClient, runtime: Runtime
) -> None:
    known = await create(api, type_key="appliance", name="Known", attributes={"serial": "K1"})
    await make_instance(runtime, "lab", mode="propose")
    FEED["lab"] = [
        obj("n1", name="New one", serial="N1", os="Linux", ram_gb=8),
        obj("n2", name="New two", serial="N2"),
        obj("n3", name="New three", serial="N3"),
        obj("k", serial="K1", os="macOS"),
    ]
    run = await run_connector(runtime, "lab")
    assert run.counts["proposed"] == 4 and run.counts["created"] == 0
    r = await api.get(f"{API}/connector-proposals", params={"connector_id": "lab"})
    props = {p["external_id"]: p for p in r.json()["items"]}
    assert set(props) == {"n1", "n2", "n3", "k"}
    assert props["k"]["kind"] == "link" and props["k"]["target"]["id"] == known["id"]
    assert props["k"]["matched_by"] == ["serial"], props["k"]
    assert props["k"]["changes"]["attributes.os"]["new"] == "macOS", props["k"]
    assert props["n1"]["values"]["ram_gb"] == 8

    r = await api.post(
        f"{API}/connector-proposals/{props['n1']['id']}/accept",
        json={"overrides": {"name": "Renamed", "attributes": {"os": "Windows"}}, "reason": "ok"},
    )
    assert r.status_code == 200, r.text
    asset = r.json()["asset"]
    assert asset["name"] == "Renamed"
    assert asset["attributes"]["os"] == "Windows" and asset["attributes"]["ram_gb"] == 8  # partial overrides
    assert r.json()["proposal"]["status"] == "accepted"
    src = (await api.get(f"{API}/assets/{asset['id']}/sources")).json()
    assert src["fields"]["ram_gb"]["source"] == "connector:lab"
    assert src["fields"].get("os", {}).get("source") != "connector:lab"  # overridden by the reviewer
    r = await api.post(f"{API}/connector-proposals/{props['n1']['id']}/accept", json={})
    assert r.status_code == 409

    r = await api.post(f"{API}/connector-proposals/{props['n2']['id']}/reject", json={"comment": "no"})
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    r = await api.post(
        f"{API}/connector-proposals:accept", json={"ids": [props["k"]["id"], props["n2"]["id"], "missing"]}
    )
    assert r.status_code == 200
    results = {x["id"]: x for x in r.json()["results"]}
    assert results[props["k"]["id"]]["status"] == 200
    assert results[props["n2"]["id"]]["status"] == 409 and results["missing"]["status"] == 404
    assert (await api.get(f"{API}/assets/{known['id']}")).json()["attributes"]["os"] == "macOS"
    r = await api.post(f"{API}/connector-proposals:reject", json={"ids": [props["n3"]["id"]]})
    assert r.json()["results"][0]["status"] == 200

    # the rejected object with the same data is not proposed again
    run = await run_connector(runtime, "lab")
    async with runtime.db.sessionmaker() as s:
        open_ = (await s.scalars(select(ConnectorProposal).where(ConnectorProposal.status == "open"))).all()
    assert open_ == []

    # visibility: a reviewer without read access to appliances sees nothing of them
    pid = await make_principal(runtime, "Reviewer")
    use(app, user_ctx(pid, {"connectors:read", "connectors:review", "assets:read"}, {"types": ["service"]}))
    r = await api.get(f"{API}/connector-proposals", params={"status": "all"})
    assert r.status_code == 200 and r.json()["items"] == []
    r = await api.get(f"{API}/connector-proposals/{props['n2']['id']}")
    assert r.status_code == 404
    use(app, user_ctx(pid, {"connectors:read", "connectors:review"}))
    r = await api.post(f"{API}/connector-proposals/{props['n2']['id']}/accept", json={})
    assert r.status_code == 403  # accepting writes assets


async def test_proposal_for_service_with_relation(api: httpx.AsyncClient, runtime: Runtime) -> None:
    from assetra.core.connectors.sdk import ExternalRelation, ObjectRef

    await make_instance(runtime, "lab", mode="propose")
    FEED["lab"] = [
        obj("box", name="Box", serial="B1"),
        ExternalObject(
            "service",
            "web",
            {"name": "Web", "url": "https://web.example.internal"},
            relations=[ExternalRelation("hosted_on", ObjectRef("appliance", "box"))],
        ),
    ]
    await run_connector(runtime, "lab")
    r = await api.get(f"{API}/connector-proposals", params={"type": "service"})
    (web,) = r.json()["items"]
    assert web["relations"][0]["type_key"] == "hosted_on"
    r = await api.get(f"{API}/connector-proposals", params={"q": "box"})
    (box,) = r.json()["items"]
    assert (await api.post(f"{API}/connector-proposals/{box['id']}/accept", json={})).status_code == 200
    r = await api.post(f"{API}/connector-proposals/{web['id']}/accept", json={})
    assert r.status_code == 200, r.text
    web_id = r.json()["asset"]["id"]
    r = await api.get(f"{API}/assets/{web_id}/relations")
    assert r.status_code == 200
    assert any(rel["type_key"] == "hosted_on" for rel in r.json()["items"])


@pytest.mark.parametrize("perm", ["connectors:manage"])
async def test_config_status_lists_managed_connectors(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, perm: str
) -> None:
    pid = await make_principal(runtime, "Ops")
    use(app, user_ctx(pid, {perm}))
    r = await client.get(f"{API}/admin/config-status")
    assert r.status_code == 200
    assert r.json()["managed"]["connectors"] == []
