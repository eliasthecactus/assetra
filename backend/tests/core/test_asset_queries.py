"""List filters, filter expressions, free-text search, sorting, cursors and sparse fields (both databases)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from assetkit import API, create, install_types, make_org_unit, make_principal, use, user_ctx
from fastapi import FastAPI

from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


@pytest.fixture
async def inventory(
    app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext, runtime: Runtime
) -> dict[str, Any]:
    use(app, admin_ctx)
    await install_types(client)
    finance = await make_org_unit(runtime, "Finance")
    me = await make_principal(runtime, "Me Myself", "me@example.org")
    a = await create(
        client,
        name="Alpha Laptop",
        org_unit_id=finance,
        owner_id=me,
        criticality="high",
        tags=["Lab"],
        attributes={
            "hostname": "alpha-01",
            "os": "Windows",
            "ram_gb": 16,
            "allowed_sources": ["10.20.0.0/16"],
        },
    )
    b = await create(
        client,
        name="beta box",
        criticality="low",
        attributes={"hostname": "beta", "os": "Linux", "ram_gb": 64, "encrypted": True},
    )
    c = await create(client, type_key="appliance", name="Gamma Firewall", attributes={"serial": "FW-77"})
    d = await create(
        client, type_key="service", name="Delta Portal", attributes={"url": "https://portal.example.ch"}
    )
    return {"a": a, "b": b, "c": c, "d": d, "finance": finance, "me": me, "client": client, "app": app}


async def names(client: httpx.AsyncClient, **params: Any) -> list[str]:
    r = await client.get(f"{API}/assets", params=params)
    assert r.status_code == 200, r.text
    return [i["name"] for i in r.json()["items"]]


async def test_simple_filters(inventory: dict[str, Any]) -> None:
    c = inventory["client"]
    assert await names(c, type="machine") == ["Alpha Laptop", "beta box", "Gamma Firewall"]  # subtypes
    assert await names(c, type="appliance,service") == ["Delta Portal", "Gamma Firewall"]
    assert await names(c, org_unit=inventory["finance"]) == ["Alpha Laptop"]
    assert await names(c, org_unit="finance") == ["Alpha Laptop"]
    assert await names(c, owner="me@example.org") == ["Alpha Laptop"]
    assert await names(c, tag="lab") == ["Alpha Laptop"]
    assert await names(c, criticality="low") == ["beta box"]
    assert await names(c, **{"attr.os": "linux"}) == ["beta box"]
    assert await names(c, **{"attr.ram_gb": "64"}) == ["beta box"]
    assert await names(c, **{"attr.encrypted": "true"}) == ["beta box"]
    assert await names(c, status="in_use", type="workstation") == ["Alpha Laptop", "beta box"]
    r = await c.get(f"{API}/assets", params={"attr.nope": "x"})
    assert r.status_code == 422


async def test_owner_me(inventory: dict[str, Any]) -> None:
    c, app = inventory["client"], inventory["app"]
    use(app, user_ctx(inventory["me"], {"assets:read", "assets.confidential:read"}))
    assert await names(c, owner="me") == ["Alpha Laptop"]
    assert await names(c, filter="owner:me") == ["Alpha Laptop"]


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ('type:workstation AND attr.os != "Windows"', ["beta box"]),
        ("type:machine NOT tag:Lab", ["beta box", "Gamma Firewall"]),
        ("criticality>=high", ["Alpha Laptop"]),
        ("attr.ram_gb > 20 OR name~portal", ["beta box", "Delta Portal"]),
        ("has:attr.serial", ["Gamma Firewall"]),
        ("missing:owner type:workstation", ["beta box"]),
        ("attr.allowed_sources:10.20.0.0/16", ["Alpha Laptop"]),
        ('(name:"beta box" OR name:"gamma firewall") AND type:appliance', ["Gamma Firewall"]),
        ("firewall", ["Gamma Firewall"]),
        ("fw-7", ["Gamma Firewall"]),
        ("created_at>=2000-01-01 type:service", ["Delta Portal"]),
    ],
)
async def test_filter_expressions(inventory: dict[str, Any], expr: str, expected: list[str]) -> None:
    assert await names(inventory["client"], filter=expr) == expected


ALL = ["Alpha Laptop", "beta box", "Delta Portal", "Gamma Firewall"]


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        # != and NOT include assets whose field is empty (spec example: laptops without encryption value)
        ('type:machine AND attr.os != "Windows"', ["beta box", "Gamma Firewall"]),
        ("type:machine NOT attr.os:Windows", ["beta box", "Gamma Firewall"]),
        ("NOT (attr.os:Windows OR attr.os:Linux)", ["Delta Portal", "Gamma Firewall"]),
        ("NOT NOT attr.os:Linux", ["beta box"]),
        ("NOT attr.hostname:beta", ["Alpha Laptop", "Delta Portal", "Gamma Firewall"]),
        ("criticality!=high", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT criticality:high", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("owner!=me@example.org", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT owner:me@example.org", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT org_unit:Finance", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("org_unit!=Finance", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ('location!="Head office"', ALL),
        ('NOT location:"Head office"', ALL),
        ("attr.encrypted!=true", ["Alpha Laptop", "Delta Portal", "Gamma Firewall"]),
        ("NOT attr.encrypted:true", ["Alpha Laptop", "Delta Portal", "Gamma Firewall"]),
        ("attr.allowed_sources!=10.20.0.0/16", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT attr.allowed_sources:10.20.0.0/16", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("attr.ram_gb!=16", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT attr.ram_gb>20", ["Alpha Laptop", "Delta Portal", "Gamma Firewall"]),
        ("NOT tag:Lab", ["beta box", "Delta Portal", "Gamma Firewall"]),
        ("NOT has:attr.os", ["Delta Portal", "Gamma Firewall"]),
        # ordering comparisons and ~ never match an empty field
        ("criticality<medium", ["beta box"]),
        ("criticality<=very_high", ["Alpha Laptop", "beta box"]),
        ("criticality>low", ["Alpha Laptop"]),
        ("attr.ram_gb<100", ["Alpha Laptop", "beta box"]),
        ("attr.hostname<zzz", ["Alpha Laptop", "beta box"]),
        ("attr.os~n", ["Alpha Laptop", "beta box"]),
        ("NOT attr.os~n", ["Delta Portal", "Gamma Firewall"]),
    ],
)
async def test_negation_includes_empty_values(
    inventory: dict[str, Any], expr: str, expected: list[str]
) -> None:
    assert await names(inventory["client"], filter=expr) == expected


async def test_unknown_type_is_rejected(inventory: dict[str, Any]) -> None:
    c = inventory["client"]
    for params in ({"filter": "type:nope"}, {"filter": "type!=nope"}, {"filter": "type=nope OR name:x"}):
        r = await c.get(f"{API}/assets", params=params)
        assert r.status_code == 422, params
        assert "unknown type 'nope'" in r.json()["detail"]
    r = await c.get(f"{API}/assets", params={"type": "nope"})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "type"
    r = await c.get(f"{API}/export", params={"filter": "type:nope"})
    assert r.status_code == 422


async def test_filter_errors_name_position(inventory: dict[str, Any]) -> None:
    r = await inventory["client"].get(f"{API}/assets", params={"filter": "type:laptop AND (status:x"})
    assert r.status_code == 422
    assert "position" in r.json()["detail"]
    r = await inventory["client"].get(f"{API}/assets", params={"filter": "colour:red"})
    assert r.status_code == 422 and "unknown field" in r.json()["detail"]


async def test_free_text_prefix_search(inventory: dict[str, Any]) -> None:
    c = inventory["client"]
    assert await names(c, q="alp") == ["Alpha Laptop"]
    assert await names(c, q="portal.exa") == ["Delta Portal"]  # attribute text, tokenised
    assert await names(c, q="lab") == ["Alpha Laptop"]  # tags are searchable
    hits = (await c.get(f"{API}/search", params={"q": "gam fire"})).json()["items"]
    assert [h["name"] for h in hits] == ["Gamma Firewall"]
    assert hits[0]["type_name"] == "Appliance"
    hits = (await c.get(f"{API}/search", params={"q": "a", "types": "machine", "limit": 10})).json()["items"]
    assert {h["name"] for h in hits} <= {"Alpha Laptop", "Gamma Firewall", "beta box"}
    assert (await c.get(f"{API}/search", params={"q": "!!"})).json()["items"] == []
    # renamed and deleted assets follow the index
    a = inventory["a"]
    r = await c.patch(f"{API}/assets/{a['id']}", json={"name": "Omega"}, headers={"If-Match": "1"})
    assert r.status_code == 200
    assert await names(c, q="alpha") == ["Omega"]  # still found through the hostname attribute
    assert await names(c, q="omeg") == ["Omega"]
    await c.delete(f"{API}/assets/{a['id']}")
    assert (await c.get(f"{API}/search", params={"q": "omega"})).json()["items"] == []


async def test_sort_and_cursor_pagination(inventory: dict[str, Any]) -> None:
    c = inventory["client"]
    for i in range(5):
        await create(c, type_key="appliance", name=f"zz-{i}")
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, Any] = {"limit": 3, "sort": "-name"}
        if cursor:
            params["cursor"] = cursor
        page = (await c.get(f"{API}/assets", params=params)).json()
        assert page["total"] == 9
        seen += [i["name"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == sorted(seen, key=str.lower, reverse=True) and len(seen) == 9
    crit = await names(c, sort="criticality", type="workstation")
    assert crit == ["beta box", "Alpha Laptop"]
    for sort in ("created_at", "-updated_at", "type_key", "status"):
        page1 = (await c.get(f"{API}/assets", params={"sort": sort, "limit": 4})).json()
        page2 = (
            await c.get(f"{API}/assets", params={"sort": sort, "limit": 10, "cursor": page1["next_cursor"]})
        ).json()
        ids = [i["id"] for i in page1["items"] + page2["items"]]
        assert len(ids) == len(set(ids)) == 9
    assert (await c.get(f"{API}/assets", params={"cursor": "garbage!"})).status_code == 422
    assert (await c.get(f"{API}/assets", params={"sort": "colour"})).status_code == 422


async def test_sparse_fields(inventory: dict[str, Any]) -> None:
    c = inventory["client"]
    page = (await c.get(f"{API}/assets", params={"fields": "name,attr.os", "type": "workstation"})).json()
    first = page["items"][0]
    assert set(first) == {"id", "type_key", "version", "name", "attributes", "redacted_fields", "stale"}
    assert first["attributes"] == {"os": "Windows"}
    one = (await c.get(f"{API}/assets/{inventory['b']['id']}", params={"fields": "status"})).json()
    assert set(one) == {"id", "type_key", "version", "status", "stale"}
