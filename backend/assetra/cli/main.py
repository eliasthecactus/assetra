"""``assetra`` command line: server, migrations and administration inside the container.

Every state-changing command writes history with source ``cli``. Command output goes to stdout, logs to
stderr, so output can be piped (``assetra export --format json > assets.json``).
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import inspect
import io
import json
import logging
import os
import shutil
import sqlite3

# pg_dump/pg_restore run with fixed argument lists and no shell
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Any

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from assetra import __version__
from assetra.config import Settings, get_settings
from assetra.config_as_code.loader import ConfigError
from assetra.core.errors import AssetraError

log = logging.getLogger("assetra.cli")

BACKUP_FORMAT = 1
MANIFEST = "manifest.json"
SQLITE_MEMBER = "database.sqlite3"
PG_MEMBER = "database.pgdump"
FILES_PREFIX = "files/"
BACKED_UP_DIRS = ("uploads",)  # under ASSETRA_DATA_DIR; the secret key file is never included


class CliError(Exception):
    """Expected failure: message to stderr, exit code 1."""


# ---------------------------------------------------------------------------
# Shared plumbing
# ---------------------------------------------------------------------------


def _logs_to_stderr() -> None:
    for handler in logging.getLogger().handlers:
        if isinstance(handler, logging.StreamHandler):
            handler.setStream(sys.stderr)


def _cli_ctx() -> Any:
    from assetra.core.rbac import AuthContext

    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = f"uid {os.getuid()}"
    return AuthContext.system(source="cli", name=f"cli ({user})")


@asynccontextmanager
async def runtime(settings: Settings) -> AsyncIterator[Any]:
    """Migrated, initialised runtime (same start sequence as the server), disposed afterwards."""
    from assetra.api.app import start_runtime
    from assetra.core import events
    from assetra.core.logging import configure_logging

    configure_logging(settings)
    _logs_to_stderr()
    rt = await start_runtime(settings)
    try:
        yield rt
    finally:
        events.bus.clear()
        await rt.db.dispose()


@asynccontextmanager
async def write_session(rt: Any) -> AsyncIterator[AsyncSession]:
    async for s in rt.db.write_session():
        yield s


def _out(text: str = "") -> None:
    sys.stdout.write(text + "\n")


# ---------------------------------------------------------------------------
# serve / migrate / openapi
# ---------------------------------------------------------------------------


def cmd_serve(args: argparse.Namespace, settings: Settings) -> int:
    import uvicorn

    if args.workers > 1 and settings.is_sqlite:
        raise CliError("SQLite supports one worker process only; use PostgreSQL to run several workers")
    if args.workers > 1 and args.reload:
        raise CliError("--reload and --workers cannot be combined")
    from assetra.core.logging import configure_logging

    configure_logging(settings)
    uvicorn.run(
        "assetra.api.app:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        reload=args.reload,
        reload_dirs=[str(Path(__file__).resolve().parents[1])] if args.reload else None,
        workers=None if args.reload else args.workers,
        proxy_headers=False,  # handled by assetra.api.middleware (ASSETRA_TRUSTED_PROXIES, CIDRs)
        server_header=False,
        access_log=False,  # assetra.access writes one JSON line per request
        log_config=None,
    )
    return 0


async def migrate_all(settings: Settings) -> list[str]:
    """Upgrade core, then the enabled modules in dependency order. Returns the migrated branches."""
    from assetra.core import migrate
    from assetra.core.db import Database
    from assetra.core.modules import ModuleManager

    modules = ModuleManager.discover()
    await asyncio.to_thread(migrate.upgrade, settings, ["core"], modules)
    db = Database(settings.effective_database_url())
    try:
        async with db.sessionmaker() as s:
            await modules.load_state(s)
            await s.commit()
    finally:
        await db.dispose()
    enabled = [m.id for m in modules.enabled_modules()]
    await asyncio.to_thread(migrate.upgrade, settings, enabled, modules)
    return ["core", *enabled]


def cmd_migrate(args: argparse.Namespace, settings: Settings) -> int:
    from assetra.core.logging import configure_logging

    configure_logging(settings)
    _logs_to_stderr()
    branches = asyncio.run(migrate_all(settings))
    _out(f"migrated: {', '.join(branches)}")
    return 0


def openapi_document() -> dict[str, Any]:
    """The app's OpenAPI document, built without a database or a configured secret key."""
    from assetra.api.app import create_app

    settings = Settings(
        ASSETRA_SECRET_KEY=SecretStr("openapi-generation-only"),
        ASSETRA_LOG_JSON=False,
        ASSETRA_METRICS=False,
        ASSETRA_STATIC_DIR=None,
    )
    app = create_app(settings)
    _logs_to_stderr()
    return app.openapi()


def cmd_openapi(args: argparse.Namespace, settings: Settings | None) -> int:
    text = json.dumps(openapi_document(), indent=2, ensure_ascii=False) + "\n"
    if args.out == "-":
        sys.stdout.write(text)
    else:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"wrote {out}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


async def setup_token(settings: Settings, rotate: bool) -> str:
    from assetra.core.auth import bootstrap

    async with runtime(settings) as rt, write_session(rt) as s:
        stage = await bootstrap.setup_stage(s)
        if stage == "done":
            raise CliError("setup is complete and locked; no setup token is needed")
        if stage == "configure":
            raise CliError("the setup admin is enrolled; log in to finish the setup wizard")
        token = (
            await bootstrap.issue_setup_token(s, settings)
            if rotate
            else await bootstrap.ensure_setup_token(s, settings)
        )
        await s.commit()
        return token


def cmd_setup_token(args: argparse.Namespace, settings: Settings) -> int:
    _out(asyncio.run(setup_token(settings, args.rotate)))
    return 0


def _read_password(args: argparse.Namespace) -> str:
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    else:
        password = getpass.getpass("Password (at least 12 characters): ")
        if getpass.getpass("Repeat password: ") != password:
            raise CliError("passwords do not match")
    from assetra.core.auth import passwords

    passwords.validate_policy(password)
    return password


@dataclass(frozen=True)
class Enrolment:
    principal_id: str
    username: str
    secret: str
    otpauth_uri: str


async def create_break_glass(
    settings: Settings, *, username: str, display_name: str, email: str | None, password: str
) -> Enrolment:
    """Local administrator flagged break-glass; TOTP is confirmed by the first login."""
    from sqlalchemy import func

    from assetra.core import events
    from assetra.core.auth import audit, passwords, totp
    from assetra.core.auth.local import normalise_username
    from assetra.core.db import uuid7
    from assetra.core.models import Principal, RoleAssignment

    username = normalise_username(username)
    async with runtime(settings) as rt, write_session(rt) as s:
        if await s.scalar(select(Principal.id).where(func.lower(Principal.username) == username)):
            raise CliError(f"username {username!r} is taken")
        secret = totp.new_secret()
        p = Principal(
            id=uuid7(),
            kind="user",
            idp="local",
            username=username,
            display_name=display_name,
            email=email,
            password_hash=passwords.hash_password(password),
            is_break_glass=True,
        )
        p.totp_secret_enc = totp.encrypt_secret(settings, secret, p.id)
        s.add(p)
        s.add(RoleAssignment(principal_id=p.id, role_key="administrator", source="cli"))
        await s.flush()
        await audit.record(
            s,
            _cli_ctx(),
            "created",
            entity_type="principal",
            subject_id=p.id,
            diff={"username": username, "is_break_glass": True, "role_key": "administrator"},
            severity="high",
        )
        await events.commit(s)
        return Enrolment(p.id, username, secret, totp.provisioning_uri(secret, username))


def _print_enrolment(e: Enrolment) -> None:
    _out(f"account:     {e.username} ({e.principal_id})")
    _out(f"TOTP secret: {e.secret}")
    _out(f"otpauth URI: {e.otpauth_uri}")
    _out("Add the secret to an authenticator app; the first successful login confirms it.")


def cmd_create_break_glass(args: argparse.Namespace, settings: Settings) -> int:
    password = _read_password(args)
    enrolment = asyncio.run(
        create_break_glass(
            settings,
            username=args.username,
            display_name=args.display_name,
            email=args.email,
            password=password,
        )
    )
    _print_enrolment(enrolment)
    return 0


async def reset_mfa(settings: Settings, username: str) -> Enrolment:
    from assetra.core import events
    from assetra.core.auth import audit, sessions, totp
    from assetra.core.auth.local import find_local_user

    async with runtime(settings) as rt, write_session(rt) as s:
        p = await find_local_user(s, username)
        if p is None:
            raise CliError(f"no local account {username!r}")
        secret = totp.new_secret()
        p.totp_secret_enc = totp.encrypt_secret(settings, secret, p.id)
        p.totp_enabled = False
        p.failed_logins = 0
        p.locked_until = None
        await sessions.revoke_all(s, p.id)
        await audit.record(
            s,
            _cli_ctx(),
            "mfa_reset",
            entity_type="principal",
            subject_id=p.id,
            diff={"username": p.username, "totp_enabled": {"old": True, "new": False}},
            severity="high",
        )
        await events.commit(s)
        return Enrolment(
            p.id, p.username or username, secret, totp.provisioning_uri(secret, p.username or "")
        )


def cmd_reset_mfa(args: argparse.Namespace, settings: Settings) -> int:
    _print_enrolment(asyncio.run(reset_mfa(settings, args.username)))
    return 0


# ---------------------------------------------------------------------------
# Modules
# ---------------------------------------------------------------------------


async def modules_command(settings: Settings, action: str, module_id: str | None) -> list[dict[str, Any]]:
    from assetra.core.module_admin import module_infos, set_module_enabled

    async with runtime(settings) as rt:
        if action in ("enable", "disable"):
            if module_id is None:
                raise CliError(f"modules {action} needs a module id")
            async with write_session(rt) as s:
                await set_module_enabled(rt, s, _cli_ctx(), module_id, action == "enable")
        return module_infos(rt, admin=True)


def cmd_modules(args: argparse.Namespace, settings: Settings) -> int:
    infos = asyncio.run(modules_command(settings, args.action, getattr(args, "module_id", None)))
    if args.action != "list":
        info = next(i for i in infos if i["id"] == args.module_id)
        _out(f"{info['id']}: {'enabled' if info['enabled'] else 'disabled'}")
        return 0
    width = max((len(i["id"]) for i in infos), default=2)
    for i in infos:
        state = "enabled " if i["enabled"] else "disabled"
        deps = f"  requires {', '.join(i['depends_on'])}" if i["depends_on"] else ""
        _out(f"{i['id']:<{width}}  {state}  {i['version']:<8}  {i['name']}{deps}")
    return 0


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------


async def _write_chunks(result: Any, sink: IO[bytes]) -> None:
    """Write whatever ``export_assets`` returns: bytes/str, an (async) iterable of them, or a response."""
    if inspect.isawaitable(result):
        result = await result
    body_iterator = getattr(result, "body_iterator", None)
    if body_iterator is not None:
        result = body_iterator
    elif hasattr(result, "body") and isinstance(result.body, bytes | str):
        result = result.body
    if isinstance(result, bytes | str):
        sink.write(result.encode() if isinstance(result, str) else result)
        return
    if hasattr(result, "__aiter__"):
        async for chunk in result:
            sink.write(chunk.encode() if isinstance(chunk, str) else bytes(chunk))
        return
    for chunk in result:
        sink.write(chunk.encode() if isinstance(chunk, str) else bytes(chunk))


async def export(
    settings: Settings,
    sink: IO[bytes],
    *,
    fmt: str,
    type_key: str | None,
    filter_expr: str | None,
    q: str | None,
) -> None:
    from assetra.core import events
    from assetra.core.assets.importexport import count_export, export_assets, record_export

    ctx = _cli_ctx()
    async with runtime(settings) as rt:
        async with rt.db.sessionmaker() as s:
            rows = await count_export(s, ctx, type_key=type_key, filter_expr=filter_expr, q=q)
            await _write_chunks(
                export_assets(s, ctx, fmt=fmt, type_key=type_key, filter_expr=filter_expr, q=q), sink
            )
        async with write_session(rt) as w:
            await record_export(w, ctx, fmt=fmt, type_key=type_key, filter_expr=filter_expr, q=q, rows=rows)
            await events.commit(w)


def cmd_export(args: argparse.Namespace, settings: Settings) -> int:
    if args.out in (None, "-"):
        asyncio.run(
            export(
                settings,
                sys.stdout.buffer,
                fmt=args.format,
                type_key=args.type,
                filter_expr=args.filter,
                q=args.q,
            )
        )
        sys.stdout.flush()
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        asyncio.run(
            export(settings, fh, fmt=args.format, type_key=args.type, filter_expr=args.filter, q=args.q)
        )
    print(f"wrote {out}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


async def audit_verify(settings: Settings) -> Any:
    from assetra.core import history

    async with runtime(settings) as rt, rt.db.sessionmaker() as s:
        return await history.verify_chain(s)


def cmd_audit(args: argparse.Namespace, settings: Settings) -> int:
    result = asyncio.run(audit_verify(settings))
    head = (
        f"head: event {result.last_id} at {result.last_at.isoformat() if result.last_at else '-'}, "
        f"hash {result.last_hash}"
        if result.last_id is not None
        else "head: no events"
    )
    if result.ok:
        _out(f"OK: {result.checked} events, hash chain intact")
        _out(head)
        _out(
            "Compare the head with an earlier copy kept elsewhere: "
            "removing the newest events leaves a valid chain."
        )
        return 0
    _out(
        f"FAILED at event {result.first_bad_id}: {result.problem} "
        f"({result.checked} events verified before it)"
    )
    _out(head)
    return 2


# ---------------------------------------------------------------------------
# Backup and restore
# ---------------------------------------------------------------------------


def _sqlite_path(settings: Settings) -> Path:
    url = make_url(settings.effective_database_url())
    if not url.database or url.database == ":memory:":
        raise CliError("in-memory SQLite databases cannot be backed up")
    return Path(url.database)


def _pg_conninfo(settings: Settings) -> tuple[list[str], dict[str, str]]:
    """libpq arguments and environment (password via PGPASSWORD, never on the command line)."""
    url = make_url(settings.effective_database_url())
    env = dict(os.environ)
    if url.password:
        env["PGPASSWORD"] = str(url.password)
    args = ["--dbname", str(url.database or "")]
    if url.host:
        args += ["--host", url.host]
    if url.port:
        args += ["--port", str(url.port)]
    if url.username:
        args += ["--username", url.username]
    return args, env


def _tool(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise CliError(f"{name} not found; install the PostgreSQL client tools (the image ships them)")
    return path


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(datetime.now().timestamp())
    info.mode = 0o600
    tar.addfile(info, io.BytesIO(data))


def _backup_target(settings: Settings, out: str | None) -> Path:
    from assetra.core.db import utcnow

    name = f"assetra-backup-{utcnow().strftime('%Y%m%dT%H%M%SZ')}.tar.gz"
    if out is None:
        return settings.data_dir / "backups" / name
    target = Path(out)
    if target.is_dir() or out.endswith(("/", os.sep)):
        return target / name
    return target


async def backup(settings: Settings, out: str | None) -> Path:
    from assetra.core import crypto, events, history
    from assetra.core.db import utcnow

    target = _backup_target(settings, out)
    target.parent.mkdir(parents=True, exist_ok=True)
    async with runtime(settings) as rt:
        async with rt.db.sessionmaker() as s:
            from assetra.core.models import ChangeEvent

            last_event = await s.scalar(select(ChangeEvent.id).order_by(ChangeEvent.id.desc()).limit(1))
        with tempfile.TemporaryDirectory(prefix="assetra-backup-") as tmp:
            if settings.is_sqlite:
                kind, member, dump = "sqlite", SQLITE_MEMBER, Path(tmp) / SQLITE_MEMBER
                await asyncio.to_thread(_sqlite_online_backup, _sqlite_path(settings), dump)
            else:
                kind, member, dump = "postgresql", PG_MEMBER, Path(tmp) / PG_MEMBER
                conn, env = _pg_conninfo(settings)
                cmd = [
                    _tool("pg_dump"),
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    "--file",
                    str(dump),
                ]
                proc = await asyncio.to_thread(subprocess.run, [*cmd, *conn], env=env, capture_output=True)
                if proc.returncode != 0:
                    raise CliError(f"pg_dump failed: {proc.stderr.decode(errors='replace').strip()}")
            files = [
                p for d in BACKED_UP_DIRS for p in sorted((settings.data_dir / d).rglob("*")) if p.is_file()
            ]
            manifest = {
                "format": BACKUP_FORMAT,
                "assetra_version": __version__,
                "created_at": utcnow().isoformat().replace("+00:00", "Z"),
                "database": kind,
                "database_member": member,
                "key_fingerprint": crypto.key_fingerprint(settings),
                "last_change_event_id": last_event,
                "enabled_modules": sorted(rt.modules.enabled),
                "files": [str(p.relative_to(settings.data_dir)) for p in files],
                "note": "The secret key is not part of this archive; back it up separately.",
            }
            partial = target.with_name(target.name + ".partial")
            with tarfile.open(partial, "w:gz") as tar:
                _add_bytes(tar, MANIFEST, json.dumps(manifest, indent=2).encode())
                tar.add(dump, arcname=member)
                for p in files:
                    tar.add(p, arcname=FILES_PREFIX + str(p.relative_to(settings.data_dir)))
            partial.chmod(0o600)
            partial.replace(target)
        async with write_session(rt) as w:
            await history.record(
                w,
                _cli_ctx(),
                entity_type="system",
                action="backup_created",
                diff={"file": target.name, "database": kind, "key_fingerprint": manifest["key_fingerprint"]},
            )
            await events.commit(w)
    return target


def _sqlite_online_backup(source: Path, dest: Path) -> None:
    """Consistent copy of a live SQLite database (WAL included) via the online backup API."""
    if not source.exists():
        raise CliError(f"database file {source} does not exist")
    src = sqlite3.connect(source)
    dst = sqlite3.connect(dest)
    try:
        with dst:
            src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")  # self-contained file in the archive
    finally:
        dst.close()
        src.close()


def cmd_backup(args: argparse.Namespace, settings: Settings) -> int:
    target = asyncio.run(backup(settings, args.out))
    _out(str(target))
    print("The secret key is NOT in the archive; keep a separate copy of it.", file=sys.stderr)
    return 0


def read_manifest(tar: tarfile.TarFile) -> dict[str, Any]:
    try:
        member = tar.extractfile(MANIFEST)
    except KeyError:
        member = None
    if member is None:
        raise CliError("not an Assetra backup (manifest.json missing)")
    manifest: dict[str, Any] = json.loads(member.read())
    if manifest.get("format") != BACKUP_FORMAT:
        raise CliError(f"unsupported backup format {manifest.get('format')!r}")
    return manifest


def _safe_member(name: str) -> bool:
    parts = Path(name).parts
    return bool(parts) and not Path(name).is_absolute() and ".." not in parts


async def restore(settings: Settings, archive: Path, *, ignore_key_mismatch: bool) -> dict[str, Any]:
    """Replace the database (and backed-up files) with the archive's content. The server must be stopped."""
    from assetra.core import crypto, events, history

    with tempfile.TemporaryDirectory(prefix="assetra-restore-") as tmp, tarfile.open(archive, "r:gz") as tar:
        manifest = read_manifest(tar)
        fingerprint = crypto.key_fingerprint(settings)
        if manifest.get("key_fingerprint") != fingerprint and not ignore_key_mismatch:
            raise CliError(
                f"backup was made with key {manifest.get('key_fingerprint')}, "
                f"the configured key is {fingerprint}; "
                "configure the matching ASSETRA_SECRET_KEY (or pass --ignore-key-mismatch to restore anyway; "
                "TOTP seeds and OIDC client secrets will then be unreadable)"
            )
        kind = "sqlite" if settings.is_sqlite else "postgresql"
        if manifest.get("database") != kind:
            raise CliError(
                f"backup holds a {manifest.get('database')} database, DATABASE_URL points to {kind}"
            )
        member_name = str(manifest.get("database_member", ""))
        try:
            member = tar.getmember(member_name)
        except KeyError as exc:
            raise CliError(f"backup lacks its database ({member_name!r})") from exc
        if not member.isfile() or not _safe_member(member_name):
            raise CliError("backup database member is invalid")
        dump = Path(tmp) / "database"
        src = tar.extractfile(member)
        if src is None:
            raise CliError("backup database member is invalid")
        with dump.open("wb") as fh:
            shutil.copyfileobj(src, fh)
        if kind == "sqlite":
            await asyncio.to_thread(_sqlite_restore, dump, _sqlite_path(settings))
        else:
            conn, env = _pg_conninfo(settings)
            cmd = [
                _tool("pg_restore"),
                "--clean",
                "--if-exists",
                "--no-owner",
                "--no-privileges",
                "--single-transaction",
            ]
            proc = await asyncio.to_thread(
                subprocess.run, [*cmd, *conn, str(dump)], env=env, capture_output=True
            )
            if proc.returncode != 0:
                raise CliError(f"pg_restore failed: {proc.stderr.decode(errors='replace').strip()}")
        data_root = settings.data_dir.resolve()
        for name in manifest.get("files", []):
            arc = FILES_PREFIX + name
            if not _safe_member(name) or Path(name).parts[0] not in BACKED_UP_DIRS:
                raise CliError(f"refusing unexpected file {name!r} in backup")
            target = (data_root / name).resolve()
            if not target.is_relative_to(data_root):
                raise CliError(f"refusing file outside the data directory: {name!r}")
            fobj = tar.extractfile(arc)
            if fobj is None:
                raise CliError(f"backup lacks {arc}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("wb") as fh:
                shutil.copyfileobj(fobj, fh)

    async with runtime(settings) as rt, write_session(rt) as w:
        await history.record(
            w,
            _cli_ctx(),
            entity_type="system",
            action="backup_restored",
            diff={"file": archive.name, "created_at": manifest.get("created_at"), "database": kind},
            severity="high",
        )
        await events.commit(w)
    return manifest


def _sqlite_restore(dump: Path, target: Path) -> None:
    """Copy ``dump`` into ``target`` page by page (online backup API), replacing its whole content."""
    check = sqlite3.connect(dump)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CliError("database in backup fails the SQLite integrity check")
    finally:
        check.close()
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(dump)
    dst = sqlite3.connect(target)
    try:
        with dst:
            src.backup(dst)
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        dst.close()
        src.close()


def cmd_restore(args: argparse.Namespace, settings: Settings) -> int:
    archive = Path(args.archive)
    if not archive.is_file():
        raise CliError(f"{archive} does not exist")
    if not args.yes:
        if not sys.stdin.isatty():
            raise CliError("restore replaces the whole database; pass --yes to confirm")
        answer = input(f"Replace the database {_describe_db(settings)} with {archive.name}? Type 'yes': ")
        if answer.strip().lower() != "yes":
            raise CliError("aborted")
    manifest = asyncio.run(restore(settings, archive, ignore_key_mismatch=args.ignore_key_mismatch))
    _out(f"restored backup from {manifest.get('created_at')} (Assetra {manifest.get('assetra_version')})")
    return 0


def _describe_db(settings: Settings) -> str:
    url = make_url(settings.effective_database_url())
    return url.render_as_string(hide_password=True)


# ---------------------------------------------------------------------------
# Configuration as code (assetra.yaml)
# ---------------------------------------------------------------------------


def _config_path(args: argparse.Namespace, settings: Settings) -> Path:
    if args.file:
        return Path(args.file)
    if settings.config_file is None:
        raise CliError("no file given and ASSETRA_CONFIG_FILE is not set")
    return settings.config_file


def _cli_config_actor() -> Any:
    """Changes applied from the CLI: actor ``assetra.yaml`` with source ``cli``."""
    from assetra.config_as_code import config_actor

    return config_actor("cli")


async def config_apply(settings: Settings, path: Path, *, dry_run: bool) -> Any:
    """Validate (``dry_run``: plan and roll back, no migrations) or apply ``path`` now.

    The same code path as at start; the file is read before the runtime starts, so syntax and schema
    errors need no database.
    """
    from assetra.config_as_code import apply_config, load_config

    cfg = load_config(path)
    async with runtime(settings) as rt:
        return await apply_config(
            rt, cfg, ctx=_cli_config_actor(), dry_run=dry_run, record_status=not dry_run
        )


def _print_changes(result: Any) -> None:
    for change in result.changes:
        _out(change.describe())


def cmd_config_validate(args: argparse.Namespace, settings: Settings) -> int:
    path = _config_path(args, settings)
    result = asyncio.run(config_apply(settings, path, dry_run=True))
    pending = len(result.changes)
    _out(f"OK: {path} is valid ({pending} change{'s' if pending != 1 else ''} pending)")
    return 0


def cmd_config_apply(args: argparse.Namespace, settings: Settings) -> int:
    path = _config_path(args, settings)
    result = asyncio.run(config_apply(settings, path, dry_run=args.dry_run))
    _print_changes(result)
    count = len(result.changes)
    if args.dry_run:
        _out(f"dry run: {count} change{'s' if count != 1 else ''} planned, nothing written")
    else:
        _out(
            f"applied {path}: {count} change{'s' if count != 1 else ''}"
            if count
            else f"applied {path}: no changes"
        )
    return 0


async def config_export(settings: Settings) -> tuple[str, list[str]]:
    from assetra.config_as_code import export_config, export_yaml

    async with runtime(settings) as rt:
        doc, warnings = await export_config(rt)
    return export_yaml(doc), warnings


def cmd_config_export(args: argparse.Namespace, settings: Settings) -> int:
    text, warnings = asyncio.run(config_export(settings))
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    if args.out in (None, "-"):
        sys.stdout.write(text)
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"wrote {out}", file=sys.stderr)
    return 0


# ---------------------------------------------------------------------------
# Secret key rotation
# ---------------------------------------------------------------------------


async def rotate_key(settings: Settings, new_key: str) -> dict[str, Any]:
    """Re-encrypt TOTP seeds and auth source secrets under ``new_key`` in one transaction."""
    from assetra.core import crypto, events, history
    from assetra.core.auth import bootstrap
    from assetra.core.models import AuthSource, ConnectorInstance, Principal

    old = settings.secret_key_bytes()
    new = new_key.encode()
    if crypto.fingerprint_for(old) == crypto.fingerprint_for(new):
        raise CliError("the new key is the current key")
    counts = {"totp_secrets": 0, "auth_source_secrets": 0, "connector_secrets": 0}
    async with runtime(settings) as rt, write_session(rt) as s:
        try:
            for p in (await s.scalars(select(Principal).where(Principal.totp_secret_enc.is_not(None)))).all():
                if p.totp_secret_enc is None:
                    continue
                p.totp_secret_enc = crypto.reencrypt(p.totp_secret_enc, old, new, aad=f"totp:{p.id}".encode())
                counts["totp_secrets"] += 1
            for src in (await s.scalars(select(AuthSource).where(AuthSource.secret_enc.is_not(None)))).all():
                if src.secret_enc is None:
                    continue
                src.secret_enc = crypto.reencrypt(
                    src.secret_enc, old, new, aad=f"auth_source:{src.id}".encode()
                )
                counts["auth_source_secrets"] += 1
            for inst in (
                await s.scalars(select(ConnectorInstance).where(ConnectorInstance.secrets_enc.is_not(None)))
            ).all():
                if inst.secrets_enc is None:
                    continue
                inst.secrets_enc = crypto.reencrypt(
                    inst.secrets_enc, old, new, aad=f"connector:{inst.id}".encode()
                )
                counts["connector_secrets"] += 1
        except crypto.DecryptionError as exc:
            raise CliError(f"a stored secret cannot be decrypted with the current key: {exc}") from exc
        # The sealed setup token (if any) is simply re-issued under the new key at the next start.
        await bootstrap.clear_setup_token(s)
        await history.record(
            s,
            _cli_ctx(),
            entity_type="system",
            action="secret_key_rotated",
            diff={
                "old_fingerprint": crypto.fingerprint_for(old),
                "new_fingerprint": crypto.fingerprint_for(new),
                **counts,
            },
            severity="high",
        )
        await events.commit(s)
    return {**counts, "fingerprint": crypto.fingerprint_for(new)}


def cmd_rotate_key(args: argparse.Namespace, settings: Settings) -> int:
    new_key = Path(args.new_key_file).read_text(encoding="utf-8").strip()
    if len(new_key) < 32:
        raise CliError("the new key must be at least 32 characters (e.g. openssl rand -base64 48)")
    result = asyncio.run(rotate_key(settings, new_key))
    generated = settings.data_dir / "secret_key"
    if "ASSETRA_SECRET_KEY" not in os.environ and generated.exists():
        generated.write_text(new_key)
        generated.chmod(0o600)
        _out(f"updated {generated}")
    else:
        _out("Now set ASSETRA_SECRET_KEY (or ASSETRA_SECRET_KEY_FILE) to the new key and restart Assetra.")
    _out(
        f"re-encrypted {result['totp_secrets']} TOTP secrets and {result['auth_source_secrets']} "
        f"auth source secrets ({result['connector_secrets']} connector secret sets); "
        f"new key fingerprint {result['fingerprint']}"
    )
    return 0


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

Handler = Callable[[argparse.Namespace, Any], int]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="assetra", description="Assetra asset inventory and CMDB")
    parser.add_argument("--version", action="version", version=f"assetra {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")

    p = sub.add_parser("serve", help="run the web server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--reload", action="store_true", help="restart on code changes (development)")
    p.add_argument("--workers", type=int, default=1, help="worker processes (PostgreSQL only)")
    p.set_defaults(handler=cmd_serve)

    p = sub.add_parser("migrate", help="apply database migrations (core, then enabled modules)")
    p.set_defaults(handler=cmd_migrate)

    p = sub.add_parser("setup-token", help="print the setup token while setup is pending")
    p.add_argument("--rotate", action="store_true", help="invalidate the current token and issue a new one")
    p.set_defaults(handler=cmd_setup_token)

    p = sub.add_parser("create-break-glass", help="create a local break-glass administrator")
    p.add_argument("--username", required=True)
    p.add_argument("--display-name", required=True)
    p.add_argument("--email")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.set_defaults(handler=cmd_create_break_glass)

    p = sub.add_parser("reset-mfa", help="issue a new TOTP secret for a local account")
    p.add_argument("username")
    p.set_defaults(handler=cmd_reset_mfa)

    p = sub.add_parser("modules", help="list, enable or disable modules")
    msub = p.add_subparsers(dest="action", required=True, metavar="action")
    msub.add_parser("list", help="installed modules and their state").set_defaults(handler=cmd_modules)
    for action in ("enable", "disable"):
        mp = msub.add_parser(action, help=f"{action} a module")
        mp.add_argument("module_id")
        mp.set_defaults(handler=cmd_modules)

    p = sub.add_parser("export", help="export assets as CSV or JSON")
    p.add_argument("--format", choices=("csv", "json"), required=True)
    p.add_argument("--type", help="asset type key (subtypes included)")
    p.add_argument("--filter", help="filter expression, e.g. 'type:laptop AND status:in_use'")
    p.add_argument("--q", help="free-text search")
    p.add_argument("--out", help="output file (default: stdout)")
    p.set_defaults(handler=cmd_export)

    p = sub.add_parser("audit", help="audit log tools")
    asub = p.add_subparsers(dest="action", required=True, metavar="action")
    asub.add_parser("verify", help="verify the hash chain of the history").set_defaults(handler=cmd_audit)

    p = sub.add_parser("backup", help="write a backup archive (database + files + key fingerprint)")
    p.add_argument("--out", help="archive path or directory (default: <data dir>/backups/)")
    p.set_defaults(handler=cmd_backup)

    p = sub.add_parser("restore", help="restore a backup archive (stop the server first)")
    p.add_argument("archive")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument("--ignore-key-mismatch", action="store_true")
    p.set_defaults(handler=cmd_restore)

    p = sub.add_parser("config", help="configuration as code (assetra.yaml)")
    csub = p.add_subparsers(dest="action", required=True, metavar="action")
    cp = csub.add_parser("validate", help="check a file against the schema and the database, write nothing")
    cp.add_argument("file", nargs="?", help="default: ASSETRA_CONFIG_FILE")
    cp.set_defaults(handler=cmd_config_validate)
    cp = csub.add_parser("apply", help="apply a file now (same as at start)")
    cp.add_argument("file", nargs="?", help="default: ASSETRA_CONFIG_FILE")
    cp.add_argument("--dry-run", action="store_true", help="print the planned changes and roll back")
    cp.set_defaults(handler=cmd_config_apply)
    cp = csub.add_parser("export", help="write the current configuration as assetra.yaml (no secrets)")
    cp.add_argument("--out", help="output file (default: stdout)")
    cp.set_defaults(handler=cmd_config_export)

    p = sub.add_parser("rotate-key", help="re-encrypt stored secrets with a new ASSETRA_SECRET_KEY")
    p.add_argument("--new-key-file", required=True)
    p.set_defaults(handler=cmd_rotate_key)

    from assetra.cli import jobs as jobs_cli

    jobs_cli.register(sub)

    p = sub.add_parser("openapi", help="write the OpenAPI document (no database needed)")
    p.add_argument("--out", required=True, help="output file, or - for stdout")
    p.set_defaults(handler=cmd_openapi)
    return parser


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Handler = args.handler
    try:
        if handler is cmd_openapi:
            return handler(args, None)
        return handler(args, settings or get_settings())
    except (CliError, AssetraError, ConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
