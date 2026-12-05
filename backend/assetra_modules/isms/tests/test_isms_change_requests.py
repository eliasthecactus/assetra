"""Four-eyes approval for crown jewels, custom primary types and the unclassified primary list."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from assetra.api.deps import get_auth
from assetra.core import events
from assetra.core.db import utcnow, uuid7
from assetra.core.models import Principal
from assetra.core.rbac import AuthContext, Grant, Scope
from assetra.core.runtime import Runtime

API = "/api/v1"
ISMS = ("assets:read", "assets:write", "history:read", "isms:read", "isms:write", "isms:approve")


def use(app: FastAPI, ctx: AuthContext) -> None:
    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


async def principal(rt: Runtime, name: str) -> AuthContext:
    pid = uuid7()
    async with rt.db.sessionmaker() as s:
        s.add(
            Principal(
                id=pid, kind="user", idp="local", display_name=name, created_at=utcnow(), updated_at=utcnow()
            )
        )
        await s.commit()
    return AuthContext(
        principal_id=pid, display_name=name, kind="user", source="ui", grants=[Grant(frozenset(ISMS))]
    )


def cia(c: int | None, i: int | None, a: int | None) -> dict[str, int | None]:
    return {"confidentiality": c, "integrity": i, "availability": a}


async def make(client: httpx.AsyncClient, type_key: str, name: str) -> str:
    r = await client.post(f"{API}/assets", json={"type_key": type_key, "name": name})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


async def put(client: httpx.AsyncClient, asset_id: str, **body: Any) -> httpx.Response:
    return await client.put(f"{API}/isms/assets/{asset_id}/protection", json=body)


async def protection(client: httpx.AsyncClient, asset_id: str) -> dict[str, Any]:
    r = await client.get(f"{API}/isms/assets/{asset_id}/protection")
    assert r.status_code == 200, r.text
    return dict(r.json())


async def action(client: httpx.AsyncClient, request_id: str, verb: str, **body: Any) -> httpx.Response:
    return await client.post(f"{API}/isms/change-requests/{request_id}/{verb}", json=body)


async def history(client: httpx.AsyncClient, asset_id: str) -> list[dict[str, Any]]:
    r = await client.get(f"{API}/assets/{asset_id}/history", params={"limit": 500})
    assert r.status_code == 200, r.text
    return list(r.json()["items"])


@pytest.fixture
async def people(app: FastAPI, runtime: Runtime) -> tuple[AuthContext, AuthContext]:
    return await principal(runtime, "Alice"), await principal(runtime, "Bob")


@pytest.fixture
async def jewel(
    app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext, people: tuple[AuthContext, AuthContext]
) -> str:
    """A business process rated (4, 3, 2), created by an admin."""
    use(app, admin_ctx)
    proc = await make(client, "business_process", "Treasury")
    assert (await put(client, proc, confidentiality=4, integrity=3, availability=2)).status_code == 200
    return proc


async def test_requester_cannot_approve_second_person_can(
    app: FastAPI, client: httpx.AsyncClient, jewel: str, people: tuple[AuthContext, AuthContext]
) -> None:
    alice, bob = people
    seen: list[events.DomainEvent] = []

    async def collect(ev: events.DomainEvent) -> None:
        seen.append(ev)

    events.bus.subscribe("isms.*", collect)
    try:
        use(app, alice)
        r = await put(
            client, jewel, confidentiality=2, integrity=3, availability=2, comment="not that secret"
        )
        assert r.status_code == 202, r.text
        req = r.json()
        assert req["status"] == "pending" and req["asset_id"] == jewel and req["asset_name"] == "Treasury"
        assert req["requested"] == {**cia(2, 3, 2), "override": False, "justification": None}
        assert req["before"] == cia(4, 3, 2) and req["after"] == cia(2, 3, 2)
        assert req["lowered"] == ["confidentiality"] and req["comment"] == "not that secret"
        assert req["requested_by"] == alice.principal_id and req["requested_by_name"] == "Alice"
        assert req["decided_by"] is None and req["decided_at"] is None

        prot = await protection(client, jewel)
        assert prot["effective"] == cia(4, 3, 2)  # not applied
        assert prot["pending_request"]["id"] == req["id"]

        r = await action(client, req["id"], "approve")
        assert r.status_code == 403
        body = r.json()
        assert body["type"].endswith("/forbidden") and "separation of duties" in body["detail"]
        assert (await protection(client, jewel))["effective"] == cia(4, 3, 2)

        use(app, bob)
        r = await action(client, req["id"], "approve", comment="agreed")
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["status"] == "approved" and done["decided_by"] == bob.principal_id
        assert done["decided_by_name"] == "Bob" and done["decision_comment"] == "agreed"
        assert done["decided_at"] is not None
        prot = await protection(client, jewel)
        assert prot["effective"] == cia(2, 3, 2) and prot["pending_request"] is None
        assert prot["updated_by"] == bob.principal_id

        assert (await action(client, req["id"], "approve")).status_code == 409  # no longer pending

        events_ = [e for e in await history(client, jewel) if e["entity_type"] == "isms_change_request"]
        assert [(e["action"], e["severity"], e["actor_name"]) for e in events_] == [
            ("approved", "high", "Bob"),
            ("requested", "info", "Alice"),
        ]
        assert events_[0]["entity_id"] == req["id"] and events_[0]["reason"] == "agreed"
        assert events_[0]["diff"]["status"] == {"old": "pending", "new": "approved"}
        assert events_[1]["diff"]["after"] == cia(2, 3, 2) and events_[1]["reason"] == "not that secret"
        updated = next(e for e in await history(client, jewel) if e["entity_type"] == "isms_protection")
        assert updated["actor_name"] == "Bob" and updated["severity"] == "high"
        assert updated["diff"]["confidentiality"] == {"old": 4, "new": 2}
    finally:
        events.bus.unsubscribe(collect)
    assert [e.name for e in seen] == [
        "isms.change_request.created",
        "isms.protection.updated",
        "isms.change_request.approved",
    ]


async def test_service_accounts_cannot_decide_change_requests(
    app: FastAPI,
    client: httpx.AsyncClient,
    runtime: Runtime,
    jewel: str,
    people: tuple[AuthContext, AuthContext],
) -> None:
    """No owner is recorded for service accounts, so a requester could approve through one: refused."""
    alice, bob = people
    use(app, alice)
    req = (await put(client, jewel, confidentiality=2, integrity=3, availability=2)).json()
    bot_id = uuid7()
    async with runtime.db.sessionmaker() as s:
        s.add(Principal(id=bot_id, kind="service", idp="local", display_name="Bot"))
        await s.commit()
    bot = AuthContext(
        principal_id=bot_id, display_name="Bot", kind="service", source="api", grants=[Grant(frozenset(ISMS))]
    )
    use(app, bot)
    for verb, body in (("approve", {}), ("reject", {"comment": "no"})):
        r = await action(client, req["id"], verb, **body)
        assert r.status_code == 403, r.text
        assert "human user" in r.json()["detail"] and r.json()["missing"] == []
    assert (await protection(client, jewel))["effective"] == cia(4, 3, 2)
    use(app, bob)
    r = await action(client, req["id"], "approve")
    assert r.status_code == 200, r.text
    assert (await protection(client, jewel))["effective"] == cia(2, 3, 2)


async def test_reject_and_withdraw(
    app: FastAPI, client: httpx.AsyncClient, jewel: str, people: tuple[AuthContext, AuthContext]
) -> None:
    alice, bob = people
    use(app, alice)
    first = (await put(client, jewel, confidentiality=None, integrity=3, availability=2)).json()
    assert first["lowered"] == ["confidentiality"] and first["after"] == cia(None, 3, 2)
    # only one pending request per asset
    r = await put(client, jewel, confidentiality=3, integrity=3, availability=2)
    assert r.status_code == 409

    assert (await action(client, first["id"], "reject", comment="mine")).status_code == 403
    use(app, bob)
    assert (await action(client, first["id"], "reject")).status_code == 422
    assert (await action(client, first["id"], "reject", comment="   ")).status_code == 422
    assert (await action(client, first["id"], "withdraw")).status_code == 403  # not the requester
    r = await action(client, first["id"], "reject", comment="still very high")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "rejected" and r.json()["decision_comment"] == "still very high"
    assert (await protection(client, jewel))["effective"] == cia(4, 3, 2)

    use(app, alice)
    second = (await put(client, jewel, confidentiality=1, integrity=3, availability=2)).json()
    assert second["status"] == "pending"
    r = await action(client, second["id"], "withdraw", comment="wrong asset")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "withdrawn" and r.json()["decided_by"] == alice.principal_id
    assert (await action(client, second["id"], "withdraw")).status_code == 409
    use(app, bob)
    assert (await action(client, second["id"], "approve")).status_code == 409

    hist = [e for e in await history(client, jewel) if e["entity_type"] == "isms_change_request"]
    assert [(e["action"], e["severity"]) for e in hist] == [
        ("withdrawn", "info"),
        ("requested", "info"),
        ("rejected", "high"),
        ("requested", "info"),
    ]

    r = await client.get(f"{API}/isms/change-requests", params={"asset_id": jewel})
    assert r.status_code == 200 and r.json()["total"] == 2
    assert [i["id"] for i in r.json()["items"]] == [second["id"], first["id"]]  # newest first
    r = await client.get(f"{API}/isms/change-requests", params={"status": "rejected"})
    assert [i["id"] for i in r.json()["items"]] == [first["id"]]
    r = await client.get(f"{API}/isms/change-requests", params={"limit": 1})
    page = r.json()
    assert len(page["items"]) == 1 and page["next_cursor"] and page["total"] == 2
    r = await client.get(f"{API}/isms/change-requests", params={"limit": 1, "cursor": page["next_cursor"]})
    assert [i["id"] for i in r.json()["items"]] == [first["id"]] and r.json()["next_cursor"] is None
    assert (await client.get(f"{API}/isms/change-requests", params={"status": "nope"})).status_code == 422
    r = await client.get(f"{API}/isms/change-requests/{first['id']}")
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert (await client.get(f"{API}/isms/change-requests/{uuid7()}")).status_code == 404


async def test_stale_request_is_not_applied(
    app: FastAPI, client: httpx.AsyncClient, jewel: str, people: tuple[AuthContext, AuthContext]
) -> None:
    alice, bob = people
    use(app, alice)
    req = (await put(client, jewel, confidentiality=2, integrity=3, availability=2)).json()
    # a direct change (raising availability) is still possible while the request is pending ...
    r = await put(client, jewel, confidentiality=4, integrity=3, availability=3)
    assert r.status_code == 200 and r.json()["pending_request"]["id"] == req["id"]
    use(app, bob)
    r = await action(client, req["id"], "approve")
    assert r.status_code == 409 and "changed since" in r.json()["detail"]
    assert (await protection(client, jewel))["effective"] == cia(4, 3, 3)
    assert (await action(client, req["id"], "reject", comment="stale")).status_code == 200

    # ... and so is editing the asset itself (version)
    use(app, alice)
    req = (await put(client, jewel, confidentiality=2, integrity=3, availability=3)).json()
    asset = (await client.get(f"{API}/assets/{jewel}")).json()
    r = await client.patch(
        f"{API}/assets/{jewel}", json={"name": "Treasury ops"}, headers={"If-Match": str(asset["version"])}
    )
    assert r.status_code == 200, r.text
    use(app, bob)
    assert (await action(client, req["id"], "approve")).status_code == 409
    assert (await protection(client, jewel))["effective"] == cia(4, 3, 3)


async def test_direct_changes_still_apply(
    app: FastAPI, client: httpx.AsyncClient, jewel: str, people: tuple[AuthContext, AuthContext]
) -> None:
    alice, _ = people
    use(app, alice)
    # raising or keeping values of a crown jewel applies directly
    r = await put(client, jewel, confidentiality=4, integrity=4, availability=2)
    assert r.status_code == 200 and r.json()["effective"] == cia(4, 4, 2)
    # lowering a non-crown-jewel applies directly
    other = await make(client, "business_process", "Canteen")
    assert (await put(client, other, confidentiality=3, integrity=3, availability=3)).status_code == 200
    r = await put(client, other, confidentiality=1, integrity=None, availability=3)
    assert r.status_code == 200 and r.json()["effective"] == cia(1, None, 3)
    assert r.json()["pending_request"] is None
    r = await client.get(f"{API}/isms/change-requests")
    assert r.json()["total"] == 0


async def test_inherited_crown_jewel_override_needs_approval(
    app: FastAPI, client: httpx.AsyncClient, jewel: str, people: tuple[AuthContext, AuthContext]
) -> None:
    alice, bob = people
    use(app, alice)
    app_id = await make(client, "application", "Ledger")
    r = await client.post(f"{API}/assets/{jewel}/relations", json={"type_key": "uses", "target_id": app_id})
    assert r.status_code == 201, r.text
    assert (await protection(client, app_id))["effective"] == cia(4, 3, 2)
    assert (await put(client, app_id, confidentiality=2, override=True)).status_code == 422  # still validated
    r = await put(client, app_id, confidentiality=2, override=True, justification="only a cache")
    assert r.status_code == 202, r.text
    assert r.json()["requested"] == {**cia(2, None, None), "override": True, "justification": "only a cache"}
    use(app, bob)
    assert (await action(client, r.json()["id"], "approve")).status_code == 200
    prot = await protection(client, app_id)
    assert prot["override"] is True and prot["effective"] == cia(2, 3, 2)


async def test_permissions_and_scopes(
    app: FastAPI,
    client: httpx.AsyncClient,
    runtime: Runtime,
    jewel: str,
    people: tuple[AuthContext, AuthContext],
) -> None:
    alice, _ = people
    use(app, alice)
    req = (await put(client, jewel, confidentiality=2, integrity=3, availability=2)).json()
    carol = await principal(runtime, "Carol")
    carol.grants = [Grant(frozenset({"assets:read", "isms:read", "isms:write"}))]
    use(app, carol)
    r = await action(client, req["id"], "approve")
    assert r.status_code == 403 and r.json()["missing"] == ["isms:approve"]
    assert (await action(client, req["id"], "reject", comment="x")).status_code == 403
    # approver whose scopes do not cover the asset: request invisible
    dave = await principal(runtime, "Dave")
    dave.grants = [Grant(frozenset(ISMS), scope=Scope(types=("laptop",)))]
    use(app, dave)
    assert (await action(client, req["id"], "approve")).status_code == 404
    assert (await client.get(f"{API}/isms/change-requests")).json()["total"] == 0
    # approve covered only for reading, not within the isms:approve scope
    erin = await principal(runtime, "Erin")
    erin.grants = [
        Grant(frozenset({"assets:read", "isms:read"})),
        Grant(frozenset({"isms:approve"}), scope=Scope(types=("laptop",))),
    ]
    use(app, erin)
    r = await action(client, req["id"], "approve")
    assert r.status_code == 403 and r.json()["missing"] == ["isms:approve"]


async def test_custom_primary_type_and_unclassified_list(
    app: FastAPI, client: httpx.AsyncClient, admin_ctx: AuthContext
) -> None:
    use(app, admin_ctx)
    r = await client.post(
        f"{API}/types",
        json={
            "key": "contract_record",
            "name": "Contract record",
            "parent_key": "primary_asset",
            "fields": {},
        },
    )
    assert r.status_code == 201, r.text
    custom = await make(client, "contract_record", "Supplier contracts")
    rated = await make(client, "information_asset", "rated")
    names = ["beta", "Alpha", "gamma"]
    ids = {n: await make(client, "business_process", n) for n in names}
    await make(client, "laptop", "not primary")
    assert (await put(client, rated, confidentiality=2)).status_code == 200
    # rows without any value count as unclassified
    assert (await put(client, ids["gamma"])).status_code == 200

    prot = await protection(client, custom)
    assert prot["is_primary"] is True
    r = await put(client, custom, confidentiality=3)
    assert r.status_code == 200 and r.json()["manual"] == cia(3, None, None)  # rated directly, no override
    assert (await put(client, custom)).status_code == 200

    overview = (await client.get(f"{API}/isms/overview")).json()
    assert overview["unclassified_primary"] == 4

    r = await client.get(f"{API}/isms/unclassified-primary", params={"limit": 3})
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["total"] == 4
    assert [i["name"] for i in page["items"]] == ["Alpha", "beta", "gamma"]
    assert page["items"][0] == {"id": ids["Alpha"], "name": "Alpha", "type_key": "business_process"}
    r = await client.get(
        f"{API}/isms/unclassified-primary", params={"limit": 3, "cursor": page["next_cursor"]}
    )
    rest = r.json()
    assert rest["items"] == [{"id": custom, "name": "Supplier contracts", "type_key": "contract_record"}]
    assert rest["next_cursor"] is None
    assert (await client.get(f"{API}/isms/unclassified-primary", params={"cursor": "x"})).status_code == 422


async def test_module_wildcard_grants_isms(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, people: tuple[AuthContext, AuthContext]
) -> None:
    ctx, _ = people
    ctx.grants = [Grant(frozenset({"assets:read", "isms.*"}))]
    use(app, ctx)
    assert ctx.has("isms:read") and ctx.has("isms:write") and ctx.has("isms:approve")
    assert (await client.get(f"{API}/isms/scale")).status_code == 200
    assert (await client.get(f"{API}/isms/overview")).status_code == 200
    use(app, AuthContext.system(source="api"))
    r = await client.post(
        f"{API}/admin/roles", json={"key": "isms_all", "name": "ISMS all", "permissions": ["isms.*"]}
    )
    assert r.status_code == 201, r.text


async def test_service_accounts_cannot_file_change_requests(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, jewel: str
) -> None:
    """Otherwise a person could file through a service account token and approve the request themselves."""
    bot_id = uuid7()
    async with runtime.db.sessionmaker() as s:
        s.add(Principal(id=bot_id, kind="service", idp="local", display_name="Bot"))
        await s.commit()
    bot = AuthContext(
        principal_id=bot_id, display_name="Bot", kind="service", source="api", grants=[Grant(frozenset(ISMS))]
    )
    use(app, bot)
    r = await put(client, jewel, confidentiality=2, integrity=3, availability=2)
    assert r.status_code == 403, r.text
    assert "human user" in r.json()["detail"] and r.json()["missing"] == []
    assert (await protection(client, jewel))["effective"] == cia(4, 3, 2)
    # raising stays possible for automation
    r = await put(client, jewel, confidentiality=4, integrity=4, availability=2)
    assert r.status_code == 200, r.text
