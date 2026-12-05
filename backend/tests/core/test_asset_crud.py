"""Asset CRUD, optimistic locking, validation, redaction, scopes, history and idempotency."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest
from assetkit import API, create, install_types, make_org_unit, make_principal, patch, use, user_ctx
from fastapi import FastAPI
from sqlalchemy import delete

from assetra.core import history
from assetra.core.db import utcnow
from assetra.core.models import Asset
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> httpx.AsyncClient:
    use(app, admin_ctx)
    await install_types(client)
    return client


async def test_create_read_update_with_etag_and_sources(api: httpx.AsyncClient) -> None:
    r = await api.post(
        f"{API}/assets",
        json={
            "type_key": "workstation",
            "name": "  ws   01 ",
            "attributes": {"hostname": "ws-01", "os": "Linux", "ram_gb": 16, "contact": "Ops@Example.org"},
            "tags": ["Finance", "finance", "Lab"],
            "criticality": "high",
        },
    )
    assert r.status_code == 201, r.text
    asset = r.json()
    assert r.headers["ETag"] == '"1"'
    assert r.headers["Location"] == f"/api/v1/assets/{asset['id']}"
    assert asset["name"] == "ws 01"
    assert asset["status"] == "in_use"  # default status
    assert asset["type_name"] == "Workstation"
    assert asset["attributes"]["encrypted"] is False  # field default
    assert asset["attributes"]["contact"] == "Ops@example.org"  # normalised email
    assert [t["name"] for t in asset["tags"]] == ["Finance", "Lab"]
    assert asset["sources"]["hostname"]["source"] == "api"
    assert asset["sources"]["name"]["source"] == "api"
    assert asset["created_at"].endswith("Z")

    r = await api.get(f"{API}/assets/{asset['id']}")
    assert r.status_code == 200 and r.headers["ETag"] == '"1"'

    r = await patch(api, asset, attributes={"os": "macOS", "ram_gb": None}, tags=["Lab"])
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["version"] == 2 and r.headers["ETag"] == '"2"'
    assert updated["attributes"]["os"] == "macOS"
    assert "ram_gb" not in updated["attributes"]
    assert "ram_gb" not in updated["sources"]
    assert [t["name"] for t in updated["tags"]] == ["Lab"]

    # no-op patch: no new version
    r = await api.patch(f"{API}/assets/{asset['id']}", json={"name": "ws 01"}, headers={"If-Match": "2"})
    assert r.status_code == 200 and r.json()["version"] == 2


async def test_optimistic_locking(api: httpx.AsyncClient) -> None:
    asset = await create(api, name="lock")
    r = await api.patch(f"{API}/assets/{asset['id']}", json={"name": "x"})
    assert r.status_code == 428
    assert r.json()["type"].endswith("/precondition-required")
    ok = await patch(api, asset, name="first")
    assert ok.status_code == 200
    stale = await patch(api, asset, name="second")  # still based on version 1
    assert stale.status_code == 409
    assert stale.json()["current_version"] == 2
    r = await api.patch(f"{API}/assets/{asset['id']}", json={"name": "w"}, headers={"If-Match": 'W/"2"'})
    assert r.status_code == 200


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"type_key": "machine", "name": "a"}, "type_key"),  # abstract
        ({"type_key": "nope", "name": "a"}, "type_key"),
        ({"type_key": "workstation", "name": "a", "attributes": {}}, "attributes.hostname"),  # required
        (
            {"type_key": "workstation", "name": "a", "attributes": {"hostname": "UPPER"}},
            "attributes.hostname",
        ),
        ({"type_key": "appliance", "name": "a", "attributes": {"os": "BeOS"}}, "attributes.os"),
        ({"type_key": "appliance", "name": "a", "attributes": {"ram_gb": 0}}, "attributes.ram_gb"),
        ({"type_key": "appliance", "name": "a", "attributes": {"bogus": 1}}, "attributes.bogus"),
        ({"type_key": "appliance", "name": "a", "attributes": {"cost": {"amount": 1}}}, "attributes.cost"),
        ({"type_key": "appliance", "name": "a", "status": "flying"}, "status"),
        (
            {"type_key": "appliance", "name": "a", "owner_id": "0190f0b4-0000-7000-8000-000000000000"},
            "owner_id",
        ),
        (
            {"type_key": "appliance", "name": "a", "location_id": "0190f0b4-0000-7000-8000-000000000000"},
            "location_id",
        ),
        ({"type_key": "service", "name": "a", "attributes": {"url": "not a url"}}, "attributes.url"),
    ],
)
async def test_validation_errors(api: httpx.AsyncClient, data: dict[str, Any], field: str) -> None:
    r = await api.post(f"{API}/assets", json=data)
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["type"].endswith("/validation-failed")
    assert field in [e["field"] for e in body["errors"]]


async def test_asset_ref_and_location_checks(api: httpx.AsyncClient) -> None:
    machine = await create(api, type_key="appliance", name="fw")
    svc = await create(
        api,
        type_key="service",
        name="web",
        attributes={"url": "https://x.example", "runs_on_ref": machine["id"]},
    )
    assert svc["attributes"]["runs_on_ref"] == machine["id"]
    r = await api.post(
        f"{API}/assets",
        json={
            "type_key": "service",
            "name": "bad",
            "attributes": {"url": "https://y.example", "runs_on_ref": svc["id"]},
        },
    )
    assert r.status_code == 422 and "expected machine" in r.text
    loc = await create(api, type_key="location", name="HQ", attributes={"site": "Bern"})
    ws = await create(api, name="placed", location_id=loc["id"])
    assert ws["location"] == {"id": loc["id"], "name": "HQ"}
    r = await api.post(
        f"{API}/assets", json={"type_key": "appliance", "name": "x", "location_id": machine["id"]}
    )
    assert r.status_code == 422 and "not a location" in r.text


async def test_unique_within_type_and_subtypes(api: httpx.AsyncClient) -> None:
    await create(api, type_key="appliance", name="a1", attributes={"serial": "SN-1"})
    # serial is defined on the abstract parent: unique across workstation and appliance
    r = await api.post(
        f"{API}/assets",
        json={"type_key": "workstation", "name": "w1", "attributes": {"serial": "SN-1", "hostname": "w"}},
    )
    assert r.status_code == 409
    assert r.json()["errors"][0]["field"] == "attributes.serial"
    other = await create(api, type_key="appliance", name="a2", attributes={"serial": "SN-2"})
    r = await patch(api, other, attributes={"serial": "SN-1"})
    assert r.status_code == 409
    # soft-deleted assets release the value; restoring re-checks it
    first = (await api.get(f"{API}/assets", params={"attr.serial": "SN-1"})).json()["items"][0]
    assert (await api.delete(f"{API}/assets/{first['id']}")).status_code == 204
    assert (await patch(api, other, attributes={"serial": "SN-1"})).status_code == 200
    r = await api.post(f"{API}/assets/{first['id']}/restore")
    assert r.status_code == 409


async def test_soft_delete_restore_and_purge(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    asset = await create(api, name="gone")
    r = await api.post(f"{API}/assets/{asset['id']}/restore")
    assert r.status_code == 200 and r.json()["version"] == 1  # not deleted: unchanged
    r = await api.delete(f"{API}/assets/{asset['id']}?purge=true")
    assert r.status_code == 409  # purge needs a soft-deleted asset
    assert (await api.delete(f"{API}/assets/{asset['id']}", params={"reason": "lost"})).status_code == 204
    r = await api.get(f"{API}/assets/{asset['id']}")
    assert r.status_code == 200 and r.json()["deleted_at"] is not None
    listed = (await api.get(f"{API}/assets")).json()
    assert asset["id"] not in [a["id"] for a in listed["items"]]
    listed = (await api.get(f"{API}/assets", params={"include_deleted": "true"})).json()
    assert asset["id"] in [a["id"] for a in listed["items"]]
    r = await patch(api, {"id": asset["id"], "version": 2}, name="x")
    assert r.status_code == 409  # deleted assets are read-only

    restored = await api.post(f"{API}/assets/{asset['id']}/restore")
    assert restored.status_code == 200 and restored.json()["deleted_at"] is None
    assert (await api.delete(f"{API}/assets/{asset['id']}")).status_code == 204

    # a user session without recent re-authentication cannot purge
    uid = await make_principal(runtime, "Purger")
    purger = user_ctx(uid, {"assets:read", "assets:delete", "assets:purge"})
    use(app, purger)
    r = await api.delete(f"{API}/assets/{asset['id']}", params={"purge": "true"})
    assert r.status_code == 403 and r.json()["type"].endswith("/reauth-required")
    purger.reauth_at = utcnow() - timedelta(minutes=1)
    r = await api.delete(f"{API}/assets/{asset['id']}", params={"purge": "true", "reason": "gdpr"})
    assert r.status_code == 204
    assert (await api.get(f"{API}/assets/{asset['id']}")).status_code == 404
    # purge without the permission
    use(app, user_ctx(uid, {"assets:read", "assets:delete"}))
    assert (await api.delete(f"{API}/assets/x?purge=true")).status_code == 403


async def test_confidential_fields_are_redacted(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime
) -> None:
    asset = await create(
        api,
        type_key="appliance",
        name="fw",
        attributes={"admin_note": "pw in vault", "allowed_sources": ["10.0.0.1"]},
    )
    assert asset["attributes"]["allowed_sources"] == ["10.0.0.1/32"]
    assert asset["redacted_fields"] == []
    uid = await make_principal(runtime, "Reader")
    use(app, user_ctx(uid, {"assets:read", "assets:write", "history:read"}))
    got = (await api.get(f"{API}/assets/{asset['id']}")).json()
    assert got["attributes"]["admin_note"] is None and got["attributes"]["allowed_sources"] is None
    assert got["redacted_fields"] == ["admin_note", "allowed_sources"]
    # echoing the redacted null back does not wipe the value; writing a value is refused
    r = await patch(api, got, name="fw2", attributes={"admin_note": None})
    assert r.status_code == 200
    r = await patch(api, r.json(), attributes={"admin_note": "guess"})
    assert r.status_code == 403
    # no filtering on confidential attributes, no leaking through history or search
    r = await api.get(f"{API}/assets", params={"filter": "attr.admin_note:pw"})
    assert r.status_code == 422
    hist = (await api.get(f"{API}/assets/{asset['id']}/history")).json()["items"]
    created = next(e for e in hist if e["action"] == "created")
    assert created["diff"]["attributes.admin_note"] == {"old": None, "new": None, "redacted": True}
    assert (await api.get(f"{API}/search", params={"q": "vault"})).json()["items"] == []
    use(app, user_ctx(uid, {"assets:read", "assets.confidential:read"}))
    got = (await api.get(f"{API}/assets/{asset['id']}")).json()
    assert got["attributes"]["admin_note"] == "pw in vault"


async def test_role_scopes_on_reads_and_writes(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime
) -> None:
    finance = await make_org_unit(runtime, "Finance")
    hr = await make_org_unit(runtime, "HR")
    a_fin = await create(api, name="fin-1", org_unit_id=finance)
    a_hr = await create(api, name="hr-1", org_unit_id=hr)
    appliance = await create(api, type_key="appliance", name="app-fin", org_unit_id=finance)
    uid = await make_principal(runtime, "Scoped")
    ctx = user_ctx(uid, {"assets:read", "assets:write"}, {"types": ["workstation"], "org_units": [finance]})
    use(app, ctx)
    ids = [a["id"] for a in (await api.get(f"{API}/assets")).json()["items"]]
    assert ids == [a_fin["id"]]
    assert (await api.get(f"{API}/assets/{a_hr['id']}")).status_code == 404
    assert (await api.get(f"{API}/assets/{appliance['id']}")).status_code == 404
    # cannot move an asset out of scope, cannot create outside the scope
    r = await patch(api, a_fin, org_unit_id=hr)
    assert r.status_code == 403
    r = await api.post(f"{API}/assets", json={"type_key": "appliance", "name": "x", "org_unit_id": finance})
    assert r.status_code == 403
    r = await api.post(
        f"{API}/assets",
        json={
            "type_key": "workstation",
            "name": "ok",
            "org_unit_id": finance,
            "attributes": {"hostname": "ok"},
        },
    )
    assert r.status_code == 201
    # tag scopes
    use(app, user_ctx(uid, {"assets:read"}, {"tags": ["Lab"]}))
    assert (await api.get(f"{API}/assets")).json()["total"] == 0


async def test_history_chain_and_own_events(api: httpx.AsyncClient, app: FastAPI, runtime: Runtime) -> None:
    asset = await create(api, name="hist", attributes={"hostname": "hist"})
    r = await patch(api, asset, name="hist2", reason="rename")
    assert r.status_code == 200
    uid = await make_principal(runtime, "Contributor")
    use(app, user_ctx(uid, {"assets:read", "assets:write", "history.own:read"}, name="Contributor"))
    r = await patch(api, r.json(), attributes={"os": "Linux"})
    assert r.status_code == 200
    own = (await api.get(f"{API}/assets/{asset['id']}/history")).json()
    assert [e["actor_name"] for e in own["items"]] == ["Contributor"]
    assert own["items"][0]["diff"]["attributes.os"] == {"old": None, "new": "Linux"}
    assert own["items"][0]["source"] == "ui"
    use(app, user_ctx(uid, {"assets:read"}))
    assert (await api.get(f"{API}/assets/{asset['id']}/history")).status_code == 403
    use(app, user_ctx(uid, {"assets:read", "history:read"}))
    full = (await api.get(f"{API}/assets/{asset['id']}/history", params={"limit": 2})).json()
    assert full["total"] == 3 and len(full["items"]) == 2 and full["next_cursor"]
    assert full["items"][1]["reason"] == "rename"
    rest = (
        await api.get(f"{API}/assets/{asset['id']}/history", params={"cursor": full["next_cursor"]})
    ).json()
    assert [e["action"] for e in rest["items"]] == ["created"]
    async with runtime.db.sessionmaker() as s:
        result = await history.verify_chain(s)
    assert result.ok and result.checked >= 3


async def test_idempotency_key(api: httpx.AsyncClient) -> None:
    body = {"type_key": "appliance", "name": "idem"}
    first = await api.post(f"{API}/assets", json=body, headers={"Idempotency-Key": "k-1"})
    again = await api.post(f"{API}/assets", json=body, headers={"Idempotency-Key": "k-1"})
    assert first.status_code == again.status_code == 201
    assert first.json() == again.json() and again.headers["Idempotent-Replayed"] == "true"
    assert again.headers["ETag"] == '"1"'
    assert (await api.get(f"{API}/assets", params={"q": "idem"})).json()["total"] == 1
    other = await api.post(
        f"{API}/assets", json={**body, "name": "other"}, headers={"Idempotency-Key": "k-1"}
    )
    assert other.status_code == 409


async def test_owner_and_tags_and_status(api: httpx.AsyncClient, runtime: Runtime) -> None:
    owner = await make_principal(runtime, "Owner Person", "owner@example.org")
    asset = await create(api, name="owned", owner_id=owner, tags=["blue"], status="in_repair")
    assert asset["owner"] == {
        "id": owner,
        "display_name": "Owner Person",
        "email": "owner@example.org",
        "kind": "user",
    }
    assert asset["status"] == "in_repair"
    tags = (await api.get(f"{API}/tags")).json()["items"]
    assert [(t["name"], t["usage"]) for t in tags] == [("blue", 1)]
    r = await patch(api, asset, status="retired", owner_id=None)
    assert r.status_code == 200 and r.json()["owner"] is None


async def test_location_type_statuses(api: httpx.AsyncClient) -> None:
    loc = await create(api, type_key="location", name="Bern", attributes={"site": "Bern"})
    assert loc["status"] == "active"
    r = await api.post(
        f"{API}/assets",
        json={"type_key": "location", "name": "x", "status": "in_use", "attributes": {"site": "x"}},
    )
    assert r.status_code == 422


async def test_audit_log_redacts_confidential_values(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime, admin_ctx: AuthContext
) -> None:
    box = await create(api, type_key="appliance", name="box", attributes={"admin_note": "pin 1234"})
    assert (await patch(api, box, name="box-2", attributes={"admin_note": "pin 5678"})).status_code == 200

    async def audit_texts(perms: set[str]) -> tuple[list[dict[str, Any]], str, str]:
        use(app, user_ctx(await make_principal(runtime, "Auditor"), perms))
        listed = (await api.get(f"{API}/admin/audit", params={"entity_type": "asset"})).json()["items"]
        exported = (await api.get(f"{API}/admin/audit/export", params={"format": "json"})).text
        csv_text = (await api.get(f"{API}/admin/audit/export", params={"format": "csv"})).text
        return [e["diff"] for e in listed], exported, csv_text

    diffs, exported, csv_text = await audit_texts({"audit:read", "audit:export"})
    assert diffs and all(
        d["attributes.admin_note"] == {"old": None, "new": None, "redacted": True} for d in diffs
    )
    assert any(d.get("name") == {"old": "box", "new": "box-2"} for d in diffs)
    assert "pin " not in exported and "pin " not in csv_text and "box-2" in exported

    diffs, exported, csv_text = await audit_texts({"audit:read", "audit:export", "assets.confidential:read"})
    assert {d["attributes.admin_note"]["new"] for d in diffs} == {"pin 1234", "pin 5678"}
    assert "pin 5678" in exported and "pin 5678" in csv_text

    # the asset row is gone (purged): values of fields confidential in any type stay hidden
    async for s in runtime.db.write_session():
        await s.execute(delete(Asset).where(Asset.id == box["id"]))
        await s.commit()
    diffs, exported, _ = await audit_texts({"audit:read", "audit:export"})
    assert all(d["attributes.admin_note"].get("redacted") for d in diffs) and "pin " not in exported
    # stored rows and the hash chain are untouched
    use(app, admin_ctx)
    assert (await api.get(f"{API}/admin/audit/verify")).json()["ok"] is True
