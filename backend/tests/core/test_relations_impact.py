"""Relations (type rules incl. subtypes, cardinality), impact graph and relation history."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from assetkit import API, create, install_types, make_principal, use, user_ctx
from fastapi import FastAPI

from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> httpx.AsyncClient:
    use(app, admin_ctx)
    await install_types(client)
    return client


async def relate(
    client: httpx.AsyncClient, src: dict[str, Any], type_key: str, dst: dict[str, Any], **kw: Any
) -> httpx.Response:
    return await client.post(
        f"{API}/assets/{src['id']}/relations", json={"type_key": type_key, "target_id": dst["id"], **kw}
    )


async def test_relation_rules(api: httpx.AsyncClient) -> None:
    ws = await create(api, name="ws")
    svc = await create(api, type_key="service", name="svc", attributes={"url": "https://svc.example"})
    svc2 = await create(api, type_key="service", name="svc2", attributes={"url": "https://svc2.example"})
    r = await relate(api, svc, "hosted_on", ws)  # to_types [machine] accepts the workstation subtype
    assert r.status_code == 201, r.text
    view = r.json()
    assert view["direction"] == "out" and view["label"] == "is hosted on" and view["other"]["id"] == ws["id"]

    assert (await relate(api, ws, "hosted_on", svc)).status_code == 422  # wrong direction for the types
    r = await api.post(
        f"{API}/assets/{ws['id']}/relations",
        json={"type_key": "hosted_on", "target_id": svc2["id"], "direction": "in"},
    )
    assert r.status_code == 201 and r.json()["label"] == "hosts" and r.json()["direction"] == "in"
    assert (await relate(api, svc, "hosted_on", ws)).status_code == 409  # duplicate
    other = await create(api, type_key="appliance", name="other")
    assert (
        await relate(api, svc, "hosted_on", other)
    ).status_code == 409  # many_to_one: one host per service
    assert (await relate(api, svc, "unknown", ws)).status_code == 422
    assert (await relate(api, svc, "depends_on", svc)).status_code == 422  # self relation
    r = await relate(
        api, svc, "depends_on", other, valid_from="2026-02-01T00:00:00Z", valid_to="2026-01-01T00:00:00Z"
    )
    assert r.status_code == 422

    # one_to_one in both directions
    assert (await relate(api, ws, "paired_with", other)).status_code == 201
    third = await create(api, type_key="appliance", name="third")
    assert (await relate(api, ws, "paired_with", third)).status_code == 409
    assert (await relate(api, third, "paired_with", other)).status_code == 409

    rels = (await api.get(f"{API}/assets/{ws['id']}/relations")).json()["items"]
    assert sorted((r["type_key"], r["direction"], r["other"]["name"]) for r in rels) == [
        ("hosted_on", "in", "svc"),
        ("hosted_on", "in", "svc2"),
        ("paired_with", "out", "other"),
    ]
    # a deleted counterpart disappears from the list
    await api.delete(f"{API}/assets/{svc2['id']}")
    rels = (await api.get(f"{API}/assets/{ws['id']}/relations")).json()["items"]
    assert len(rels) == 2


async def test_relation_delete_and_history(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    a = await create(api, type_key="appliance", name="a")
    b = await create(api, type_key="appliance", name="b")
    rel = (await relate(api, a, "depends_on", b, reason="needs it")).json()
    hist_b = (await api.get(f"{API}/assets/{b['id']}/history")).json()["items"]
    assert hist_b[0]["entity_type"] == "relation" and hist_b[0]["action"] == "created"
    assert hist_b[0]["reason"] == "needs it"
    uid = await make_principal(runtime, "Reader")
    use(app, user_ctx(uid, {"assets:read"}))
    assert (await api.delete(f"{API}/relations/{rel['id']}")).status_code == 403
    use(app, user_ctx(uid, {"assets:read", "assets:write"}))
    assert (await api.delete(f"{API}/relations/{rel['id']}", params={"reason": "gone"})).status_code == 204
    assert (await api.delete(f"{API}/relations/{rel['id']}")).status_code == 404
    use(app, user_ctx(uid, {"assets:read", "history:read"}))
    hist_a = (await api.get(f"{API}/assets/{a['id']}/history")).json()["items"]
    assert [(e["entity_type"], e["action"]) for e in hist_a[:2]] == [
        ("relation", "deleted"),
        ("relation", "created"),
    ]


async def test_impact_graph(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    # process-like chain: portal → app server → vm host → storage; monitoring depends on portal
    nodes = {
        n: await create(api, type_key="appliance", name=n)
        for n in ("portal", "app", "host", "storage", "monitor")
    }
    for src, dst in (("portal", "app"), ("app", "host"), ("host", "storage"), ("monitor", "portal")):
        assert (await relate(api, nodes[src], "depends_on", nodes[dst])).status_code == 201
    graph = (await api.get(f"{API}/assets/{nodes['portal']['id']}/impact", params={"depth": 2})).json()
    by_name = {n["name"]: (n["side"], n["depth"]) for n in graph["nodes"]}
    assert by_name == {
        "portal": ("root", 0),
        "app": ("dependency", 1),
        "host": ("dependency", 2),
        "monitor": ("dependent", 1),
    }
    assert len(graph["edges"]) == 3 and {e["label"] for e in graph["edges"]} == {"depends on"}
    deep = (await api.get(f"{API}/assets/{nodes['portal']['id']}/impact", params={"depth": 6})).json()
    assert {n["name"] for n in deep["nodes"]} == set(nodes)
    assert (
        await api.get(f"{API}/assets/{nodes['portal']['id']}/impact", params={"depth": 7})
    ).status_code == 422
    # deleted assets cut the graph
    await api.delete(f"{API}/assets/{nodes['host']['id']}")
    graph = (await api.get(f"{API}/assets/{nodes['portal']['id']}/impact", params={"depth": 6})).json()
    assert {n["name"] for n in graph["nodes"]} == {"portal", "app", "monitor"}
    # scoped users only see their part
    uid = await make_principal(runtime, "Scoped")
    use(app, user_ctx(uid, {"assets:read"}, {"types": ["appliance", "workstation"]}))
    graph = (await api.get(f"{API}/assets/{nodes['portal']['id']}/impact")).json()
    assert {n["name"] for n in graph["nodes"]} == {"portal", "app", "monitor"}


async def test_purge_removes_relations(api: httpx.AsyncClient) -> None:
    a = await create(api, type_key="appliance", name="a")
    b = await create(api, type_key="appliance", name="b")
    assert (await relate(api, a, "depends_on", b)).status_code == 201
    await api.delete(f"{API}/assets/{b['id']}")
    assert (await api.delete(f"{API}/assets/{b['id']}", params={"purge": "true"})).status_code == 204
    assert (await api.get(f"{API}/assets/{a['id']}/relations")).json()["items"] == []
    hist = (await api.get(f"{API}/assets/{a['id']}/history")).json()["items"]
    assert hist[0]["entity_type"] == "relation" and hist[0]["action"] == "deleted"
