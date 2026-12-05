"""Protection requirements: rating, inheritance (maximum principle), overrides, overview, permissions."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from assetra.api.deps import get_auth
from assetra.core.db import utcnow, uuid7
from assetra.core.models import Principal
from assetra.core.module_admin import set_module_enabled
from assetra.core.rbac import AuthContext, Grant
from assetra.core.runtime import Runtime

API = "/api/v1"


def use(app: FastAPI, ctx: AuthContext) -> None:
    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


async def principal(rt: Runtime) -> str:
    pid = uuid7()
    async with rt.db.sessionmaker() as s:
        s.add(
            Principal(
                id=pid, kind="user", idp="local", display_name="u", created_at=utcnow(), updated_at=utcnow()
            )
        )
        await s.commit()
    return pid


def user(pid: str, *perms: str) -> AuthContext:
    return AuthContext(
        principal_id=pid, display_name="u", kind="user", source="ui", grants=[Grant(frozenset(perms))]
    )


@pytest.fixture
async def api(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> httpx.AsyncClient:
    use(app, admin_ctx)
    return client


async def make(client: httpx.AsyncClient, type_key: str, name: str, **attrs: Any) -> str:
    r = await client.post(f"{API}/assets", json={"type_key": type_key, "name": name, "attributes": attrs})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def link(client: httpx.AsyncClient, src: str, type_key: str, dst: str) -> None:
    r = await client.post(f"{API}/assets/{src}/relations", json={"type_key": type_key, "target_id": dst})
    assert r.status_code == 201, r.text


async def put(client: httpx.AsyncClient, asset_id: str, **body: Any) -> httpx.Response:
    return await client.put(f"{API}/isms/assets/{asset_id}/protection", json=body)


async def get(client: httpx.AsyncClient, asset_id: str) -> dict[str, Any]:
    r = await client.get(f"{API}/isms/assets/{asset_id}/protection")
    assert r.status_code == 200, r.text
    return dict(r.json())


def cia(c: int | None, i: int | None, a: int | None) -> dict[str, int | None]:
    return {"confidentiality": c, "integrity": i, "availability": a}


async def test_inheritance_follows_propagating_relations(api: httpx.AsyncClient) -> None:
    payroll = await make(api, "business_process", "Payroll")
    hr_data = await make(api, "information_asset", "HR records", personal_data=True)
    app_id = await make(api, "application", "HR app")
    vm = await make(api, "virtual_machine", "vm-hr")
    host = await make(api, "hypervisor_host", "esx-1")
    laptop = await make(api, "laptop", "unrelated")
    lic = await make(api, "licence", "HR licence")
    await link(api, payroll, "uses", app_id)
    await link(api, hr_data, "stored_in", app_id)
    await link(api, app_id, "runs_on", vm)
    await link(api, vm, "runs_on", host)
    await link(api, app_id, "licensed_by", lic)  # does not propagate

    assert (await put(api, payroll, confidentiality=2, integrity=3, availability=4)).status_code == 200
    r = await put(api, hr_data, confidentiality=4, integrity=2, availability=None)
    assert r.status_code == 200
    assert r.json()["is_primary"] is True and r.json()["effective"] == cia(4, 2, None)

    host_p = await get(api, host)
    assert host_p["is_primary"] is False and host_p["manual"] is None
    assert host_p["effective"] == cia(4, 3, 4)
    assert {s["name"] for s in host_p["inherited"]["sources"]} == {"Payroll", "HR records"}
    assert (await get(api, laptop))["effective"] == cia(None, None, None)
    assert (await get(api, lic))["effective"] == cia(None, None, None)

    overview = (await api.get(f"{API}/isms/overview")).json()
    assert overview["assets_total"] == 7
    assert overview["with_classification"] == 5  # 2 primaries + app, vm, host
    assert {c["name"] for c in overview["crown_jewels"]} == {
        "Payroll",
        "HR records",
        "HR app",
        "vm-hr",
        "esx-1",
    }
    assert overview["unclassified_primary"] == 0

    # deleting the process removes its contribution
    await api.delete(f"{API}/assets/{payroll}")
    assert (await get(api, host))["effective"] == cia(4, 2, None)


async def test_overrides_need_justification(api: httpx.AsyncClient) -> None:
    proc = await make(api, "business_process", "Sales")
    app_id = await make(api, "application", "CRM")
    await link(api, proc, "uses", app_id)
    await put(api, proc, confidentiality=2, integrity=2, availability=2)
    r = await put(api, app_id, confidentiality=3)
    assert r.status_code == 422  # supporting asset without override
    r = await put(api, app_id, confidentiality=3, override=True)
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "justification"
    r = await put(api, app_id, confidentiality=3, override=True, justification="customer data export")
    assert r.status_code == 200
    body = r.json()
    assert body["override"] is True and body["manual"] == cia(3, None, None)
    assert body["effective"] == cia(3, 2, 2)
    assert (
        await put(api, proc, confidentiality=1, override=True)
    ).status_code == 422  # primaries: no override
    assert (await put(api, app_id, confidentiality=5, override=True, justification="x")).status_code == 422
    r = await put(api, app_id)  # clears the override
    assert r.json()["effective"] == cia(2, 2, 2) and r.json()["override"] is False
    hist = (await api.get(f"{API}/assets/{app_id}/history")).json()["items"]
    assert hist[0]["entity_type"] == "isms_protection"


async def test_permissions_and_crown_jewel_approval(
    api: httpx.AsyncClient, app: FastAPI, runtime: Runtime
) -> None:
    proc = await make(api, "business_process", "Treasury")
    pid = await principal(runtime)
    use(app, user(pid, "assets:read"))
    assert (await api.get(f"{API}/isms/assets/{proc}/protection")).status_code == 403
    use(app, user(pid, "assets:read", "isms:read"))
    assert (await api.get(f"{API}/isms/scale")).status_code == 200
    assert (await put(api, proc, confidentiality=4)).status_code == 403
    use(app, user(pid, "assets:read", "isms:read", "isms:write"))
    assert (await put(api, proc, confidentiality=4)).status_code == 200
    # lowering a crown jewel is held back, even for holders of isms:approve (four-eyes principle)
    use(app, user(pid, "assets:read", "isms:read", "isms:write", "isms:approve"))
    r = await put(api, proc, confidentiality=2)
    assert r.status_code == 202 and r.json()["status"] == "pending"
    assert (await get(api, proc))["effective"] == cia(4, None, None)
    overview = (await api.get(f"{API}/isms/overview")).json()
    assert [c["name"] for c in overview["crown_jewels"]] == ["Treasury"]


async def test_routes_404_while_disabled(
    api: httpx.AsyncClient, runtime: Runtime, admin_ctx: AuthContext
) -> None:
    proc = await make(api, "business_process", "P")
    assert (await put(api, proc, availability=3)).status_code == 200
    async with runtime.db.sessionmaker() as s:
        await set_module_enabled(runtime, s, admin_ctx, "isms", False)
    assert (await api.get(f"{API}/isms/assets/{proc}/protection")).status_code == 404
    assert "isms:read" not in {p["key"] for p in (await api.get(f"{API}/meta/permissions")).json()["items"]}
    async with runtime.db.sessionmaker() as s:
        await set_module_enabled(runtime, s, admin_ctx, "isms", True)
    assert (await get(api, proc))["effective"] == cia(None, None, 3)  # data kept while disabled
