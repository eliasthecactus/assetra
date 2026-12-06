"""Connectors in assetra.yaml (create, update, no-op, export placeholders) and the jobs/connectors CLI."""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path

import httpx
import pytest
from assetkit import API, install_types, use
from connkit import ADMIN, make_instance
from fakekind import FEED, FakeKind, obj
from pydantic import SecretStr
from sqlalchemy import select

from assetra.api.app import create_app
from assetra.cli.main import main
from assetra.cli.main import runtime as cli_runtime
from assetra.config import Settings
from assetra.config_as_code import apply_config, export_config, parse_config
from assetra.core.connectors import instances
from assetra.core.models import ChangeEvent, ConnectorInstance
from assetra.core.modules import ModuleManager
from assetra.core.runtime import Runtime

DOC = """
version: 1
connectors:
  - id: lab
    kind: fake
    name: Lab
    schedule: "0 4 * * *"
    timezone: Europe/Zurich
    config:
      label: from-yaml
      hosts: [a.example.internal]
    secrets:
      token: ${LAB_TOKEN}
"""


async def history_count(rt: Runtime) -> int:
    async with rt.db.sessionmaker() as s:
        return len(
            (await s.scalars(select(ChangeEvent.id).where(ChangeEvent.entity_type == "connector"))).all()
        )


async def test_config_as_code_create_update_noop_and_export(
    api: httpx.AsyncClient, runtime: Runtime, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LAB_TOKEN", "t0ken")
    first = await apply_config(runtime, parse_config(textwrap.dedent(DOC)))
    assert [(c.section, c.key, c.action) for c in first.changes] == [("connectors", "lab", "created")]
    r = await api.get(f"{API}/connectors/lab")
    inst = r.json()
    assert inst["config"]["label"] == "from-yaml" and inst["secrets_set"] == ["token"]
    assert inst["schedule"] == "0 4 * * *" and inst["timezone"] == "Europe/Zurich"
    before = await history_count(runtime)
    second = await apply_config(runtime, parse_config(textwrap.dedent(DOC)))
    assert second.changes == [] and await history_count(runtime) == before
    monkeypatch.setenv("LAB_TOKEN", "rotated")
    third = await apply_config(runtime, parse_config(textwrap.dedent(DOC.replace("from-yaml", "changed"))))
    assert [(c.key, c.action) for c in third.changes] == [("lab", "updated")]
    async with runtime.db.sessionmaker() as s:
        row = await s.get(ConnectorInstance, "lab")
        assert row is not None
        assert instances.load_secrets(runtime, row) == {"token": "rotated"}
        assert row.config["label"] == "changed"
    assert third.managed["connectors"] == ["lab"]  # GET /admin/config-status managed.connectors

    doc, warnings = await export_config(runtime)
    assert warnings == []
    (entry,) = doc["connectors"]
    assert entry["secrets"] == {"token": "${CONNECTOR_LAB_TOKEN}"}
    assert entry["config"]["label"] == "changed" and entry["kind"] == "fake"

    bad = DOC.replace("label: from-yaml", "label: 7\n      unknown: 1")
    with pytest.raises(Exception) as exc:
        await apply_config(runtime, parse_config(textwrap.dedent(bad)))
    assert "config" in str(exc.value)


def test_cli_commands(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``assetra connectors ...`` and ``assetra jobs ...`` against a prepared database."""
    original = ModuleManager.discover

    def discover() -> ModuleManager:
        mm = original()
        for lm in mm.modules.values():
            lm.module.default_enabled = False  # type: ignore[misc]
        mm.kinds["fake"] = ("core", FakeKind)
        return mm

    monkeypatch.setattr(ModuleManager, "discover", staticmethod(discover))

    async def prepare() -> None:
        app = create_app(settings, ModuleManager.discover())
        async with app.router.lifespan_context(app):
            use(app, ADMIN)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
                await install_types(c)
            await make_instance(app.state.runtime, "lab")

    asyncio.run(prepare())
    FEED["lab"] = [obj("a", name="A", serial="1")]

    def cli(*argv: str) -> tuple[int, str, str]:
        capsys.readouterr()
        code = main(list(argv), settings=settings)
        out, err = capsys.readouterr()
        return code, out, err

    code, out, _ = cli("connectors", "list")
    assert code == 0 and "lab" in out and "fake" in out
    code, out, _ = cli("connectors", "test", "lab")
    assert code == 0 and "ok: hello fake" in out
    code, out, err = cli("connectors", "run", "lab", "--dry-run", "--inline")
    assert code == 0 and ": succeeded" in out, err
    assert '"created": 1' in out
    code, out, _ = cli("connectors", "run", "lab", "--inline")
    assert code == 0 and ": succeeded" in out
    code, out, _ = cli("connectors", "run", "lab")
    assert code == 0 and "queued" in out
    code, out, err = cli("connectors", "run", "lab")
    assert code != 0 and "already queued" in err
    code, out, _ = cli("jobs", "list")
    assert code == 0 and "core.retention" in out and "core.connector-run" in out
    code, out, err = cli("jobs", "run", "core.retention", "--inline")
    assert code == 0 and "succeeded" in out, err
    code, out, _ = cli("jobs", "runs", "--job", "core.retention")
    assert code == 0 and "core.retention" in out and "succeeded" in out
    code, out, _ = cli("events", "deliveries")
    assert code == 0 and "EVENT" in out
    if settings.effective_database_url().startswith("sqlite"):  # on PostgreSQL the worker would run forever
        code, _, err = cli("worker")
        assert code != 0 and "PostgreSQL" in err


def test_rotate_key_re_encrypts_connector_secrets(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    original = ModuleManager.discover

    def discover() -> ModuleManager:
        mm = original()
        mm.kinds["fake"] = ("core", FakeKind)
        return mm

    monkeypatch.setattr(ModuleManager, "discover", staticmethod(discover))

    async def prepare() -> None:
        async with cli_runtime(settings) as rt:
            await make_instance(rt, "lab", secrets={"token": "abc"})

    asyncio.run(prepare())
    new_key = "another-secret-key-" + "q" * 30
    key_file = tmp_path / "key"
    key_file.write_text(new_key)
    capsys.readouterr()
    assert main(["rotate-key", "--new-key-file", str(key_file)], settings=settings) == 0
    assert "(1 connector secret sets)" in capsys.readouterr().out
    rotated = settings.model_copy(update={"secret_key": SecretStr(new_key)})

    async def check() -> None:
        async with cli_runtime(rotated) as rt, rt.db.sessionmaker() as s:
            row = await s.get(ConnectorInstance, "lab")
            assert row is not None
            assert instances.load_secrets(rt, row) == {"token": "abc"}

    asyncio.run(check())
