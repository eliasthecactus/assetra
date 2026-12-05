"""Admin API: settings, roles, users and role assignments, MFA reset, modules, audit log."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from typing import ClassVar

import httpx
import pytest
from authkit import events_of, login, make_local_user, new_client, run_setup, xsrf
from fastapi import FastAPI
from sqlalchemy import func, select, update

from assetra.api.app import create_app
from assetra.config import Settings
from assetra.core import history
from assetra.core.models import AssetType, ChangeEvent
from assetra.core.modules import AssetraModule, ModuleManager, Registry
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime


async def test_settings_roundtrip_and_validation(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await run_setup(client, runtime)
    r = await client.get("/api/v1/admin/settings")
    assert r.json() == {
        "base_url": "http://testserver",
        "local_login": "all",
        "session_idle_minutes": 60,
        "session_absolute_hours": 12,
    }
    r = await client.patch(
        "/api/v1/admin/settings",
        json={"session_idle_minutes": 30, "session_absolute_hours": 8},
        headers=xsrf(client),
    )
    assert r.status_code == 200 and r.json()["session_idle_minutes"] == 30
    r = await client.patch("/api/v1/admin/settings", json={"session_idle_minutes": 600}, headers=xsrf(client))
    assert r.status_code == 422
    r = await client.patch("/api/v1/admin/settings", json={"local_login": "nobody"}, headers=xsrf(client))
    assert r.status_code == 422
    changes = await events_of(runtime, entity_type="setting", action="updated")
    assert {e.entity_id for e in changes} == {"auth.session_idle_minutes", "auth.session_absolute_hours"}


async def test_admin_endpoints_need_permissions(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime
) -> None:
    await run_setup(client, runtime)
    viewer = await make_local_user(runtime, "vic", roles=["viewer"])
    async with new_client(app) as c:
        await login(c, viewer)
        for path in (
            "/api/v1/admin/settings",
            "/api/v1/admin/users",
            "/api/v1/admin/roles",
            "/api/v1/admin/modules",
            "/api/v1/admin/audit",
            "/api/v1/admin/audit/verify",
        ):
            r = await c.get(path)
            assert r.status_code == 403, path
            assert r.json()["missing"]
    async with new_client(app) as anon:
        assert (await anon.get("/api/v1/admin/users")).status_code == 401


def test_permission_wildcards_match_whole_modules() -> None:
    from assetra.core.rbac import is_known_permission, permission_matches

    assert permission_matches("*", "isms:read")
    assert permission_matches("isms.*", "isms:read")
    assert permission_matches("isms.*", "isms.risk:accept")
    assert permission_matches("assets.*", "assets.confidential:read")
    assert permission_matches("admin.*", "admin.users:manage")
    assert not permission_matches("isms.*", "ismsx:read")
    assert not permission_matches("isms.*", "assets:read")
    assert not permission_matches("assets:read", "assets:write")
    catalog = ["assets:read", "assets.confidential:read", "admin.users:manage", "isms:read"]
    assert is_known_permission("isms.*", catalog)
    assert is_known_permission("admin.*", catalog)
    assert is_known_permission("*", catalog)
    assert not is_known_permission("nope.*", catalog)
    assert not is_known_permission(".*", catalog)
    assert not is_known_permission("admin.users.*", catalog)  # only whole modules
    assert not is_known_permission("isms:*", catalog)


async def test_roles_accept_module_wildcards(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime
) -> None:
    await run_setup(client, runtime)
    r = await client.post(
        "/api/v1/admin/roles",
        json={"key": "readers", "name": "Readers", "permissions": ["assets.*", "types:read"]},
        headers=xsrf(client),
    )
    assert r.status_code == 201, r.text
    assert r.json()["permissions"] == ["assets.*", "types:read"]
    for bad in ("nope.*", "assets:*", "admin.users.*"):
        r = await client.patch(
            "/api/v1/admin/roles/readers", json={"permissions": [bad]}, headers=xsrf(client)
        )
        assert r.status_code == 422, bad
        assert r.json()["errors"][0]["message"] == f"unknown permission {bad!r}"
    user = await make_local_user(runtime, "rita", roles=["readers"])
    async with new_client(app) as c:
        await login(c, user)
        perms = set((await c.get("/api/v1/meta/me")).json()["permissions"])
        assert {"assets:read", "assets:write", "assets:export", "assets.confidential:read"} <= perms
        assert "admin.users:manage" not in perms
        assert (await c.get("/api/v1/assets")).status_code == 200
        assert (await c.get("/api/v1/admin/roles")).status_code == 403


async def test_roles_builtin_readonly_custom_crud_and_no_escalation(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime
) -> None:
    await run_setup(client, runtime)
    roles = (await client.get("/api/v1/admin/roles")).json()["items"]
    assert {"viewer", "administrator", "auditor"} <= {r["key"] for r in roles if r["builtin"]}

    r = await client.patch("/api/v1/admin/roles/viewer", json={"name": "Hacked"}, headers=xsrf(client))
    assert r.status_code == 409
    assert (await client.delete("/api/v1/admin/roles/viewer", headers=xsrf(client))).status_code == 409

    r = await client.post(
        "/api/v1/admin/roles",
        json={"key": "bad", "name": "Bad", "permissions": ["nope:x"]},
        headers=xsrf(client),
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/v1/admin/roles",
        json={"key": "helpdesk", "name": "Helpdesk", "permissions": ["assets:read", "admin.users:manage"]},
        headers=xsrf(client),
    )
    assert r.status_code == 201, r.text
    r = await client.patch(
        "/api/v1/admin/roles/helpdesk",
        json={"permissions": ["assets:read", "assets:write"]},
        headers=xsrf(client),
    )
    assert r.status_code == 200 and r.json()["permissions"] == ["assets:read", "assets:write"]
    ev = (await events_of(runtime, entity_type="role", entity_id="helpdesk"))[-1]
    assert ev.severity == "high" and ev.diff["permissions"]["new"] == ["assets:read", "assets:write"]

    # a user manager without wider rights can neither grant administrator nor build a role with "*"
    await client.patch(
        "/api/v1/admin/roles/helpdesk",
        json={"permissions": ["assets:read", "admin.users:manage", "admin.roles:manage"]},
        headers=xsrf(client),
    )
    manager = await make_local_user(runtime, "hank", roles=["helpdesk"])
    target = await make_local_user(runtime, "tom", roles=[])
    async with new_client(app) as c:
        await login(c, manager)
        r = await c.post(
            f"/api/v1/admin/users/{target.id}/roles", json={"role_key": "administrator"}, headers=xsrf(c)
        )
        assert r.status_code == 403 and "*" in r.json()["missing"]
        r = await c.post(
            "/api/v1/admin/roles", json={"key": "god", "name": "God", "permissions": ["*"]}, headers=xsrf(c)
        )
        assert r.status_code == 403
        r = await c.post(
            f"/api/v1/admin/users/{target.id}/roles", json={"role_key": "viewer"}, headers=xsrf(c)
        )
        assert r.status_code == 403  # viewer includes types:read and tokens:manage, which hank lacks

    # in-use roles cannot be deleted
    r = await client.delete("/api/v1/admin/roles/helpdesk", headers=xsrf(client))
    assert r.status_code == 409


async def test_users_assignments_scopes_and_guards(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime
) -> None:
    admin = await run_setup(client, runtime)
    bob = await make_local_user(runtime, "bob", roles=[])

    page = (await client.get("/api/v1/admin/users", params={"q": "BOB"})).json()
    assert page["total"] == 1 and page["items"][0]["username"] == "bob" and page["items"][0]["roles"] == []
    page = (await client.get("/api/v1/admin/users", params={"limit": 1})).json()
    assert page["total"] == 2 and page["next_cursor"]
    nxt = (await client.get("/api/v1/admin/users", params={"limit": 1, "cursor": page["next_cursor"]})).json()
    assert nxt["next_cursor"] is None and nxt["items"][0]["id"] != page["items"][0]["id"]

    r = await client.post(
        f"/api/v1/admin/users/{bob.id}/roles",
        json={"role_key": "contributor", "scope": {"types": ["no_such_type"]}},
        headers=xsrf(client),
    )
    assert r.status_code == 422
    async with runtime.db.sessionmaker() as s:
        type_key = (await s.scalars(select(AssetType.key).order_by(AssetType.key))).first()
    scope = {"types": [type_key] if type_key else [], "org_units": [], "locations": [], "tags": ["finance"]}
    r = await client.post(
        f"/api/v1/admin/users/{bob.id}/roles",
        json={"role_key": "contributor", "scope": scope},
        headers=xsrf(client),
    )
    assert r.status_code == 201, r.text
    assignment = r.json()
    assert assignment["scope"]["tags"] == ["finance"] and assignment["source"] == "manual"
    r = await client.post(
        f"/api/v1/admin/users/{bob.id}/roles",
        json={"role_key": "contributor", "scope": scope},
        headers=xsrf(client),
    )
    assert r.status_code == 409
    listed = (await client.get(f"/api/v1/admin/users/{bob.id}/roles")).json()["items"]
    assert [a["id"] for a in listed] == [assignment["id"]]
    async with new_client(app) as c:
        me = (await login(c, bob)).json()
        assert me["roles"][0]["scope"]["tags"] == ["finance"]

    r = await client.delete(f"/api/v1/admin/role-assignments/{assignment['id']}", headers=xsrf(client))
    assert r.status_code == 204
    high = [e for e in await events_of(runtime, entity_type="role_assignment") if e.severity == "high"]
    assert [e.action for e in high] == ["created", "deleted"]

    # never lock the instance out
    admin_assignment = next(
        a
        for a in (await client.get(f"/api/v1/admin/users/{admin.id}/roles")).json()["items"]
        if a["role_key"] == "administrator"
    )
    r = await client.delete(f"/api/v1/admin/role-assignments/{admin_assignment['id']}", headers=xsrf(client))
    assert r.status_code == 409
    r = await client.patch(f"/api/v1/admin/users/{admin.id}", json={"is_active": False}, headers=xsrf(client))
    assert r.status_code == 409

    # deactivation ends sessions; break-glass only for local password accounts
    async with new_client(app) as c:
        await login(c, bob)
        r = await client.patch(
            f"/api/v1/admin/users/{bob.id}", json={"is_active": False}, headers=xsrf(client)
        )
        assert r.status_code == 200 and r.json()["is_active"] is False
        assert (await c.get("/api/v1/meta/me")).status_code == 401
        assert (await login(c, bob)).status_code == 401
    sa = (
        await client.post(
            "/api/v1/admin/service-accounts", json={"display_name": "Bot"}, headers=xsrf(client)
        )
    ).json()
    r = await client.patch(
        f"/api/v1/admin/users/{sa['id']}", json={"is_break_glass": True}, headers=xsrf(client)
    )
    assert r.status_code == 422
    r = await client.post(
        f"/api/v1/admin/users/{sa['id']}/roles", json={"role_key": "viewer"}, headers=xsrf(client)
    )
    assert r.status_code == 422


async def test_reset_mfa(app: FastAPI, client: httpx.AsyncClient, runtime: Runtime) -> None:
    await run_setup(client, runtime)
    carl = await make_local_user(runtime, "carl", roles=["viewer"])
    async with new_client(app) as c:
        assert (await login(c, carl)).status_code == 200
        r = await client.post(f"/api/v1/admin/users/{carl.id}/reset-mfa", headers=xsrf(client))
        assert r.status_code == 200
        enrol = r.json()
        assert enrol["otpauth_uri"].startswith("otpauth://totp/") and enrol["secret"] != carl.secret
        assert (await c.get("/api/v1/meta/me")).status_code == 401  # sessions revoked
        assert (await login(c, carl)).status_code == 401  # old authenticator no longer works
        carl.secret = enrol["secret"]
        r = await login(c, carl)
        assert r.status_code == 200 and r.json()["totp_enabled"] is True
    ev = (await events_of(runtime, action="mfa_reset"))[-1]
    assert ev.severity == "high" and ev.entity_type == "principal" and ev.entity_id == carl.id


class _Base(AssetraModule):
    id: ClassVar[str] = "base_mod"
    version: ClassVar[str] = "1.0.0"
    name: ClassVar[str] = "Base"
    default_enabled: ClassVar[bool] = False

    def register(self, r: Registry) -> None:
        r.add_permissions({"base_mod.thing:read": "Read things"})


class _Dependant(AssetraModule):
    id: ClassVar[str] = "dep_mod"
    version: ClassVar[str] = "1.0.0"
    name: ClassVar[str] = "Dependant"
    depends_on: ClassVar[list[str]] = ["core>=1.0", "base_mod>=1.0"]

    def register(self, r: Registry) -> None:
        r.ui({"menu": [{"label": "Dep", "route": "/dep", "icon": "box"}]})


@pytest.fixture
async def modules_app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings, ModuleManager([_Base(), _Dependant()]))
    async with application.router.lifespan_context(application):
        yield application


async def test_module_enable_disable_with_dependencies(modules_app: FastAPI) -> None:
    rt: Runtime = modules_app.state.runtime
    async with new_client(modules_app) as client:
        await run_setup(client, rt)
        items = {m["id"]: m for m in (await client.get("/api/v1/admin/modules")).json()["items"]}
        assert items["dep_mod"]["enabled"] is False and items["dep_mod"]["missing"] == ["base_mod>=1.0"]

        r = await client.post("/api/v1/admin/modules/dep_mod/enable", headers=xsrf(client))
        assert r.status_code == 409 and r.json()["missing"] == ["base_mod>=1.0"]
        r = await client.post("/api/v1/admin/modules/base_mod/enable", headers=xsrf(client))
        assert r.status_code == 200 and r.json()["enabled"] is True
        r = await client.post("/api/v1/admin/modules/dep_mod/enable", headers=xsrf(client))
        assert r.status_code == 200 and r.json()["missing"] == []
        assert "base_mod.thing:read" in {
            p["key"] for p in (await client.get("/api/v1/meta/permissions")).json()["items"]
        }
        r = await client.post("/api/v1/admin/modules/base_mod/disable", headers=xsrf(client))
        assert r.status_code == 409 and r.json()["dependants"] == ["dep_mod"]
        assert (
            await client.post("/api/v1/admin/modules/dep_mod/disable", headers=xsrf(client))
        ).status_code == 200
        assert (
            await client.post("/api/v1/admin/modules/nope/enable", headers=xsrf(client))
        ).status_code == 404
        modules = (await client.get("/api/v1/meta/modules")).json()["items"]
        assert {m["id"]: m["enabled"] for m in modules} == {"base_mod": True, "dep_mod": False}
    actions = [(e.entity_id, e.action) for e in await events_of(rt, entity_type="module")]
    assert actions == [("base_mod", "enabled"), ("dep_mod", "enabled"), ("dep_mod", "disabled")]


async def test_audit_list_verify_export_and_tamper_detection(
    client: httpx.AsyncClient, runtime: Runtime
) -> None:
    admin = await run_setup(client, runtime)
    await client.post(
        "/api/v1/admin/roles",
        json={"key": "formula", "name": '=HYPERLINK("http://x")', "permissions": ["assets:read"]},
        headers=xsrf(client),
    )
    page = (await client.get("/api/v1/admin/audit", params={"limit": 2})).json()
    assert len(page["items"]) == 2 and page["total"] >= 5 and page["next_cursor"]
    assert page["items"][0]["id"] > page["items"][1]["id"]
    rest = (
        await client.get("/api/v1/admin/audit", params={"limit": 500, "cursor": page["next_cursor"]})
    ).json()
    assert rest["next_cursor"] is None and rest["items"][0]["id"] < page["items"][1]["id"]
    high = (await client.get("/api/v1/admin/audit", params={"severity": "high"})).json()["items"]
    assert high and all(e["severity"] == "high" for e in high)
    mine = (
        await client.get("/api/v1/admin/audit", params={"actor_id": admin.id, "entity_type": "role"})
    ).json()
    assert [e["entity_id"] for e in mine["items"]] == ["formula"]
    assert (
        await client.get("/api/v1/admin/audit", params={"from": "2026-01-01T00:00:00"})
    ).status_code == 422

    verified = (await client.get("/api/v1/admin/audit/verify")).json()
    async for s in runtime.db.session():
        newest = (await s.scalars(select(ChangeEvent).order_by(ChangeEvent.id.desc()).limit(1))).one()
        total = await s.scalar(select(func.count()).select_from(ChangeEvent))
    assert verified["ok"] is True and verified["checked"] == total
    assert (verified["last_id"], verified["last_hash"]) == (newest.id, newest.hash)

    r = await client.get("/api/v1/admin/audit/export", params={"format": "json"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    exported = json.loads(r.text)
    assert [e["id"] for e in exported] == sorted(e["id"] for e in exported)
    async for s in runtime.db.write_session():
        await history.record(
            s, AuthContext.system(source="api", name="=2+3"), entity_type="test", action="noted"
        )
        await s.commit()
    r = await client.get("/api/v1/admin/audit/export", params={"format": "csv"})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    role_row = next(row for row in rows if row["entity_type"] == "role")
    assert json.loads(role_row["diff"])["name"].startswith("=HYPERLINK")
    assert next(row for row in rows if row["entity_type"] == "test")["actor_name"] == "'=2+3"
    assert await events_of(runtime, entity_type="audit", action="exported")

    # tampering with any row is detected at that row
    async for s in runtime.db.write_session():
        victim = (await s.scalars(select(ChangeEvent).order_by(ChangeEvent.id).offset(2).limit(1))).one()
        await s.execute(
            update(ChangeEvent).where(ChangeEvent.id == victim.id).values(actor_name="someone else")
        )
        await s.commit()
    result = (await client.get("/api/v1/admin/audit/verify")).json()
    async for s in runtime.db.session():
        before = (await s.scalars(select(ChangeEvent).order_by(ChangeEvent.id).offset(1).limit(1))).one()
    assert {k: result[k] for k in ("ok", "checked", "first_bad_id", "last_id", "last_hash")} == {
        "ok": False,
        "checked": 2,
        "first_bad_id": victim.id,
        "last_id": before.id,
        "last_hash": before.hash,
    }
    assert "hash" in result["problem"] and result["last_at"]


def test_formula_cells_are_escaped() -> None:
    from assetra.api.routers.admin import csv_safe

    assert csv_safe("=1+1") == "'=1+1"
    assert csv_safe("@SUM(A1)") == "'@SUM(A1)"
    assert csv_safe("-2") == "'-2"
    assert csv_safe("plain") == "plain"
    assert csv_safe(None) == ""


async def test_admin_creation_is_idempotent(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await run_setup(client, runtime)
    headers = {**xsrf(client), "Idempotency-Key": "role-1"}
    body = {"key": "ops", "name": "Ops", "permissions": ["assets:read"]}
    first = await client.post("/api/v1/admin/roles", json=body, headers=headers)
    again = await client.post("/api/v1/admin/roles", json=body, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json() and again.headers["Idempotent-Replayed"] == "true"
    r = await client.post("/api/v1/admin/roles", json={**body, "name": "Other"}, headers=headers)
    assert r.status_code == 409
    assert len(await events_of(runtime, entity_type="role", action="created")) == 1
