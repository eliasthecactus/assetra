"""``assetra`` CLI: accounts, modules, audit verify, backup/restore, key rotation, OpenAPI, export."""

from __future__ import annotations

import asyncio
import io
import json
import re
import shutil
import tarfile
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update

from assetra.cli.main import main
from assetra.config import Settings
from assetra.core import crypto
from assetra.core.auth import oidc, totp
from assetra.core.db import Database
from assetra.core.models import AuthSource, ChangeEvent, Principal

PASSWORD = "break glass passphrase"


def db_call[T](settings: Settings, fn: Callable[[Any], Coroutine[Any, Any, T]]) -> T:
    async def run() -> T:
        db = Database(settings.effective_database_url())
        try:
            async with db.sessionmaker() as s:
                result = await fn(s)
                await s.commit()
                return result
        finally:
            await db.dispose()

    return asyncio.run(run())


def run_cli(
    argv: list[str],
    settings: Settings | None,
    capsys: pytest.CaptureFixture[str],
    stdin: str | None = None,
    monkeypatch: pytest.MonkeyPatch | None = None,
) -> tuple[int, str, str]:
    if stdin is not None:
        assert monkeypatch is not None
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    capsys.readouterr()
    code = main(argv, settings=settings)
    out, err = capsys.readouterr()
    return code, out, err


def create_glass(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    username: str = "glass",
) -> str:
    code, out, err = run_cli(
        ["create-break-glass", "--username", username, "--display-name", "Break Glass", "--password-stdin"],
        settings,
        capsys,
        stdin=PASSWORD + "\n",
        monkeypatch=monkeypatch,
    )
    assert code == 0, err
    match = re.search(r"TOTP secret: (\S+)", out)
    assert match and "otpauth://totp/" in out
    return match.group(1)


async def _principal(s: Any, username: str) -> Principal | None:
    result: Principal | None = await s.scalar(select(Principal).where(Principal.username == username))
    return result


def test_openapi_without_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "openapi.json"
    code, _, _ = run_cli(["openapi", "--out", str(out)], None, capsys)
    assert code == 0
    spec = json.loads(out.read_text())
    assert spec["openapi"].startswith("3.")
    for path in (
        "/api/v1/setup/status",
        "/api/v1/auth/login",
        "/api/v1/admin/audit/verify",
        "/api/v1/tokens",
    ):
        assert path in spec["paths"]
    ops = [op for item in spec["paths"].values() for op in item.values()]
    ids = [op["operationId"] for op in ops]
    assert len(ids) == len(set(ids)) and all(ids)
    assert all(op.get("tags") for op in ops)
    # security schemes: bearer token or session cookie on every operation except the public ones
    schemes = spec["components"]["securitySchemes"]
    assert schemes["bearerAuth"] == {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "ast_...",
        "description": schemes["bearerAuth"]["description"],
    }
    assert schemes["cookieAuth"]["in"] == "cookie" and schemes["cookieAuth"]["name"] == "assetra_session"
    public = {
        f"{method.upper()} {path}"
        for path, item in spec["paths"].items()
        for method, op in item.items()
        if "security" not in op
    }
    assert public == {
        "GET /api/v1/setup/status",
        "POST /api/v1/setup/admin",
        "POST /api/v1/setup/admin/verify",
        "GET /api/v1/auth/sources",
        "POST /api/v1/auth/login",
        "POST /api/v1/auth/logout",
        "GET /api/v1/auth/oidc/{source_id}/login",
        "GET /api/v1/auth/oidc/{source_id}/callback",
        "GET /api/v1/meta/version",
    }
    secured = [op["security"] for item in spec["paths"].values() for op in item.values() if "security" in op]
    assert secured and all(s == [{"bearerAuth": []}, {"cookieAuth": []}] for s in secured)
    assert not (tmp_path / "data").exists()
    # deterministic: CI diffs it against the frontend's copy
    again = tmp_path / "again.json"
    run_cli(["openapi", "--out", str(again)], None, capsys)
    assert again.read_text() == out.read_text()


def test_break_glass_reset_mfa_and_setup_token(
    settings: Settings, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, token1, _ = run_cli(["setup-token"], settings, capsys)
    assert code == 0 and token1.strip().startswith("ast_setup_")
    assert run_cli(["setup-token"], settings, capsys)[1] == token1  # stable until rotated
    rotated = run_cli(["setup-token", "--rotate"], settings, capsys)[1]
    assert rotated != token1

    secret = create_glass(settings, capsys, monkeypatch)
    p = db_call(settings, lambda s: _principal(s, "glass"))
    assert p is not None and p.is_break_glass and p.idp == "local" and not p.totp_enabled
    assert totp.decrypt_secret(settings, p.totp_secret_enc or "", p.id) == secret
    code, _, err = run_cli(
        ["create-break-glass", "--username", "glass", "--display-name", "X", "--password-stdin"],
        settings,
        capsys,
        stdin=PASSWORD + "\n",
        monkeypatch=monkeypatch,
    )
    assert code == 1 and "taken" in err
    code, _, err = run_cli(
        ["create-break-glass", "--username", "short", "--display-name", "X", "--password-stdin"],
        settings,
        capsys,
        stdin="short\n",
        monkeypatch=monkeypatch,
    )
    assert code == 1 and "12" in err

    code, out, _ = run_cli(["reset-mfa", "glass"], settings, capsys)
    assert code == 0
    new_secret = re.search(r"TOTP secret: (\S+)", out)
    assert new_secret and new_secret.group(1) != secret
    assert run_cli(["reset-mfa", "nobody"], settings, capsys)[0] == 1

    async def cli_events(s: Any) -> list[tuple[str, str, str, str]]:
        rows = (await s.scalars(select(ChangeEvent).where(ChangeEvent.source == "cli"))).all()
        return [(e.entity_type, e.action, e.severity, e.actor_name) for e in rows]

    events = db_call(settings, cli_events)
    assert [(e[0], e[1], e[2]) for e in events] == [
        ("principal", "created", "high"),
        ("principal", "mfa_reset", "high"),
    ]
    assert all(e[3].startswith("cli") for e in events)


def test_modules_and_audit_verify(settings: Settings, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, _ = run_cli(["modules", "list"], settings, capsys)
    assert code == 0
    code, _, err = run_cli(["modules", "enable", "no_such_module"], settings, capsys)
    assert code == 1 and "not installed" in err

    code, out, _ = run_cli(["setup-token"], settings, capsys)
    code, out, _ = run_cli(["audit", "verify"], settings, capsys)
    assert code == 0 and out.startswith("OK") and "\nhead: " in out

    async def tamper(s: Any) -> None:
        first = (await s.scalars(select(ChangeEvent).order_by(ChangeEvent.id).limit(1))).first()
        if first is None:
            from assetra.core import history
            from assetra.core.rbac import AuthContext

            first = await history.record(s, AuthContext.system(), entity_type="test", action="noted")
            await s.flush()
        await s.execute(update(ChangeEvent).where(ChangeEvent.id == first.id).values(action="rewritten"))

    db_call(settings, tamper)
    code, out, _ = run_cli(["audit", "verify"], settings, capsys)
    assert code == 2 and out.startswith("FAILED at event") and "\nhead: " in out


def test_backup_and_restore(
    settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    if not settings.is_sqlite and shutil.which("pg_dump") is None:
        pytest.skip("pg_dump not installed")
    (settings.data_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "uploads" / "evidence.txt").write_text("v1")
    create_glass(settings, capsys, monkeypatch, "keeper")

    code, out, err = run_cli(["backup", "--out", str(tmp_path / "backups") + "/"], settings, capsys)
    assert code == 0, err
    archive = Path(out.strip())
    assert archive.is_file() and archive.parent == tmp_path / "backups" and "NOT" in err
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        manifest = json.loads(tar.extractfile("manifest.json").read())  # type: ignore[union-attr]
    assert manifest["key_fingerprint"] == crypto.key_fingerprint(settings)
    assert manifest["database"] == ("sqlite" if settings.is_sqlite else "postgresql")
    assert "files/uploads/evidence.txt" in names
    assert not any("secret" in n for n in names)
    key = settings.secret_key_bytes().decode()
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            data = tar.extractfile(member)
            assert data is None or key.encode() not in data.read()

    create_glass(settings, capsys, monkeypatch, "latecomer")
    (settings.data_dir / "uploads" / "evidence.txt").write_text("v2")

    other_key = settings.model_copy(
        update={"secret_key": SecretStr("another-secret-key-0123456789abcdefghijkl")}
    )
    code, _, err = run_cli(["restore", str(archive), "--yes"], other_key, capsys)
    assert code == 1 and "key" in err

    code, out, err = run_cli(["restore", str(archive), "--yes"], settings, capsys)
    assert code == 0, err
    assert db_call(settings, lambda s: _principal(s, "keeper")) is not None
    assert db_call(settings, lambda s: _principal(s, "latecomer")) is None
    assert (settings.data_dir / "uploads" / "evidence.txt").read_text() == "v1"
    code, out, _ = run_cli(["audit", "verify"], settings, capsys)
    assert code == 0, out

    async def restored_event(s: Any) -> str | None:
        ev = (await s.scalars(select(ChangeEvent).order_by(ChangeEvent.id.desc()).limit(1))).first()
        return ev.action if ev else None

    assert db_call(settings, restored_event) == "backup_restored"


def test_restore_rejects_foreign_archives(
    settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bogus = tmp_path / "bogus.tar.gz"
    with tarfile.open(bogus, "w:gz") as tar:
        data = b"hello"
        info = tarfile.TarInfo("readme.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    code, _, err = run_cli(["restore", str(bogus), "--yes"], settings, capsys)
    assert code == 1 and "manifest" in err
    code, _, err = run_cli(["restore", str(tmp_path / "missing.tar.gz"), "--yes"], settings, capsys)
    assert code == 1


def test_rotate_key(
    settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    secret = create_glass(settings, capsys, monkeypatch)

    async def add_source(s: Any) -> None:
        s.add(
            AuthSource(
                id="corp",
                kind="oidc",
                name="Corp",
                config={"issuer": "https://idp.example.test", "client_id": "x"},
                secret_enc=oidc.encrypt_client_secret(settings, "corp", "client-secret"),
            )
        )

    db_call(settings, add_source)
    new_key = "rotated-key-" + "z" * 40
    key_file = tmp_path / "new_key"
    key_file.write_text(new_key + "\n")
    code, out, err = run_cli(["rotate-key", "--new-key-file", str(key_file)], settings, capsys)
    assert code == 0, err
    assert "re-encrypted 1 TOTP secrets and 1 auth source secrets" in out

    rotated = settings.model_copy(update={"secret_key": SecretStr(new_key)})
    glass = db_call(rotated, lambda s: _principal(s, "glass"))
    assert glass is not None and glass.totp_secret_enc
    assert totp.decrypt_secret(rotated, glass.totp_secret_enc, glass.id) == secret
    with pytest.raises(crypto.DecryptionError):
        totp.decrypt_secret(settings, glass.totp_secret_enc, glass.id)

    async def source(s: Any) -> AuthSource | None:
        result: AuthSource | None = await s.get(AuthSource, "corp")
        return result

    src = db_call(rotated, source)
    assert src is not None and oidc.config_of(src, rotated).client_secret == "client-secret"

    # the new key equals the current one: refused; re-running an interrupted rotation is harmless
    code, _, err = run_cli(["rotate-key", "--new-key-file", str(key_file)], rotated, capsys)
    assert code == 1 and "current key" in err
    code, _, err = run_cli(["rotate-key", "--new-key-file", str(key_file)], settings, capsys)
    assert code == 0, err
    glass = db_call(rotated, lambda s: _principal(s, "glass"))
    assert glass is not None and totp.decrypt_secret(rotated, glass.totp_secret_enc or "", glass.id) == secret


def test_export(settings: Settings, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "assets.json"
    code, _, err = run_cli(["export", "--format", "json", "--out", str(out)], settings, capsys)
    assert code == 0, err
    json.loads(out.read_text())
    code, csv_out, err = run_cli(["export", "--format", "csv"], settings, capsys)
    assert code == 0, err
    assert csv_out.splitlines()[0].startswith("id,type_key,name")

    async def exports(s: Any) -> list[ChangeEvent]:
        return list(
            (
                await s.scalars(
                    select(ChangeEvent).where(ChangeEvent.entity_type == "export").order_by(ChangeEvent.id)
                )
            ).all()
        )

    events = db_call(settings, exports)
    assert [(e.source, e.action, e.diff["format"]) for e in events] == [
        ("cli", "exported", "json"),
        ("cli", "exported", "csv"),
    ]
    assert events[0].diff["rows"] == len(json.loads(out.read_text()))
