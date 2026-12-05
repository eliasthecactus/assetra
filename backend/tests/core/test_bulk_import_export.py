"""Bulk operations (all or nothing), CSV/JSON import (dry run, apply, rollback, upsert) and export."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

import httpx
import pytest
from assetkit import API, create, install_types, make_org_unit, make_principal, use, user_ctx
from fastapi import FastAPI

from assetra.core.assets.importexport import export_assets
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> httpx.AsyncClient:
    use(app, admin_ctx)
    await install_types(client)
    return client


async def count(client: httpx.AsyncClient, **params: Any) -> int:
    return int((await client.get(f"{API}/assets", params=params)).json()["total"])


# -- bulk ---------------------------------------------------------------------------------------


async def test_bulk_applies_all_operations(api: httpx.AsyncClient) -> None:
    existing = await create(api, type_key="appliance", name="old")
    doomed = await create(api, type_key="appliance", name="doomed")
    r = await api.post(
        f"{API}/assets:bulk",
        json={
            "operations": [
                {"op": "create", "data": {"type_key": "appliance", "name": "new-1"}},
                {"op": "update", "id": existing["id"], "version": 1, "data": {"criticality": "high"}},
                {"op": "delete", "id": doomed["id"]},
            ],
            "reason": "cleanup",
        },
    )
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert [(x["index"], x["op"], x["version"]) for x in results] == [
        (0, "create", 1),
        (1, "update", 2),
        (2, "delete", 2),
    ]
    assert await count(api) == 2
    hist = (await api.get(f"{API}/assets/{existing['id']}/history")).json()["items"]
    assert hist[0]["reason"] == "cleanup"


async def test_bulk_rolls_back_on_any_error(api: httpx.AsyncClient) -> None:
    a = await create(api, type_key="appliance", name="a")
    r = await api.post(
        f"{API}/assets:bulk",
        json={
            "operations": [
                {"op": "create", "data": {"type_key": "appliance", "name": "ok"}},
                {"op": "update", "id": a["id"], "version": 7, "data": {"name": "stale"}},
                {
                    "op": "create",
                    "data": {"type_key": "appliance", "name": "bad", "attributes": {"ram_gb": -1}},
                },
                {"op": "delete", "id": "0190f0b4-0000-7000-8000-000000000000"},
            ]
        },
    )
    assert r.status_code == 422
    errors = r.json()["errors"]
    assert sorted({e["index"] for e in errors}) == [1, 2, 3]
    assert any(e["field"] == "attributes.ram_gb" and e["index"] == 2 for e in errors)
    assert await count(api) == 1  # "ok" was not created
    assert (await api.get(f"{API}/assets/{a['id']}")).json()["version"] == 1


async def test_bulk_limits_and_permission(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    ops = [{"op": "create", "data": {"type_key": "appliance", "name": f"n{i}"}} for i in range(1001)]
    assert (await api.post(f"{API}/assets:bulk", json={"operations": ops})).status_code == 422
    uid = await make_principal(runtime, "Writer")
    use(app, user_ctx(uid, {"assets:read", "assets:write"}))
    r = await api.post(f"{API}/assets:bulk", json={"operations": ops[:1]})
    assert r.status_code == 403 and r.json()["missing"] == ["assets:bulk"]


# -- import -------------------------------------------------------------------------------------


def csv_file(rows: list[list[str]], delimiter: str = ",") -> bytes:
    buf = io.StringIO()
    csv.writer(buf, delimiter=delimiter).writerows(rows)
    return buf.getvalue().encode()


async def do_import(
    client: httpx.AsyncClient, content: bytes, filename: str = "a.csv", **form: Any
) -> httpx.Response:
    data = {
        k: (json.dumps(v) if isinstance(v, dict) else str(v).lower() if isinstance(v, bool) else v)
        for k, v in form.items()
    }
    data.setdefault("type_key", "workstation")
    return await client.post(f"{API}/import", files={"file": (filename, content)}, data=data)


async def test_import_dry_run_then_apply(api: httpx.AsyncClient, runtime: Runtime) -> None:
    await make_org_unit(runtime, "Finance")
    await make_principal(runtime, "Owner", "owner@example.org")
    content = csv_file(
        [
            ["Name", "Host", "OS", "RAM", "Owner", "Department", "tags", "ignored"],
            ["ws-a", "ws-a", "Linux", "8", "owner@example.org", "finance", "Lab, Blue", "x"],
            ["ws-b", "ws-b", "Windows", "16.0", "", "", "", "y"],
        ],
        delimiter=";",
    )
    mapping = {
        "Name": "name",
        "Host": "attr.hostname",
        "OS": "attr.os",
        "RAM": "attr.ram_gb",
        "Owner": "owner",
        "Department": "org_unit",
        "tags": "tags",
        "ignored": "",
    }
    r = await do_import(api, content, mapping=mapping)
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["dry_run"] is True and result["created"] == 2 and result["failed"] == 0
    assert result["preview"][0]["action"] == "create"
    assert result["preview"][0]["changes"]["attributes.ram_gb"] == {"old": None, "new": 8}
    assert await count(api) == 0  # dry run wrote nothing

    r = await do_import(api, content, mapping=mapping, dry_run=False)
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 2
    items = (await api.get(f"{API}/assets", params={"sort": "name"})).json()["items"]
    assert [i["name"] for i in items] == ["ws-a", "ws-b"]
    assert items[0]["owner"]["email"] == "owner@example.org"
    assert items[0]["org_unit"]["name"] == "Finance"
    assert [t["name"] for t in items[0]["tags"]] == ["Blue", "Lab"]
    assert items[1]["attributes"]["ram_gb"] == 16
    assert items[0]["sources"]["hostname"]["source"] == "import"
    hist = (await api.get(f"{API}/assets/{items[0]['id']}/history")).json()["items"]
    assert hist[0]["source"] == "import"


async def test_import_apply_is_all_or_nothing(api: httpx.AsyncClient) -> None:
    content = csv_file(
        [["name", "hostname", "os"], ["good", "good", "Linux"], ["bad", "BAD HOST", "Plan9"], ["", "x", ""]]
    )
    r = await do_import(api, content, dry_run=False)
    assert r.status_code == 422
    errors = r.json()["errors"]
    assert {e["row"] for e in errors} == {2, 3}
    assert {"attributes.hostname", "attributes.os", "name"} <= {e["field"] for e in errors}
    assert await count(api) == 0
    dry = (await do_import(api, content)).json()
    assert (dry["created"], dry["failed"]) == (1, 2)
    assert [p["action"] for p in dry["preview"]] == ["create", "error", "error"]


async def test_import_upsert_json_with_match_on(api: httpx.AsyncClient) -> None:
    a = await create(api, type_key="appliance", name="fw-1", attributes={"serial": "S1", "os": "Linux"})
    records = [
        {"name": "fw-1 renamed", "serial": "S1", "os": "Linux"},
        {"name": "fw-2", "serial": "S2"},
        {"name": "fw-1 renamed", "serial": "S1", "os": "Linux"},
    ]
    r = await do_import(
        api,
        json.dumps(records).encode(),
        "x.json",
        type_key="appliance",
        mode="upsert",
        match_on="attr.serial",
    )
    result = r.json()
    assert (result["created"], result["updated"], result["unchanged"]) == (1, 1, 1), result
    assert result["preview"][0]["id"] == a["id"]
    assert result["preview"][0]["changes"] == {"name": {"old": "fw-1", "new": "fw-1 renamed"}}
    r = await do_import(
        api, json.dumps(records).encode(), "x.json", type_key="appliance", mode="upsert", match_on="attr.os"
    )
    assert r.status_code == 422  # match_on must be unique
    r = await do_import(api, b"{", "x.json", type_key="appliance")
    assert r.status_code == 422


async def test_import_id_mapping_matches_only(api: httpx.AsyncClient) -> None:
    a = await create(api, type_key="appliance", name="fw-1", attributes={"serial": "S1"})
    other = await create(api, name="ws", attributes={"hostname": "ws", "os": "Linux"})
    content = csv_file(
        [
            ["Asset ID", "Label"],
            [a["id"], "fw-1 renamed"],
            ["", "fw-new"],
        ]
    )
    mapping = {"Asset ID": "id", "Label": "name"}
    r = await do_import(api, content, type_key="appliance", mapping=mapping, mode="upsert", match_on="id")
    assert r.status_code == 200, r.text
    result = r.json()
    assert (result["updated"], result["created"], result["failed"]) == (1, 1, 0), result
    assert result["preview"][0] == {
        "row": 1,
        "action": "update",
        "id": a["id"],
        "name": "fw-1 renamed",
        "changes": {"name": {"old": "fw-1", "new": "fw-1 renamed"}},
    }
    # unknown ids, ids of other types and malformed ids are row errors in upsert mode, never written
    bad = csv_file(
        [
            ["Asset ID", "Label"],
            ["0190f0b4-0000-7000-8000-000000000000", "ghost"],
            [other["id"], "wrong type"],
            ["not-an-id", "garbage"],
        ]
    )
    for match_on in ("id", "name"):
        r = await do_import(api, bad, type_key="appliance", mapping=mapping, mode="upsert", match_on=match_on)
        result = r.json()
        assert result["failed"] == 3 and result["created"] == 0, result
        assert {(e["row"], e["field"]) for e in result["errors"]} == {(1, "id"), (2, "id"), (3, "id")}
    r = await do_import(
        api, bad, type_key="appliance", mapping=mapping, mode="upsert", match_on="id", dry_run=False
    )
    assert r.status_code == 422
    # with another match_on the id must point at the asset that key finds
    mixed = csv_file([["Asset ID", "Label"], [a["id"], "fw-new"], [a["id"], "fw-1"]])  # earlier runs were dry
    r = await do_import(api, mixed, type_key="appliance", mapping=mapping, mode="upsert", match_on="name")
    assert r.status_code == 200, r.text
    result = r.json()
    assert [p["action"] for p in result["preview"]] == ["error", "unchanged"], result
    assert result["errors"][0]["field"] == "id"
    # create mode ignores the id column
    r = await do_import(api, bad, type_key="appliance", mapping=mapping, mode="create", dry_run=False)
    assert r.status_code == 200 and r.json()["created"] == 3
    ids = {i["id"] for i in (await api.get(f"{API}/assets", params={"type": "appliance"})).json()["items"]}
    assert "0190f0b4-0000-7000-8000-000000000000" not in ids and other["id"] not in ids


async def test_import_never_matches_assets_outside_read_scope(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime, admin_ctx: AuthContext
) -> None:
    it = await make_org_unit(runtime, "IT")
    hr = await make_org_unit(runtime, "HR")
    hidden = await create(api, type_key="appliance", name="fw-1", org_unit_id=hr, attributes={"serial": "S1"})
    uid = await make_principal(runtime, "Importer")
    use(app, user_ctx(uid, {"assets:read", "assets:write", "assets:import"}, {"org_units": [it]}))
    records = json.dumps([{"name": "fw-1", "org_unit": "IT"}]).encode()
    for dry_run in (True, False):
        r = await do_import(
            api, records, "x.json", type_key="appliance", mode="upsert", match_on="name", dry_run=dry_run
        )
        assert r.status_code == 200, r.text
        result = r.json()
        assert (result["created"], result["updated"], result["failed"]) == (1, 0, 0), result
    # an id outside the read scope is answered like an id that does not exist
    mapping = {"Asset ID": "id", "Label": "name"}
    content = csv_file(
        [["Asset ID", "Label"], [hidden["id"], "renamed"], ["0190f0b4-0000-7000-8000-000000000000", "x"]]
    )
    result = (await do_import(api, content, type_key="appliance", mapping=mapping, match_on="id")).json()
    assert result["failed"] == 2, result
    hidden_err, ghost_err = result["errors"]
    assert (hidden_err["field"], hidden_err["message"]) == (ghost_err["field"], ghost_err["message"])
    assert "scope" not in json.dumps(result)
    use(app, admin_ctx)
    after = (await api.get(f"{API}/assets/{hidden['id']}")).json()
    assert (after["name"], after["version"]) == ("fw-1", hidden["version"])


async def test_import_size_limit(api: httpx.AsyncClient, runtime: Runtime) -> None:
    runtime.settings.max_import_bytes = 100
    r = await do_import(api, b"name,hostname\n" + b"a,b\n" * 200)
    assert r.status_code == 413


# -- export -------------------------------------------------------------------------------------


async def test_export_csv_escapes_formulas_and_round_trips(api: httpx.AsyncClient) -> None:
    await create(
        api, name="=cmd|' /C calc'!A0", attributes={"hostname": "evil", "os": "Linux"}, tags=["@risk"]
    )
    await create(
        api,
        type_key="appliance",
        name="+plus",
        attributes={"admin_note": "-secret", "cost": {"amount": 12.5, "currency": "CHF"}},
    )
    r = await api.get(f"{API}/export", params={"format": "csv", "type": "machine"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    by_type = {row["type_key"]: row for row in rows}
    assert by_type["workstation"]["name"] == "'=cmd|' /C calc'!A0"
    assert by_type["workstation"]["tags"] == "'@risk"
    assert by_type["appliance"]["name"] == "'+plus"
    assert by_type["appliance"]["attr.admin_note"] == "'-secret"
    assert by_type["appliance"]["attr.cost"] == "12.5 CHF"
    assert list(rows[0])[:9] == [
        "id",
        "type_key",
        "name",
        "status",
        "owner",
        "org_unit",
        "location",
        "criticality",
        "tags",
    ]
    # re-import of the export updates nothing
    r = await do_import(api, r.content, type_key="workstation", mode="upsert", match_on="id")
    result = r.json()
    assert (
        result["unchanged"] == 1 and result["failed"] == 1
    )  # the appliance row has no hostname for workstation


async def test_export_json_and_redaction(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    await create(api, type_key="appliance", name="box", attributes={"admin_note": "hidden"})
    r = await api.get(f"{API}/export", params={"format": "json", "filter": "type:appliance"})
    data = r.json()
    assert [d["attributes"]["admin_note"] for d in data] == ["hidden"]
    uid = await make_principal(runtime, "Exporter")
    use(app, user_ctx(uid, {"assets:read", "assets:export"}))
    data = (await api.get(f"{API}/export", params={"format": "json"})).json()
    assert data[0]["attributes"]["admin_note"] is None and data[0]["redacted_fields"] == ["admin_note"]
    rows = list(csv.DictReader(io.StringIO((await api.get(f"{API}/export")).text)))
    assert rows[0]["attr.admin_note"] == ""
    assert (await api.get(f"{API}/export", params={"filter": "type:("})).status_code == 422
    use(app, user_ctx(uid, {"assets:read"}))
    assert (await api.get(f"{API}/export")).status_code == 403


async def test_every_export_is_audited(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    for i in range(3):
        await create(api, type_key="appliance", name=f"box-{i}")
    await create(api, name="ws", attributes={"hostname": "ws", "os": "Linux"})
    uid = await make_principal(runtime, "Exporter")
    exporter = user_ctx(uid, {"assets:read", "assets:export"})
    exporter.source = "api"
    use(app, exporter)
    assert (await api.get(f"{API}/export", params={"format": "json", "type": "appliance"})).status_code == 200
    assert (
        await api.get(f"{API}/export", params={"filter": "type:machine", "q": "box-1"})
    ).status_code == 200
    assert (await api.get(f"{API}/export", params={"filter": "type:("})).status_code == 422  # not logged
    use(app, AuthContext.system(source="api"))
    r = await api.get(f"{API}/admin/audit", params={"entity_type": "export"})
    assert r.status_code == 200, r.text
    events = r.json()["items"]  # newest first
    assert [(e["actor_id"], e["action"], e["source"]) for e in events] == [
        (uid, "exported", "api"),
        (uid, "exported", "api"),
    ]
    assert events[0]["diff"] == {
        "format": "csv",
        "type": None,
        "filter": "type:machine",
        "q": "box-1",
        "rows": 1,
    }
    assert events[1]["diff"] == {"format": "json", "type": "appliance", "filter": None, "q": None, "rows": 3}


async def test_export_function_streams(
    api: httpx.AsyncClient, runtime: Runtime, admin_ctx: AuthContext
) -> None:
    for i in range(3):
        await create(api, type_key="appliance", name=f"s{i}")
    async with runtime.db.sessionmaker() as s:
        chunks = [c async for c in export_assets(s, admin_ctx, fmt="csv", q="s1")]
    assert len(chunks) == 2 and chunks[1].split(",")[2] == "s1"
