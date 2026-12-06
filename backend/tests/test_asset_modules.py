"""Migrations match the models; first-party asset modules load, enable and disable cleanly."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI
from sqlalchemy.engine import Connection

import assetra_modules.isms.models  # noqa: F401  (module table on Base.metadata)
from assetra.api.deps import get_auth
from assetra.core import migrate
from assetra.core.db import Base
from assetra.core.module_admin import set_module_enabled
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

API = "/api/v1"
SEARCH_OBJECTS = {"asset_fts", "asset_fts_map", "ix_asset_fulltext"}


def _as(app: FastAPI, ctx: AuthContext) -> None:
    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


def _schema_diff(conn: Connection) -> list[Any]:
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    def include(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
        return not (name and (name in SEARCH_OBJECTS or name.startswith("asset_fts")))

    mc = MigrationContext.configure(conn, opts={"include_object": include, "compare_type": False})
    return list(compare_metadata(mc, Base.metadata))


async def test_migrations_match_models(runtime: Runtime) -> None:
    assert runtime.modules.is_enabled("isms")
    async with runtime.db.engine.connect() as conn:
        diff = await conn.run_sync(_schema_diff)
    assert diff == []
    assert await _pending(runtime) == []


async def _pending(rt: Runtime) -> list[str]:
    import asyncio

    return await asyncio.to_thread(migrate.pending, rt.settings, rt.modules)


async def test_builtin_modules_types(app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext) -> None:
    _as(app, admin_ctx)
    mods = {m["id"]: m for m in (await client.get(f"{API}/meta/modules")).json()["items"]}
    assert {k: v["enabled"] for k, v in mods.items()} == {
        "assets_apps": True,
        "assets_cloud": False,
        "assets_it": True,
        "assets_net": True,
        "assets_web": True,
        "conn_dns": True,
        "conn_tls": True,
        "isms": True,
    }
    assert mods["isms"]["ui"]["menu"][0]["route"] == "/isms"
    types = {t["key"]: t for t in (await client.get(f"{API}/types")).json()["items"]}
    assert types["laptop"]["lineage"] == ["laptop", "endpoint", "device"]
    assert types["laptop"]["module"] == "assets_it"
    assert "cloud_resource" not in types
    api_fields = {f["name"]: f for f in types["api_endpoint"]["effective_fields"]}
    assert api_fields["allowed_sources"]["many"] is True
    assert api_fields["allowed_sources"]["sensitivity"] == "confidential"
    cert_fields = {f["name"]: f for f in types["tls_certificate"]["effective_fields"]}
    assert {"self_signed", "signature_algorithm", "chain"} <= set(cert_fields)
    assert "RSA-1024" in cert_fields["key_type"]["values"] and "other" in cert_fields["key_type"]["values"]
    domain_fields = {f["name"] for f in types["domain"]["effective_fields"]}
    assert {"cname", "mail_servers", "registry_status"} <= domain_fields
    kinds = {k["key"]: k["module"] for k in (await client.get(f"{API}/connector-kinds")).json()["items"]}
    assert kinds == {"tls": "conn_tls", "dns": "conn_dns"}
    rels = {r["key"] for r in (await client.get(f"{API}/relation-types")).json()["items"]}
    assert {"runs_on", "in_prefix", "secured_by", "exposed_by", "processes"} <= rels

    laptop = await client.post(
        f"{API}/assets",
        json={
            "type_key": "laptop",
            "name": "LT-1",
            "attributes": {"serial_number": "X1", "encryption": "BitLocker"},
        },
    )
    assert laptop.status_code == 201, laptop.text
    api = await client.post(
        f"{API}/assets",
        json={
            "type_key": "api_endpoint",
            "name": "Payments API",
            "attributes": {
                "base_url": "https://api.example.ch/pay",
                "allowed_sources": ["10.20.0.0/16", "192.0.2.7"],
            },
        },
    )
    assert api.status_code == 201, api.text
    assert api.json()["attributes"]["allowed_sources"] == ["10.20.0.0/16", "192.0.2.7/32"]
    hits = (
        await client.get(
            f"{API}/assets", params={"filter": "type:interface attr.allowed_sources:10.20.0.0/16"}
        )
    ).json()
    assert [h["name"] for h in hits["items"]] == ["Payments API"]
    ip = await client.post(
        f"{API}/assets",
        json={"type_key": "ip_address", "name": "10.0.0.1", "attributes": {"address": "10.0.0.1"}},
    )
    assert ip.status_code == 201 and ip.json()["status"] == "active"
    pfx = await client.post(
        f"{API}/assets", json={"type_key": "prefix", "name": "lan", "attributes": {"cidr": "10.0.0.0/24"}}
    )
    r = await client.post(
        f"{API}/assets/{ip.json()['id']}/relations",
        json={"type_key": "in_prefix", "target_id": pfx.json()["id"]},
    )
    assert r.status_code == 201
    r = await client.post(
        f"{API}/assets/{ip.json()['id']}/relations",
        json={"type_key": "in_prefix", "target_id": laptop.json()["id"]},
    )
    assert r.status_code == 422  # to_types: [prefix]


async def test_module_disable_and_enable(
    app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext, runtime: Runtime
) -> None:
    _as(app, admin_ctx)
    laptop = (await client.post(f"{API}/assets", json={"type_key": "laptop", "name": "keep me"})).json()
    assert (await client.get(f"{API}/isms/scale")).status_code == 200

    async with runtime.db.sessionmaker() as s:
        await set_module_enabled(runtime, s, admin_ctx, "isms", False)
        await set_module_enabled(runtime, s, admin_ctx, "assets_it", False)
    assert (await client.get(f"{API}/isms/scale")).status_code == 404
    assert (await client.get(f"{API}/isms/overview")).status_code == 404
    types = {
        t["key"]: t
        for t in (await client.get(f"{API}/types", params={"include_disabled": "true"})).json()["items"]
    }
    assert types["laptop"]["enabled"] is False
    assert "laptop" not in {t["key"] for t in (await client.get(f"{API}/types")).json()["items"]}
    # data stays: the laptop is still readable, but no new laptops can be created
    assert (await client.get(f"{API}/assets/{laptop['id']}")).json()["name"] == "keep me"
    r = await client.post(f"{API}/assets", json={"type_key": "laptop", "name": "new"})
    assert r.status_code == 422

    async with runtime.db.sessionmaker() as s:
        await set_module_enabled(runtime, s, admin_ctx, "assets_it", True)
        await set_module_enabled(runtime, s, admin_ctx, "isms", True)
        await set_module_enabled(runtime, s, admin_ctx, "assets_cloud", True)
    assert (await client.get(f"{API}/isms/scale")).json()["levels"][3]["key"] == "very_high"
    r = await client.post(
        f"{API}/assets",
        json={
            "type_key": "cloud_resource",
            "name": "vm",
            "attributes": {"provider": "azure", "resource_id": "/sub/x"},
        },
    )
    assert r.status_code == 201, r.text
    assert await _pending(runtime) == []
