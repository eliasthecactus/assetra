"""Helpers for asset-engine tests: auth contexts, principals, org units and a set of custom types."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import FastAPI

from assetra.api.deps import get_auth
from assetra.core.db import utcnow, uuid7
from assetra.core.models import OrgUnit, Principal
from assetra.core.rbac import AuthContext, Grant, Scope
from assetra.core.runtime import Runtime

API = "/api/v1"


def use(app: FastAPI, ctx: AuthContext) -> None:
    """Every request runs as ``ctx``."""

    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


def user_ctx(
    principal_id: str,
    perms: set[str] | frozenset[str],
    scope: dict[str, list[str]] | None = None,
    *,
    extra: list[Grant] | None = None,
    name: str = "user",
) -> AuthContext:
    return AuthContext(
        principal_id=principal_id,
        display_name=name,
        kind="user",
        source="ui",
        grants=[Grant(frozenset(perms), Scope.from_json(scope)), *(extra or [])],
        auth_source="local",
        session_id="test-session",
    )


async def make_principal(rt: Runtime, name: str, email: str | None = None, kind: str = "user") -> str:
    pid = uuid7()
    async with rt.db.sessionmaker() as s:
        s.add(
            Principal(
                id=pid,
                kind=kind,
                idp="local",
                display_name=name,
                email=email,
                external_id=None,
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        await s.commit()
    return pid


async def make_org_unit(rt: Runtime, name: str) -> str:
    oid = uuid7()
    async with rt.db.sessionmaker() as s:
        s.add(OrgUnit(id=oid, name=name, kind="department"))
        await s.commit()
    return oid


CUSTOM_TYPES: list[dict[str, Any]] = [
    {
        "key": "machine",
        "name": "Machine",
        "is_abstract": True,
        "fields": {
            "serial": {"type": "string", "unique": True},
            "os": {"type": "enum", "values": ["Windows", "Linux", "macOS"]},
            "ram_gb": {"type": "int", "min": 1, "max": 1024},
            "admin_note": {"type": "string", "sensitivity": "confidential"},
            "allowed_sources": {"type": "cidr", "many": True, "sensitivity": "confidential"},
            "contact": {"type": "email"},
            "cost": {"type": "money"},
        },
    },
    {
        "key": "workstation",
        "name": "Workstation",
        "parent_key": "machine",
        "fields": {
            "hostname": {"type": "string", "regex": "[a-z0-9-]+", "required": True},
            "encrypted": {"type": "bool", "default": False},
        },
    },
    {"key": "appliance", "name": "Appliance", "parent_key": "machine", "fields": {}},
    {
        "key": "service",
        "name": "Service",
        "fields": {
            "url": {"type": "url", "required": True},
            "runs_on_ref": {"type": "asset_ref", "ref_type": "machine"},
        },
    },
]
CUSTOM_RELATIONS: list[dict[str, Any]] = [
    {
        "key": "hosted_on",
        "name": "is hosted on",
        "inverse_name": "hosts",
        "from_types": ["service"],
        "to_types": ["machine"],
        "cardinality": "many_to_one",
        "propagates_protection": True,
    },
    {
        "key": "paired_with",
        "name": "is paired with",
        "inverse_name": "is paired with",
        "cardinality": "one_to_one",
    },
]


async def install_types(client: httpx.AsyncClient) -> None:
    for t in CUSTOM_TYPES:
        r = await client.post(f"{API}/types", json=t)
        assert r.status_code == 201, r.text
    for rel in CUSTOM_RELATIONS:
        r = await client.post(f"{API}/relation-types", json=rel)
        assert r.status_code == 201, r.text


async def create(client: httpx.AsyncClient, **data: Any) -> dict[str, Any]:
    data.setdefault("type_key", "workstation")
    if data["type_key"] == "workstation":
        data.setdefault("attributes", {}).setdefault("hostname", data["name"].lower().replace(" ", "-"))
    r = await client.post(f"{API}/assets", json=data)
    assert r.status_code == 201, r.text
    return dict(r.json())


async def patch(client: httpx.AsyncClient, asset: dict[str, Any], **data: Any) -> httpx.Response:
    return await client.patch(
        f"{API}/assets/{asset['id']}", json=data, headers={"If-Match": f'"{asset["version"]}"'}
    )
