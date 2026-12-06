"""Configuration as code (assetra.yaml): schema, interpolation, apply semantics, startup, status, CLI."""

from __future__ import annotations

import logging
import textwrap
from pathlib import Path
from typing import Any

import httpx
import pytest
from authkit import login, make_local_user, new_client, run_setup
from fastapi import FastAPI
from sqlalchemy import func, select

from assetra.api.app import create_app
from assetra.api.deps import get_auth
from assetra.cli.main import main
from assetra.config import Settings
from assetra.config_as_code import (
    ConfigError,
    LoadedConfig,
    apply_config,
    export_config,
    export_yaml,
    load_config,
    parse_config,
)
from assetra.core.auth import manage
from assetra.core.models import AssetType, AuthSource, ChangeEvent, OrgUnit, RelationType, Role, Tag
from assetra.core.rbac import AuthContext
from assetra.core.runtime import Runtime

SECRET = "s3cr3t-client-value-never-logged"
TENANT = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"

FULL = f"""
version: 1
settings:
  base_url: https://assetra.example.test
  session_idle_minutes: 30
  session_absolute_hours: 8
modules:
  assets_cloud: true
types:
  - key: saas_tenant
    name: SaaS tenant
    parent_key: cloud_resource
    icon: cloud
    fields:
      saas_tenant_id: {{ type: string, label: Tenant ID, required: true, unique: true }}
      plan: {{ type: enum, values: [free, pro, enterprise] }}
    statuses: [planned, active, retired]
  - key: location
    custom_fields:
      badge_reader: {{ type: bool, label: Badge reader }}
relation_types:
  - key: backs_up
    name: backs up
    inverse_name: is backed up by
    from_types: [saas_tenant]
org_units:
  - name: Accounting
    parent: Finance
    kind: team
  - name: Finance
tags:
  - name: pci
    colour: "#dc2626"
  - name: tenant-prod
    scope: saas_tenant
roles:
  - key: isms_editor
    name: ISMS editor
    description: Maintains protection requirements
    permissions: [assets:read, types:read, isms.*]
auth_sources:
  - id: entra
    name: Microsoft Entra ID
    preset: entra
    issuer: https://login.microsoftonline.com/{TENANT}/v2.0
    client_id: 11111111-2222-3333-4444-555555555555
    client_secret: ${{ENTRA_CLIENT_SECRET}}
    role_mapping:
      - claim: groups
        value: 0a1b2c3d-0000-0000-0000-000000000001
        role_key: isms_editor
        scope:
          org_units: [Finance/Accounting]
"""


def act_as(app: FastAPI, ctx: AuthContext) -> None:
    """Every request runs as ``ctx`` (same as ``conftest.act_as``, which cannot be imported here)."""

    async def _ctx() -> AuthContext:
        return ctx

    app.dependency_overrides[get_auth] = _ctx


class _Collect(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(logging.Formatter().format(record))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def logs() -> Any:
    """Every log record (``configure_logging`` replaces the root handlers, so ``caplog`` sees nothing)."""
    handler = _Collect()
    yield handler
    logging.getLogger().removeHandler(handler)


def _attach(handler: logging.Handler) -> None:
    root = logging.getLogger()
    if handler not in root.handlers:
        root.addHandler(handler)
    root.setLevel(logging.DEBUG)


def parse(text: str, tmp_path: Path | None = None) -> LoadedConfig:
    return parse_config(textwrap.dedent(text), base_dir=tmp_path)


def problems(text: str, tmp_path: Path | None = None) -> dict[str, str]:
    with pytest.raises(ConfigError) as info:
        parse(text, tmp_path)
    return dict(info.value.problems)


async def event_count(rt: Runtime) -> int:
    async with rt.db.sessionmaker() as s:
        return int(await s.scalar(select(func.count()).select_from(ChangeEvent)) or 0)


async def events_since(rt: Runtime, after: int) -> list[ChangeEvent]:
    async with rt.db.sessionmaker() as s:
        rows = await s.scalars(select(ChangeEvent).where(ChangeEvent.id > after).order_by(ChangeEvent.id))
        return list(rows.all())


async def last_event_id(rt: Runtime) -> int:
    async with rt.db.sessionmaker() as s:
        return int(await s.scalar(select(func.max(ChangeEvent.id))) or 0)


# ---------------------------------------------------------------------------
# Schema and interpolation (no database)
# ---------------------------------------------------------------------------


def test_schema_errors_name_the_yaml_path() -> None:
    found = problems(
        """
        version: 1
        colour_scheme: dark
        settings:
          session_idle_minutes: lots
          base_urll: https://x.test
        modules:
          isms: maybe
        auth_sources:
          - id: corp
            name: Corp
            issuer: not-a-url
            role_mapping:
              - {claim: groups, value: a, role_key: viewer, scope: {typez: [laptop]}}
          - name: no id
          - id: corp
        roles:
          - key: Bad-Key
            permissions: assets:read
        org_units:
          - name: A/B
          - name: X
            colour: red
        tags:
          - name: pci
          - name: PCI
            colour: red
        types:
          - key: thing
            fields: {Serial: {type: string}}
            parent: device
        """
    )
    assert found["colour_scheme"].startswith("Extra inputs")
    assert "modules.isms" in found
    found = problems(
        """
        version: 1
        settings:
          session_idle_minutes: lots
          base_urll: https://x.test
        auth_sources:
          - id: corp
            name: Corp
            issuer: not-a-url
            role_mapping:
              - {claim: groups, value: a, role_key: viewer, scope: {typez: [laptop]}}
          - name: no id
          - id: corp
        roles:
          - key: Bad-Key
            permissions: assets:read
        org_units:
          - name: A/B
          - name: X
            colour: red
        tags:
          - name: pci
          - name: PCI
            colour: red
        types:
          - key: thing
            fields: {Serial: {type: string}}
            parent: device
        """
    )
    assert "valid integer" in found["settings.session_idle_minutes"]
    assert found["settings.base_urll"].startswith("unknown key")
    assert "http(s) URL" in found["auth_sources[0].issuer"]
    assert found["auth_sources[0].role_mapping[0].scope.typez"].startswith("unknown key (allowed: types,")
    assert found["auth_sources[1].id"].startswith("required")
    assert found["auth_sources[2]"].startswith("duplicate of auth_sources[0]")
    assert "lowercase key" in found["roles[0].key"]
    assert "valid list" in found["roles[0].permissions"]
    assert "must not contain '/'" in found["org_units[0].name"]
    assert "Extra inputs" in found["org_units[1].colour"]
    assert found["tags[1]"].startswith("duplicate of tags[0]")
    assert "string_pattern" not in found["tags[1]"]
    assert "Serial" in found["types[0].fields"]
    assert found["types[0].parent"].startswith("unknown key")


def test_document_level_errors() -> None:
    assert "version" in problems("settings: {}\n")
    assert "Input should be 1" in problems("version: 2\n")["version"]
    assert problems("") == {"": "the file is empty"}
    assert "must contain a mapping" in problems("- a\n- b\n")[""]
    with pytest.raises(ConfigError) as info:
        parse("version: 1\nauth_sources:\n  - id: corp\n    client_secret: hunter2-inline\n   bad: [\n")
    message = str(info.value)
    assert "YAML syntax error at line" in message and "hunter2" not in message


def test_interpolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ASSETRA_T_IDLE", "45")
    monkeypatch.setenv("ASSETRA_T_NAME", "Ops ${ASSETRA_T_IDLE}\nkey: injected")
    (tmp_path / "secret.txt").write_text("from-file\n\n")
    (tmp_path / "plain.txt").write_text("no-newline")
    cfg = parse(
        """
        version: 1
        settings:
          session_idle_minutes: ${ASSETRA_T_IDLE}
        roles:
          - key: ops
            name: ${ASSETRA_T_NAME}
            description: "costs $5, literal $${NOT_A_VAR} and $$ stays"
          - key: filed
            name: ${file:secret.txt}
            description: x${file:plain.txt}y
        """,
        tmp_path,
    )
    assert cfg.settings == {"session_idle_minutes": 45}
    ops, filed = cfg.roles
    # values are inserted as strings after parsing: no re-interpolation, no YAML injection
    assert ops.data["name"] == "Ops ${ASSETRA_T_IDLE}\nkey: injected"
    assert ops.data["description"] == "costs $5, literal ${NOT_A_VAR} and $$ stays"
    assert filed.data["name"] == "from-file\n"  # exactly one trailing newline stripped
    assert filed.data["description"] == "xno-newliney"

    monkeypatch.delenv("ASSETRA_T_MISSING", raising=False)
    found = problems(
        """
        version: 1
        roles:
          - key: a
            name: ${ASSETRA_T_MISSING}
            description: ${file:nope.txt}
          - key: b
            name: ${not valid}
            description: "${unterminated"
        """,
        tmp_path,
    )
    assert found["roles[0].name"] == "environment variable ASSETRA_T_MISSING is not set"
    assert "nope.txt" in found["roles[0].description"] and "cannot be read" in found["roles[0].description"]
    assert found["roles[1].name"].startswith("invalid reference")
    assert found["roles[1].description"].startswith("unterminated")


def test_load_config_reads_files(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(tmp_path / "missing.yaml")
    assert "cannot read the file" in str(info.value) and "missing.yaml" in str(info.value)
    path = tmp_path / "assetra.yaml"
    path.write_bytes(b"version: 1\n\xff\xfe")
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        load_config(path)
    path.write_text("version: 1\ntags: [{name: a}]\n")
    cfg = load_config(path)
    assert cfg.source == str(path) and len(cfg.sha256) == 64
    assert cfg.managed()["tags"] == ["a"]


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


async def test_each_section_creates_then_updates(
    app: FastAPI, client: httpx.AsyncClient, runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET)
    assert not runtime.modules.is_enabled("assets_cloud")
    before = await last_event_id(runtime)
    result = await apply_config(runtime, parse(FULL))
    created = {(c.section, c.key, c.action) for c in result.changes}
    assert created == {
        ("settings", "settings", "updated"),
        ("modules", "assets_cloud", "enabled"),
        ("types", "saas_tenant", "created"),
        ("types", "location", "updated"),
        ("relation_types", "backs_up", "created"),
        ("org_units", "Finance", "created"),
        ("org_units", "Finance/Accounting", "created"),
        ("tags", "pci", "created"),
        ("tags", "tenant-prod", "created"),
        ("roles", "isms_editor", "created"),
        ("auth_sources", "entra", "created"),
    }
    assert runtime.modules.is_enabled("assets_cloud")
    events = await events_since(runtime, before)
    assert {e.actor_name for e in events} == {"assetra.yaml"}
    assert {e.source for e in events} == {"config"}
    assert {(e.entity_type, e.action) for e in events} >= {
        ("setting", "updated"),
        ("module", "enabled"),
        ("asset_type", "created"),
        ("asset_type", "updated"),
        ("relation_type", "created"),
        ("org_unit", "created"),
        ("tag", "created"),
        ("role", "created"),
        ("auth_source", "created"),
    }

    act_as(app, AuthContext.system(source="api", name="test-admin"))
    settings = (await client.get("/api/v1/admin/settings")).json()
    assert settings["base_url"] == "https://assetra.example.test" and settings["session_idle_minutes"] == 30
    saas = (await client.get("/api/v1/types/saas_tenant")).json()
    assert saas["parent_key"] == "cloud_resource" and list(saas["fields"]) == ["saas_tenant_id", "plan"]
    assert saas["statuses"] == ["planned", "active", "retired"]
    assert "badge_reader" in (await client.get("/api/v1/types/location")).json()["custom_fields"]
    units = {u["name"]: u for u in (await client.get("/api/v1/org-units")).json()["items"]}
    assert (
        units["Accounting"]["parent_id"] == units["Finance"]["id"] and units["Accounting"]["kind"] == "team"
    )
    source = (await client.get("/api/v1/admin/auth-sources/entra")).json()
    assert source["has_client_secret"] is True
    assert source["role_mapping"][0]["scope"]["org_units"] == [units["Accounting"]["id"]]
    tags = {t["name"]: t for t in (await client.get("/api/v1/tags")).json()["items"]}
    assert tags["pci"]["colour"] == "#dc2626" and tags["tenant-prod"]["scope"] == "saas_tenant"

    updated = (
        FULL.replace("session_idle_minutes: 30", "session_idle_minutes: 20")
        .replace("name: SaaS tenant", "name: SaaS tenancy")
        .replace("Badge reader", "Badge reader installed")
        .replace("inverse_name: is backed up by", "inverse_name: is saved by")
        .replace("    kind: team", "    kind: cost_centre")
        .replace('colour: "#dc2626"', 'colour: "#16a34a"')
        .replace("description: Maintains protection requirements", "description: Edits protection")
        .replace("name: Microsoft Entra ID", "name: Entra")
    )
    before = await last_event_id(runtime)
    result = await apply_config(runtime, parse(updated))
    assert {(c.section, c.key, c.action, c.fields) for c in result.changes} == {
        ("settings", "settings", "updated", ("session_idle_minutes",)),
        ("types", "saas_tenant", "updated", ("name",)),
        ("types", "location", "updated", ("custom_fields",)),
        ("relation_types", "backs_up", "updated", ("inverse_name",)),
        ("org_units", "Finance/Accounting", "updated", ("kind",)),
        ("tags", "pci", "updated", ("colour",)),
        ("roles", "isms_editor", "updated", ("description",)),
        ("auth_sources", "entra", "updated", ("name",)),
    }
    assert {e.entity_type for e in await events_since(runtime, before)} == {
        "setting",
        "asset_type",
        "relation_type",
        "org_unit",
        "tag",
        "role",
        "auth_source",
    }

    # fields that are not listed stay as they are; objects not listed are left alone
    async for s in runtime.db.write_session():
        s.add(Tag(name="manual", colour="#000000"))
        await s.commit()
    result = await apply_config(
        runtime, parse("version: 1\ntags: [{name: pci}]\nroles: [{key: isms_editor}]\n")
    )
    assert result.changes == []
    async with runtime.db.sessionmaker() as s:
        tag = await s.scalar(select(Tag).where(Tag.name == "pci"))
        assert tag is not None and tag.colour == "#16a34a"
        assert await s.scalar(select(Tag).where(Tag.name == "manual")) is not None
        role = await s.get(Role, "isms_editor")
        assert role is not None and role.description == "Edits protection"

    # disabling a module through the file
    result = await apply_config(runtime, parse("version: 1\nmodules: {isms: false}\n"))
    assert [(c.key, c.action) for c in result.changes] == [("isms", "disabled")]
    assert not runtime.modules.is_enabled("isms")


async def test_second_apply_changes_nothing(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET)
    cfg = parse(FULL)
    first = await apply_config(runtime, cfg)
    assert first.changes
    count = await event_count(runtime)
    async with runtime.db.sessionmaker() as s:
        sealed = (await s.get(AuthSource, "entra")).secret_enc  # type: ignore[union-attr]
    second = await apply_config(runtime, cfg)
    assert second.changes == []
    assert await event_count(runtime) == count
    async with runtime.db.sessionmaker() as s:
        assert (await s.get(AuthSource, "entra")).secret_enc == sealed  # type: ignore[union-attr]
    # a different secret is an update (audited without the value)
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET + "-rotated")
    third = await apply_config(runtime, parse(FULL))  # interpolation happens when the file is read
    assert [(c.key, c.fields) for c in third.changes] == [("entra", ("client_secret",))]
    [event] = await events_since(runtime, count)
    assert event.diff["client_secret"] == {"old": "***", "new": "*** (changed)"}


async def test_failure_rolls_everything_back(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET)
    bad = FULL.replace(
        "permissions: [assets:read, types:read, isms.*]", "permissions: [assets:read, nope:read]"
    )
    count = await event_count(runtime)
    with pytest.raises(ConfigError) as info:
        await apply_config(runtime, parse(bad))
    assert info.value.problems == [("roles[0].permissions", "unknown permission 'nope:read'")]
    assert await event_count(runtime) == count
    assert not runtime.modules.is_enabled("assets_cloud")
    async with runtime.db.sessionmaker() as s:
        assert await s.get(AssetType, "saas_tenant") is None
        assert await s.get(RelationType, "backs_up") is None
        assert await s.scalar(select(func.count()).select_from(OrgUnit)) == 0
        assert await s.scalar(select(func.count()).select_from(Tag)) == 0
        assert await s.get(AuthSource, "entra") is None
        location = await s.get(AssetType, "location")
        assert location is not None and not location.custom_fields
    # the registry does not keep types from the rolled-back transaction
    from assetra.core.types.registry import get_registry

    async with runtime.db.sessionmaker() as s:
        assert "saas_tenant" not in (await get_registry(s)).types


async def test_service_rules_apply_to_the_file(runtime: Runtime, monkeypatch: pytest.MonkeyPatch) -> None:
    async def error_of(text: str) -> list[tuple[str, str]]:
        with pytest.raises(ConfigError) as info:
            await apply_config(runtime, parse(text))
        return info.value.problems

    domain = "https://login.microsoftonline.com/contoso.onmicrosoft.com/v2.0"
    [(path, message)] = await error_of(
        "version: 1\nauth_sources: [{id: entra, name: E, preset: entra, "
        f"issuer: '{domain}', client_id: x}}]\n"
    )
    assert path == "auth_sources[0].issuer" and "use the directory (tenant) ID, a GUID" in message
    assert await error_of("version: 1\nauth_sources: [{id: corp, name: Corp}]\n") == [
        ("auth_sources[0].issuer", "Field required"),
        ("auth_sources[0].client_id", "Field required"),
    ]
    assert await error_of(
        "version: 1\nauth_sources: [{id: corp, name: C, issuer: 'https://idp.test', client_id: x,"
        " role_mapping: [{claim: g, value: v, role_key: ghost}]}]\n"
    ) == [("auth_sources[0].role_mapping[0].role_key", "unknown role 'ghost'")]
    assert await error_of(
        "version: 1\nauth_sources: [{id: corp, name: C, issuer: 'https://idp.test', client_id: x,"
        " role_mapping: [{claim: g, value: v, role_key: viewer, scope: {org_units: [Nowhere]}}]}]\n"
    ) == [
        (
            "auth_sources[0].role_mapping[0].scope.org_units[0]",
            "unknown org unit 'Nowhere' (use a path declared in org_units or an id)",
        )
    ]
    assert (await error_of("version: 1\nroles: [{key: viewer, name: V}]\n"))[0][0] == "roles[0]"
    assert (await error_of("version: 1\nroles: [{key: fresh}]\n")) == [("roles[0].name", "Field required")]
    assert await error_of("version: 1\nmodules: {core: true, ghost: true}\n") == [
        ("modules.core", "the core is always enabled and cannot be listed"),
        (
            "modules.ghost",
            "unknown module (installed: assets_apps, assets_cloud, assets_it, assets_net, assets_web, "
            "conn_dns, conn_tls, isms)",
        ),
    ]
    assert await error_of("version: 1\ntypes: [{key: location, name: Place}]\n") == [
        ("types[0].name", "not editable on a module type")
    ]
    assert await error_of("version: 1\ntypes: [{key: gadget, name: G, custom_fields: {}}]\n") == [
        ("types[0].custom_fields", "only for module types; a new type defines its fields in 'fields'")
    ]
    assert await error_of("version: 1\ntypes: [{key: gadget, name: G, parent_key: nope}]\n") == [
        ("types[0].parent_key", "unknown type 'nope'")
    ]
    assert await error_of("version: 1\nrelation_types: [{key: runs_on, name: x}]\n") == [
        ("relation_types[0]", "relation types of modules are not editable")
    ]
    assert await error_of("version: 1\norg_units: [{name: Team, parent: Ghost}]\n") == [
        (
            "org_units[0].parent",
            "org unit 'Ghost' does not exist; declare it in org_units or create it first",
        )
    ]
    assert await error_of("version: 1\ntags: [{name: x, scope: ghost}]\n") == [
        ("tags[0].scope", "unknown type 'ghost'")
    ]
    # isms.* is only known while the ISMS module is enabled (permission catalog of enabled modules)
    assert await error_of(
        "version: 1\nmodules: {isms: false}\nroles: [{key: rr, name: R, permissions: ['isms.*']}]\n"
    ) == [("roles[0].permissions", "unknown permission 'isms.*'")]
    assert runtime.modules.is_enabled("isms")
    # local login restricted without a break-glass account: same 409 rule as the API
    [(path, message)] = await error_of("version: 1\nsettings: {local_login: break_glass_only}\n")
    assert path == "settings" and "break-glass" in message


async def test_secret_is_encrypted_and_never_logged(
    app: FastAPI,
    client: httpx.AsyncClient,
    runtime: Runtime,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    logs: _Collect,
) -> None:
    (tmp_path / "secret").write_text(SECRET + "\n")
    _attach(logs)
    text = (
        "version: 1\nauth_sources:\n  - id: corp\n    name: Corp\n    issuer: https://idp.example.test/realms/x\n"
        "    client_id: assetra\n    client_secret: ${file:secret}\n"
    )
    await apply_config(runtime, parse(text, tmp_path))
    async with runtime.db.sessionmaker() as s:
        src = await s.get(AuthSource, "corp")
        assert src is not None and src.secret_enc and SECRET not in src.secret_enc
        assert manage.stored_client_secret(runtime.settings, src) == SECRET
        diffs = [str(e.diff) for e in (await s.scalars(select(ChangeEvent))).all()]
    assert all(SECRET not in d for d in diffs)
    act_as(app, AuthContext.system(source="api", name="test-admin"))
    body = (await client.get("/api/v1/admin/auth-sources/corp")).text
    assert SECRET not in body and '"has_client_secret":true' in body
    # a broken file mentions the path, never the value
    with pytest.raises(ConfigError) as info:
        await apply_config(runtime, parse(text.replace("client_id: assetra", "client_id: ''"), tmp_path))
    assert SECRET not in str(info.value)
    assert logs.lines and SECRET not in logs.text


# ---------------------------------------------------------------------------
# Startup and status
# ---------------------------------------------------------------------------


def _with_file(settings: Settings, path: Path, **extra: Any) -> Settings:
    return settings.model_copy(update={"config_file": path, **extra})


async def test_startup_applies_and_reports_status(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET)
    path = tmp_path / "assetra.yaml"
    path.write_text(FULL)
    application = create_app(_with_file(settings, path))
    async with application.router.lifespan_context(application):
        rt: Runtime = application.state.runtime
        assert rt.modules.is_enabled("assets_cloud")
        act_as(application, AuthContext.system(source="api", name="test-admin"))
        async with new_client(application) as c:
            status = (await c.get("/api/v1/admin/config-status")).json()
        count = await event_count(rt)
    assert status["enabled"] is True and status["error"] is None
    assert status["path"] == str(path) and status["sha256"] == load_config(path).sha256
    assert status["applied_at"].endswith("Z")
    assert status["managed"] == {
        "settings": ["base_url", "session_absolute_hours", "session_idle_minutes"],
        "modules": ["assets_cloud"],
        "auth_sources": ["entra"],
        "roles": ["isms_editor"],
        "org_units": ["Finance", "Finance/Accounting"],
        "tags": ["pci", "tenant-prod"],
        "types": ["location", "saas_tenant"],
        "relation_types": ["backs_up"],
        "connectors": [],
    }
    # restart with the same file: nothing to do, no audit entries
    application = create_app(_with_file(settings, path))
    async with application.router.lifespan_context(application):
        assert await event_count(application.state.runtime) == count


async def test_startup_strict_and_non_strict(settings: Settings, tmp_path: Path, logs: _Collect) -> None:
    path = tmp_path / "assetra.yaml"
    path.write_text("version: 1\nroles: [{key: ops, name: Ops, permissions: [bogus:read]}]\n")
    application = create_app(_with_file(settings, path))
    _attach(logs)
    with pytest.raises(ConfigError, match=r"roles\[0\]\.permissions: unknown permission 'bogus:read'"):
        async with application.router.lifespan_context(application):
            pass
    assert "refuses to start" in logs.text

    application = create_app(_with_file(settings, path, config_strict=False))
    _attach(logs)
    async with application.router.lifespan_context(application):
        act_as(application, AuthContext.system(source="api", name="test-admin"))
        async with new_client(application) as c:
            status = (await c.get("/api/v1/admin/config-status")).json()
            assert (await c.get("/api/v1/admin/roles")).status_code == 200
        async with application.state.runtime.db.sessionmaker() as s:
            assert await s.get(Role, "ops") is None
    assert status["enabled"] is True and status["applied_at"] is None
    assert "unknown permission 'bogus:read'" in status["error"]
    assert status["managed"]["roles"] == []
    assert "starting without applying the file" in logs.text

    # fixed file: applied, error cleared
    path.write_text("version: 1\nroles: [{key: ops, name: Ops, permissions: [assets:read]}]\n")
    application = create_app(_with_file(settings, path, config_strict=False))
    async with application.router.lifespan_context(application):
        act_as(application, AuthContext.system(source="api", name="test-admin"))
        async with new_client(application) as c:
            status = (await c.get("/api/v1/admin/config-status")).json()
    assert status["error"] is None and status["managed"]["roles"] == ["ops"]

    # a missing file also stops a strict start
    application = create_app(_with_file(settings, tmp_path / "missing.yaml"))
    with pytest.raises(ConfigError, match="cannot read the file"):
        async with application.router.lifespan_context(application):
            pass


async def test_config_status_permissions(app: FastAPI, client: httpx.AsyncClient, runtime: Runtime) -> None:
    await run_setup(client, runtime)
    r = await client.get("/api/v1/admin/config-status")
    assert r.status_code == 200
    assert r.json() == {
        "enabled": False,
        "path": None,
        "sha256": None,
        "applied_at": None,
        "error": None,
        "managed": {
            "settings": [],
            "modules": [],
            "auth_sources": [],
            "roles": [],
            "org_units": [],
            "tags": [],
            "types": [],
            "relation_types": [],
            "connectors": [],
        },
    }
    viewer = await make_local_user(runtime, "vic", roles=["viewer"])
    async with new_client(app) as c:
        await login(c, viewer)
        r = await c.get("/api/v1/admin/config-status")
        assert r.status_code == 403
        assert r.json()["missing"] == [
            "admin.auth:manage",
            "admin.roles:manage",
            "admin.modules:manage",
            "admin.users:manage",
            "connectors:manage",
        ]
    async for s in runtime.db.write_session():
        s.add(Role(key="module_admin", name="Modules", description="", permissions=["admin.modules:manage"]))
        await s.commit()
    mod = await make_local_user(runtime, "moe", roles=["module_admin"])
    async with new_client(app) as c:
        await login(c, mod)
        assert (await c.get("/api/v1/admin/config-status")).status_code == 200


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_cli(argv: list[str], settings: Settings, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(argv, settings=settings)
    out, err = capsys.readouterr()
    return code, out, err


def db_events(settings: Settings) -> int:
    import asyncio

    from assetra.core.db import Database

    async def count() -> int:
        db = Database(settings.effective_database_url())
        try:
            async with db.sessionmaker() as s:
                return int(await s.scalar(select(func.count()).select_from(ChangeEvent)) or 0)
        finally:
            await db.dispose()

    return asyncio.run(count())


def test_cli_validate_apply_export_round_trip(
    settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENTRA_CLIENT_SECRET", SECRET)
    path = tmp_path / "assetra.yaml"
    path.write_text(FULL)

    code, _, err = run_cli(["config", "validate"], settings, capsys)
    assert code == 1 and "ASSETRA_CONFIG_FILE is not set" in err
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 1\nroles: [{key: rr, name: R, permissions: [nope:x]}]\n")
    code, _, err = run_cli(["config", "validate", str(bad)], settings, capsys)
    assert code == 1 and "roles[0].permissions: unknown permission 'nope:x'" in err
    code, out, _ = run_cli(["config", "validate", str(path)], settings, capsys)
    assert code == 0 and out.startswith(f"OK: {path} is valid (11 changes pending)")

    baseline = db_events(settings)
    code, out, _ = run_cli(["config", "apply", str(path), "--dry-run"], settings, capsys)
    assert code == 0
    assert "created  roles: isms_editor" in out and "enabled  modules: assets_cloud" in out
    assert "dry run: 11 changes planned, nothing written" in out
    assert db_events(settings) == baseline

    code, out, _ = run_cli(["config", "apply"], _with_file(settings, path), capsys)
    assert code == 0 and f"applied {path}: 11 changes" in out
    after_apply = db_events(settings)
    assert after_apply > baseline
    code, out, _ = run_cli(["config", "apply", str(path)], settings, capsys)
    assert code == 0 and out.strip() == f"applied {path}: no changes"

    # export: no secret, placeholders instead, and applying the export changes nothing
    exported = tmp_path / "export" / "assetra.yaml"
    code, _, err = run_cli(["config", "export", "--out", str(exported)], settings, capsys)
    assert code == 0 and f"wrote {exported}" in err
    text = exported.read_text()
    assert SECRET not in text and "client_secret: ${ENTRA_CLIENT_SECRET}" in text
    assert "Finance/Accounting" in text and "parent: Finance" in text
    code, out, _ = run_cli(["config", "validate", str(exported)], settings, capsys)
    assert code == 0 and "(0 changes pending)" in out, out
    code, out, _ = run_cli(["config", "apply", str(exported)], settings, capsys)
    assert code == 0 and "no changes" in out
    assert db_events(settings) == after_apply
    code, out, _ = run_cli(["config", "export"], settings, capsys)
    assert code == 0 and out.splitlines()[2] == "version: 1"


async def test_export_escapes_and_skips(runtime: Runtime) -> None:
    ctx = AuthContext.system(source="api", name="t")
    from assetra.core import org

    async for s in runtime.db.write_session():
        unit = await org.create_org_unit(s, ctx, name="R&D/Labs")
        await org.create_org_unit(s, ctx, name="Child", parent_id=unit.id)
        await manage.create_role(
            s,
            ctx,
            manage.permission_catalog(runtime.modules),
            key="odd",
            name="Costs ${HOME}",
            permissions=["assets:read"],
        )
        await s.commit()
    doc, warnings = await export_config(runtime)
    assert len(warnings) == 2 and all("skipped" in w for w in warnings)
    assert "org_units" not in doc
    assert doc["roles"] == [
        {"key": "odd", "name": "Costs $${HOME}", "description": "", "permissions": ["assets:read"]}
    ]
    cfg = parse(export_yaml(doc))
    assert cfg.roles[0].data["name"] == "Costs ${HOME}"
    assert (await apply_config(runtime, cfg)).changes == []
