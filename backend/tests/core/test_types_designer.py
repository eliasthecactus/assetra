"""Type designer rules, relation types, tags, org units, principals and saved views."""

from __future__ import annotations

import httpx
import pytest
from assetkit import API, create, install_types, make_org_unit, make_principal, patch, use, user_ctx
from fastapi import FastAPI

from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> httpx.AsyncClient:
    use(app, admin_ctx)
    await install_types(client)
    return client


async def test_type_listing_and_inheritance(api: httpx.AsyncClient) -> None:
    items = (await api.get(f"{API}/types")).json()["items"]
    keys = [t["key"] for t in items]
    assert keys.index("machine") < keys.index("appliance") < keys.index("workstation")
    assert keys.index("organisation") < keys.index("location")
    r = await api.get(f"{API}/types/workstation")
    ws = r.json()
    assert r.headers["ETag"] == '"1"'
    assert ws["lineage"] == ["workstation", "machine"]
    assert [f["name"] for f in ws["effective_fields"]][:2] == ["serial", "os"]
    assert {f["name"]: f["inherited_from"] for f in ws["effective_fields"]}["hostname"] == "workstation"
    assert ws["editable"] is True and ws["module"] is None and ws["enabled"] is True
    assert ws["statuses"] == ["planned", "in_stock", "in_use", "in_repair", "retired", "disposed"]
    machine = (await api.get(f"{API}/types/machine")).json()
    assert machine["subtypes"] == ["appliance", "workstation"]
    loc = (await api.get(f"{API}/types/location")).json()
    assert loc["module"] == "core" and loc["editable"] is False
    assert (await api.get(f"{API}/types/nope")).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"key": "Bad-Key", "name": "x"},
        {"key": "dup_field", "name": "x", "parent_key": "machine", "fields": {"serial": {"type": "string"}}},
        {"key": "reserved", "name": "x", "fields": {"status": {"type": "string"}}},
        {"key": "badenum", "name": "x", "fields": {"e": {"type": "enum"}}},
        {"key": "badregex", "name": "x", "fields": {"e": {"type": "string", "regex": "("}}},
        {"key": "badref", "name": "x", "fields": {"r": {"type": "asset_ref", "ref_type": "nope"}}},
        {"key": "baddefault", "name": "x", "fields": {"n": {"type": "int", "default": "x"}}},
        {"key": "badparent", "name": "x", "parent_key": "nope"},
        {"key": "badstatus", "name": "x", "statuses": ["Active"]},
        {"key": "uniquemany", "name": "x", "fields": {"n": {"type": "string", "unique": True, "many": True}}},
    ],
)
async def test_type_definition_rules(api: httpx.AsyncClient, body: dict[str, object]) -> None:
    r = await api.post(f"{API}/types", json=body)
    assert r.status_code == 422, r.text


async def test_status_keys_are_limited_to_40_characters(
    api: httpx.AsyncClient, runtime: Runtime, admin_ctx: AuthContext
) -> None:
    longest = "s" + "x" * 39
    too_long = longest + "x"
    r = await api.post(f"{API}/types", json={"key": "s41", "name": "x", "statuses": ["planned", too_long]})
    assert r.status_code == 422, r.text
    assert any(e["field"] == "statuses" and "40 characters" in e["message"] for e in r.json()["errors"])
    for bad in (longest + "\n", "a" * 63):
        r = await api.post(f"{API}/types", json={"key": "sbad", "name": "x", "statuses": [bad]})
        assert r.status_code == 422, bad
    r = await api.post(f"{API}/types", json={"key": "s40", "name": "x", "statuses": [longest, "retired"]})
    assert r.status_code == 201, r.text
    asset = await create(api, type_key="s40", name="long status", status=longest)
    assert asset["status"] == longest
    r = await api.patch(f"{API}/types/s40", json={"statuses": [too_long]}, headers={"If-Match": "1"})
    assert r.status_code == 422
    # the service layer enforces the limit too (CLI, modules)
    from assetra.core.errors import ValidationFailed
    from assetra.core.types import service as type_service

    async with runtime.db.sessionmaker() as s:
        with pytest.raises(ValidationFailed) as exc:
            await type_service.create_type(s, admin_ctx, key="s41b", name="x", fields={}, statuses=[too_long])
        assert exc.value.errors and exc.value.errors[0]["field"] == "statuses"
        with pytest.raises(ValidationFailed):
            await type_service.patch_type(
                s, admin_ctx, "s40", expected_version=1, changes={"statuses": [too_long]}
            )


async def test_patch_and_delete_custom_type(api: httpx.AsyncClient) -> None:
    r = await api.post(
        f"{API}/types", json={"key": "gizmo", "name": "Gizmo", "fields": {"size": {"type": "int"}}}
    )
    assert r.status_code == 201 and r.headers["Location"] == "/api/v1/types/gizmo"
    assert (await api.post(f"{API}/types", json={"key": "gizmo", "name": "Again"})).status_code == 409
    assert (await api.patch(f"{API}/types/gizmo", json={"name": "G"})).status_code == 428
    r = await api.patch(
        f"{API}/types/gizmo",
        json={
            "name": "Gizmo 2",
            "fields": {"colour": {"type": "enum", "values": ["red", "blue"]}},
            "statuses": ["new", "old"],
        },
        headers={"If-Match": '"1"'},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and r.headers["ETag"] == '"2"'
    assert (
        await api.patch(f"{API}/types/gizmo", json={"name": "x"}, headers={"If-Match": "1"})
    ).status_code == 409
    a = await create(api, type_key="gizmo", name="g1", status="new", attributes={"colour": "red"})
    # removing a field keeps stored values; they surface as validation errors on the next save
    r = await api.patch(f"{API}/types/gizmo", json={"fields": {}}, headers={"If-Match": "2"})
    assert r.status_code == 200
    assert (await api.get(f"{API}/assets/{a['id']}")).json()["attributes"] == {"colour": "red"}
    r = await patch(api, a, name="g2")
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "attributes.colour"
    assert (await patch(api, a, name="g2", attributes={"colour": None})).status_code == 200
    assert (
        await api.patch(f"{API}/types/gizmo", json={"is_abstract": True}, headers={"If-Match": "3"})
    ).status_code == 422
    assert (await api.delete(f"{API}/types/gizmo")).status_code == 409  # has assets
    assert (await api.delete(f"{API}/types/machine")).status_code == 409  # has subtypes
    r = await api.post(f"{API}/types", json={"key": "temp", "name": "Temp"})
    assert (await api.delete(f"{API}/types/temp")).status_code == 204
    assert (await api.get(f"{API}/types/temp")).status_code == 404


async def test_module_type_accepts_only_custom_fields(api: httpx.AsyncClient) -> None:
    r = await api.patch(f"{API}/types/location", json={"name": "Place"}, headers={"If-Match": "1"})
    assert r.status_code == 422
    r = await api.patch(
        f"{API}/types/location",
        json={"custom_fields": {"site": {"type": "string"}}},
        headers={"If-Match": "1"},
    )
    assert r.status_code == 422  # clashes with the module field
    r = await api.patch(
        f"{API}/types/location",
        json={"custom_fields": {"rack_count": {"type": "int"}}},
        headers={"If-Match": "1"},
    )
    assert r.status_code == 200, r.text
    loc = r.json()
    assert loc["custom_fields"]["rack_count"]["type"] == "int"
    assert {f["name"]: f["custom"] for f in loc["effective_fields"]}["rack_count"] is True
    assert (await api.delete(f"{API}/types/location")).status_code == 409


async def test_relation_type_designer(api: httpx.AsyncClient) -> None:
    rts = {r["key"]: r for r in (await api.get(f"{API}/relation-types")).json()["items"]}
    assert rts["runs_on"]["module"] == "core" and rts["runs_on"]["propagates_protection"] is True
    assert rts["hosted_on"]["editable"] is True
    assert (
        await api.post(
            f"{API}/relation-types", json={"key": "x", "name": "x", "inverse_name": "y", "to_types": ["nope"]}
        )
    ).status_code == 422
    assert (await api.patch(f"{API}/relation-types/runs_on", json={"name": "x"})).status_code == 409
    r = await api.patch(f"{API}/relation-types/paired_with", json={"cardinality": "many_to_many"})
    assert r.status_code == 200 and r.json()["cardinality"] == "many_to_many"
    a = await create(api, type_key="appliance", name="a")
    b = await create(api, type_key="appliance", name="b")
    await api.post(
        f"{API}/assets/{a['id']}/relations", json={"type_key": "paired_with", "target_id": b["id"]}
    )
    assert (await api.delete(f"{API}/relation-types/paired_with")).status_code == 409
    assert (await api.delete(f"{API}/relation-types/hosted_on")).status_code == 204


async def test_types_need_permissions(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    uid = await make_principal(runtime, "Viewer")
    use(app, user_ctx(uid, {"types:read"}))
    assert (await api.get(f"{API}/types")).status_code == 200
    r = await api.post(f"{API}/types", json={"key": "nope", "name": "x"})
    assert r.status_code == 403 and r.json()["missing"] == ["types:write"]


async def test_tags_and_org_units(api: httpx.AsyncClient) -> None:
    r = await api.post(f"{API}/tags", json={"name": "Critical", "colour": "#ff0000", "scope": "workstation"})
    assert r.status_code == 201
    tag = r.json()
    assert (await api.post(f"{API}/tags", json={"name": "critical"})).status_code == 409
    a = await create(api, type_key="appliance", name="a")
    assert (await patch(api, a, tags=["critical"])).status_code == 422  # tag limited to workstations
    ws = await create(api, name="ws", tags=["critical"])
    assert [t["name"] for t in ws["tags"]] == ["Critical"]  # existing spelling reused
    r = await api.patch(f"{API}/tags/{tag['id']}", json={"name": "Crit"})
    assert r.status_code == 200 and r.json()["usage"] == 1
    assert (await api.get(f"{API}/assets", params={"q": "crit"})).json()["total"] == 1
    assert (await api.delete(f"{API}/tags/{tag['id']}")).status_code == 204
    assert (await api.get(f"{API}/assets/{ws['id']}")).json()["tags"] == []

    parent = (await api.post(f"{API}/org-units", json={"name": "IT", "kind": "department"})).json()
    child = (await api.post(f"{API}/org-units", json={"name": "Ops", "parent_id": parent["id"]})).json()
    assert (
        await api.post(f"{API}/org-units", json={"name": "ops", "parent_id": parent["id"]})
    ).status_code == 409
    assert (
        await api.patch(f"{API}/org-units/{parent['id']}", json={"parent_id": child["id"]})
    ).status_code == 422
    assert (await api.delete(f"{API}/org-units/{parent['id']}")).status_code == 409  # has a child
    await create(api, type_key="appliance", name="ops box", org_unit_id=child["id"])
    assert (await api.delete(f"{API}/org-units/{child['id']}")).status_code == 409  # used by an asset
    units = (await api.get(f"{API}/org-units")).json()["items"]
    assert {u["name"] for u in units} == {"IT", "Ops"}


async def test_principals_and_views(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    alice = await make_principal(runtime, "Alice Example", "alice@example.org")
    bob = await make_principal(runtime, "Bob", "bob@example.org")
    await make_principal(runtime, "Ops Team", None, kind="group")
    r = await api.get(f"{API}/principals", params={"q": "ali"})
    assert [p["display_name"] for p in r.json()["items"]] == ["Alice Example"]
    r = await api.get(f"{API}/principals", params={"kind": "group"})
    assert [p["kind"] for p in r.json()["items"]] == ["group"]
    r = await api.get(f"{API}/principals", params={"ids": f"{bob},{alice}"})
    assert [p["id"] for p in r.json()["items"]] == [bob, alice]

    use(app, user_ctx(alice, {"assets:read"}))
    assert (
        await api.post(f"{API}/views", json={"name": "v", "query": {}, "shared": True})
    ).status_code == 403
    r = await api.post(
        f"{API}/views", json={"name": "Mine", "query": {"type": "workstation", "columns": ["name"], "x": 1}}
    )
    assert r.status_code == 201
    view = r.json()
    assert view["query"] == {"type": "workstation", "columns": ["name"], "x": 1}
    assert (
        await api.post(f"{API}/views", json={"name": "bad", "query": {"filter": "type:("}})
    ).status_code == 422
    use(app, user_ctx(bob, {"assets:read", "assets:bulk"}))
    shared = (await api.post(f"{API}/views", json={"name": "Team", "query": {}, "shared": True})).json()
    assert [v["name"] for v in (await api.get(f"{API}/views")).json()["items"]] == ["Team"]
    assert (await api.patch(f"{API}/views/{view['id']}", json={"name": "x"})).status_code == 404
    use(app, user_ctx(alice, {"assets:read"}))
    assert {v["name"] for v in (await api.get(f"{API}/views")).json()["items"]} == {"Mine", "Team"}
    assert (await api.delete(f"{API}/views/{shared['id']}")).status_code == 403
    r = await api.patch(f"{API}/views/{view['id']}", json={"name": "Renamed"})
    assert r.status_code == 200 and r.json()["name"] == "Renamed"
    assert (await api.delete(f"{API}/views/{view['id']}")).status_code == 204


async def test_org_unit_admin_requires_org_write(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime
) -> None:
    await make_org_unit(runtime, "Finance")
    uid = await make_principal(runtime, "Viewer")
    use(app, user_ctx(uid, {"assets:read"}))
    assert len((await api.get(f"{API}/org-units")).json()["items"]) == 1
    assert (await api.post(f"{API}/org-units", json={"name": "x"})).status_code == 403
    assert (await api.post(f"{API}/tags", json={"name": "x"})).status_code == 403


async def test_exposing_confidential_fields_needs_confidential_read(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime
) -> None:
    machine = (await api.get(f"{API}/types/machine")).json()
    fields = machine["fields"]
    assert fields["admin_note"]["sensitivity"] == "confidential"
    designer = await make_principal(runtime, "Designer")
    use(app, user_ctx(designer, {"types:read", "types:write"}))
    downgraded = {**fields, "admin_note": {**fields["admin_note"], "sensitivity": "internal"}}
    removed = {k: v for k, v in fields.items() if k != "admin_note"}
    for body in (downgraded, removed):
        r = await api.patch(
            f"{API}/types/machine", json={"fields": body}, headers={"If-Match": f'"{machine["version"]}"'}
        )
        assert r.status_code == 403, r.text
        assert r.json()["missing"] == ["assets.confidential:read"]
        assert r.json()["errors"] == [{"field": "fields.admin_note", "message": "confidential field"}]
    # other changes that keep confidential fields confidential stay possible
    added = {**fields, "rack": {"type": "string"}}
    r = await api.patch(
        f"{API}/types/machine", json={"fields": added}, headers={"If-Match": f'"{machine["version"]}"'}
    )
    assert r.status_code == 200, r.text
    use(app, user_ctx(designer, {"types:read", "types:write", "assets.confidential:read"}))
    r = await api.patch(
        f"{API}/types/machine", json={"fields": removed}, headers={"If-Match": f'"{r.json()["version"]}"'}
    )
    assert r.status_code == 200, r.text
    assert "admin_note" not in r.json()["fields"]
