"""Connector instances: validation, CRUD, secrets, schedule mirror, outbound policy and connection tests."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core import clock, crypto, events, history
from assetra.core.connectors import kinds
from assetra.core.connectors.context import OutboundRefused, RunContext, RunLog, SessionValidateContext
from assetra.core.connectors.sdk import ConnectorKind, OutboundPolicy
from assetra.core.errors import Conflict, NotFound, ValidationFailed
from assetra.core.jobs import cron
from assetra.core.jobs.schedules import compute_next
from assetra.core.models import (
    ConnectorInstance,
    ConnectorLink,
    ConnectorProposal,
    ConnectorRun,
    JobSchedule,
)
from assetra.core.rbac import AuthContext
from assetra.core.types.fields import UNIQUE_CAPABLE
from assetra.core.types.registry import TypeRegistry, get_registry

if TYPE_CHECKING:
    from assetra.core.runtime import Runtime

SLUG = re.compile(r"^[a-z][a-z0-9_-]{1,62}$")
ACTIVE_RUN = ("queued", "running")
DEFAULT_STALE_AFTER = 3
DEFAULT_GUARD = 50
TEST_TIMEOUT = 30
SENSITIVE_FIELDS = ("config", "secrets", "match_rules")
SCHEDULE_PREFIX = "connector:"


def schedule_key(instance_id: str) -> str:
    return f"{SCHEDULE_PREFIX}{instance_id}"


def system_actor(inst: ConnectorInstance) -> AuthContext:
    return AuthContext.system(source=f"connector:{inst.id}", name=inst.name)


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------


def _aad(instance_id: str) -> bytes:
    return f"connector:{instance_id}".encode()


def load_secrets(rt: Runtime, inst: ConnectorInstance) -> dict[str, str]:
    """Decrypted secrets; ``crypto.DecryptionError`` if the key changed."""
    if not inst.secrets_enc:
        return {}
    data = json.loads(crypto.decrypt(rt.settings, inst.secrets_enc, aad=_aad(inst.id)))
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def store_secrets(rt: Runtime, inst: ConnectorInstance, values: Mapping[str, str]) -> None:
    clean = {k: v for k, v in values.items() if v}
    inst.secrets_enc = (
        crypto.encrypt(rt.settings, json.dumps(clean, sort_keys=True), aad=_aad(inst.id)) if clean else None
    )


def secrets_model(kind: ConnectorKind, values: Mapping[str, str]) -> BaseModel | None:
    if kind.secrets_model is None:
        return None
    return kind.secrets_model.model_validate(dict(values))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _pyd_errors(exc: ValidationError, prefix: str) -> list[dict[str, Any]]:
    out = []
    for e in exc.errors():
        loc = [str(p) for p in e.get("loc", ())]
        message = e.get("msg", "")
        if e.get("type") == "extra_forbidden":
            message = "unknown key"
        out.append({"field": ".".join([prefix, *loc]), "message": message})
    return out


def validate_config(
    kind: ConnectorKind, config: Mapping[str, Any]
) -> tuple[BaseModel | None, list[dict[str, Any]]]:
    try:
        return kind.config_model.model_validate(dict(config)), []
    except ValidationError as exc:
        return None, _pyd_errors(exc, "config")


def dump_config(model: BaseModel) -> dict[str, Any]:
    data: dict[str, Any] = model.model_dump(mode="json", exclude_none=True)
    return data


def _asset_refs(schema: Mapping[str, Any], value: Any, path: str) -> Iterator[tuple[str, str, list[str]]]:
    """``(path, asset id, allowed type keys)`` of every ``format: asset-ref`` value in a config."""
    if schema.get("type") == "object" and isinstance(value, Mapping):
        for name, sub in (schema.get("properties") or {}).items():
            if name in value:
                yield from _asset_refs(sub, value[name], f"{path}.{name}" if path else name)
    elif schema.get("type") == "array" and isinstance(value, list):
        for i, item in enumerate(value):
            yield from _asset_refs(schema.get("items") or {}, item, f"{path}.{i}")
    elif schema.get("format") == "asset-ref" and isinstance(value, str) and value:
        yield path, value, list(schema.get("x-assetra-asset-types") or [])


async def kind_checks(
    session: AsyncSession, ctx: AuthContext, kind: ConnectorKind, config_model: BaseModel
) -> list[dict[str, Any]]:
    """Asset references (readable by the caller, of an allowed type), then the kind's own ``validate``."""
    vctx = SessionValidateContext(session, ctx)
    errors: list[dict[str, Any]] = []
    config_schema, _ = kinds.schemas(kind)
    for path, asset_id, types in _asset_refs(config_schema, dump_config(config_model), ""):
        if not await vctx.asset_readable(asset_id):
            errors.append({"field": f"config.{path}", "message": "unknown or unreadable asset"})
        elif types and not await vctx.asset_readable(asset_id, types):
            errors.append(
                {"field": f"config.{path}", "message": f"must be an asset of type {', '.join(types)}"}
            )
    if errors:
        return errors
    for path, message in await kind.validate(vctx, config_model):
        errors.append({"field": f"config.{path}" if path else "config", "message": message})
    return errors


def validate_match_rules(
    reg: TypeRegistry, kind: ConnectorKind, rules: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    if rules is None:
        return []
    errors: list[dict[str, Any]] = []
    targets = {t.type_key for t in kind.targets}
    for type_key, type_rules in rules.items():
        path = f"match_rules.{type_key}"
        if type_key not in targets:
            errors.append({"field": path, "message": f"not a target type of kind {kind.key}"})
            continue
        if not isinstance(type_rules, list):
            errors.append({"field": path, "message": "must be a list of rules"})
            continue
        fields = reg.field_map(type_key) if type_key in reg.types else {}
        for i, rule in enumerate(type_rules):
            rpath = f"{path}.{i}"
            if not isinstance(rule, list) or not 1 <= len(rule) <= 4 or len(set(map(str, rule))) != len(rule):
                errors.append({"field": rpath, "message": "a rule is a list of 1 to 4 distinct field keys"})
                continue
            for key in rule:
                if key == "name":
                    continue
                f = fields.get(str(key))
                if f is None:
                    errors.append({"field": rpath, "message": f"unknown field {key!r}"})
                elif f.definition.many or f.definition.type not in UNIQUE_CAPABLE:
                    errors.append({"field": rpath, "message": f"field {key!r} cannot be used for matching"})
    return errors


def _check_schedule(schedule: Any, timezone: Any) -> list[dict[str, Any]]:
    errors = []
    if schedule is not None:
        try:
            cron.validate(str(schedule))
        except cron.CronError as exc:
            errors.append({"field": "schedule", "message": str(exc)})
    if timezone is not None:
        try:
            cron.zone(str(timezone))
        except cron.CronError as exc:
            errors.append({"field": "timezone", "message": str(exc)})
    return errors


def _check_numbers(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    errors = []
    for key, lo, hi in (
        ("stale_after_runs", 1, 100),
        ("stale_guard_percent", 1, 100),
        ("timeout_seconds", 60, 86400),
    ):
        if key in data and data[key] is not None:
            v = data[key]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                errors.append({"field": key, "message": f"must be an integer between {lo} and {hi}"})
    if "timeout_seconds" in data and data["timeout_seconds"] is None:
        errors.append({"field": "timeout_seconds", "message": "must not be null"})
    return errors


async def _name_taken(session: AsyncSession, name: str, self_id: str | None) -> bool:
    stmt = select(ConnectorInstance.id).where(func.lower(ConnectorInstance.name) == name.lower())
    if self_id:
        stmt = stmt.where(ConnectorInstance.id != self_id)
    return (await session.scalar(stmt.limit(1))) is not None


def policy_of(kind: ConnectorKind, config: BaseModel | None) -> OutboundPolicy:
    if config is None:
        return OutboundPolicy()
    try:
        return kind.outbound(config)
    except Exception:
        return OutboundPolicy()


def outbound_out(policy: OutboundPolicy) -> dict[str, Any]:
    return {
        "hosts": sorted(policy.http_hosts),
        "endpoints": sorted(f"{h}:{p}" for h, p in policy.tcp_endpoints),
        "dns_servers": sorted(policy.dns_servers),
        "dynamic": policy.dynamic,
    }


def stored_config_model(kind: ConnectorKind, inst: ConnectorInstance) -> BaseModel | None:
    model, errors = validate_config(kind, inst.config or {})
    return None if errors else model


# ---------------------------------------------------------------------------
# Schedule mirror
# ---------------------------------------------------------------------------


async def sync_schedule(session: AsyncSession, inst: ConnectorInstance | None, instance_id: str) -> None:
    key = schedule_key(instance_id)
    row = await session.get(JobSchedule, key)
    if inst is None or not inst.schedule:
        if row is not None:
            await session.delete(row)
        return
    if row is None:
        row = JobSchedule(
            key=key,
            job_id="core.connector-run",
            owner_kind="connector",
            owner_id=inst.id,
            cron=inst.schedule,
            default_cron=None,
            timezone=inst.timezone,
            payload={"instance_id": inst.id},
            enabled=inst.enabled,
            updated_at=clock.now(),
        )
        session.add(row)
        compute_next(row)
        return
    changed = (row.cron, row.timezone, row.enabled) != (inst.schedule, inst.timezone, inst.enabled)
    row.cron = inst.schedule
    row.timezone = inst.timezone
    row.enabled = inst.enabled
    if changed or (row.enabled and row.next_run_at is None):
        row.updated_at = clock.now()
        compute_next(row)


# ---------------------------------------------------------------------------
# History helpers
# ---------------------------------------------------------------------------


def _flatten(prefix: str, value: Any, out: dict[str, Any]) -> None:
    if isinstance(value, dict) and value:
        for k, v in value.items():
            _flatten(f"{prefix}.{k}", v, out)
    else:
        out[prefix] = value


def snapshot(inst: ConnectorInstance, secret_names: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "kind": inst.kind,
        "name": inst.name,
        "description": inst.description,
        "enabled": inst.enabled,
        "mode": inst.mode,
        "schedule": inst.schedule,
        "timezone": inst.timezone,
        "stale_after_runs": inst.stale_after_runs,
        "stale_guard_percent": inst.stale_guard_percent,
        "timeout_seconds": inst.timeout_seconds,
        "match_rules": inst.match_rules,
    }
    _flatten("config", inst.config or {}, out)
    for name in secret_names:
        out[f"secrets.{name}"] = "set"
    return out


def _event(name: str, ctx: AuthContext, inst_id: str, kind: str) -> events.DomainEvent:
    return events.DomainEvent(
        name=name,
        payload={"connector_id": inst_id, "kind": kind},
        actor_id=ctx.principal_id,
        source=ctx.source,
    )


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------


async def get_instance(
    session: AsyncSession, instance_id: str, *, for_update: bool = False
) -> ConnectorInstance:
    stmt = select(ConnectorInstance).where(ConnectorInstance.id == instance_id)
    if for_update:
        stmt = stmt.with_for_update()
    inst = (await session.scalars(stmt)).first()
    if inst is None:
        raise NotFound(f"connector {instance_id!r} not found")
    return inst


def _merge_secrets(
    kind: ConnectorKind, current: Mapping[str, str], patch: Mapping[str, Any] | None
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    merged = dict(current)
    errors: list[dict[str, Any]] = []
    if not patch:
        return merged, errors
    allowed = set(kind.secrets_model.model_fields) if kind.secrets_model is not None else set()
    for name, value in patch.items():
        if name not in allowed:
            errors.append({"field": f"secrets.{name}", "message": "unknown secret"})
        elif value is None:
            merged.pop(name, None)
        elif not isinstance(value, str):
            errors.append({"field": f"secrets.{name}", "message": "must be a string"})
        else:
            merged[name] = value
    return merged, errors


def _secret_errors(kind: ConnectorKind, values: Mapping[str, str]) -> list[dict[str, Any]]:
    if kind.secrets_model is None:
        return []
    try:
        kind.secrets_model.model_validate(dict(values))
    except ValidationError as exc:
        return _pyd_errors(exc, "secrets")
    return []


async def create_instance(
    rt: Runtime, session: AsyncSession, ctx: AuthContext, data: Mapping[str, Any]
) -> ConnectorInstance:
    """``data`` follows ``ConnectorCreate``. Caller checks permission and re-authentication."""
    mm = rt.modules
    reg = await get_registry(session)
    errors: list[dict[str, Any]] = []
    instance_id = str(data.get("id") or "")
    if not SLUG.match(instance_id):
        errors.append({"field": "id", "message": "must match ^[a-z][a-z0-9_-]{1,62}$"})
    name = " ".join(str(data.get("name") or "").split())
    if not 1 <= len(name) <= 200:
        errors.append({"field": "name", "message": "must be 1 to 200 characters"})
    kind_key = str(data.get("kind") or "")
    kind = kinds.get_kind(mm, kind_key)
    if kind is None or not kinds.available(mm, kind_key):
        errors.append({"field": "kind", "message": f"connector kind {kind_key!r} is not available"})
        raise ValidationFailed("invalid connector", errors=errors)
    mode = data.get("mode") or "apply"
    if mode not in ("apply", "propose"):
        errors.append({"field": "mode", "message": "must be apply or propose"})
    config_model, config_errors = validate_config(kind, data.get("config") or {})
    errors += config_errors
    secrets, secret_errors = _merge_secrets(kind, {}, data.get("secrets"))
    errors += secret_errors or _secret_errors(kind, secrets)
    errors += validate_match_rules(reg, kind, data.get("match_rules"))
    schedule = data["schedule"] if "schedule" in data else kind.default_schedule
    timezone = data.get("timezone") or rt.settings.timezone
    errors += _check_schedule(schedule, timezone)
    errors += _check_numbers(data)
    if config_model is not None and not errors:
        errors += await kind_checks(session, ctx, kind, config_model)
    if errors:
        raise ValidationFailed("invalid connector", errors=errors)
    if await session.get(ConnectorInstance, instance_id) is not None:
        raise Conflict(
            f"connector {instance_id!r} already exists", errors=[{"field": "id", "message": "taken"}]
        )
    if await _name_taken(session, name, None):
        raise Conflict("a connector with this name exists", errors=[{"field": "name", "message": "taken"}])
    now = clock.now()
    if not (config_model is not None):
        raise RuntimeError("internal invariant violated")
    inst = ConnectorInstance(
        id=instance_id,
        kind=kind_key,
        name=name,
        description=str(data.get("description") or ""),
        enabled=bool(data.get("enabled", True)),
        mode=mode,
        config=dump_config(config_model),
        schedule=cron.validate(schedule) if schedule else None,
        timezone=timezone,
        stale_after_runs=data.get("stale_after_runs", DEFAULT_STALE_AFTER),
        stale_guard_percent=data.get("stale_guard_percent", DEFAULT_GUARD),
        timeout_seconds=int(data.get("timeout_seconds") or kind.default_timeout),
        match_rules=data.get("match_rules"),
        created_at=now,
        created_by=ctx.principal_id,
        updated_at=now,
        updated_by=ctx.principal_id,
        version=1,
    )
    store_secrets(rt, inst, secrets)
    session.add(inst)
    await session.flush()
    await sync_schedule(session, inst, inst.id)
    snap = snapshot(inst, sorted(secrets))
    await history.record(
        session,
        ctx,
        entity_type="connector",
        entity_id=inst.id,
        action="created",
        severity="high",
        diff={k: {"old": None, "new": v} for k, v in snap.items() if v not in (None, "", {})},
        context={"connector_id": inst.id},
    )
    events.stage(session, _event("connector.created", ctx, inst.id, inst.kind))
    return inst


async def patch_instance(
    rt: Runtime,
    session: AsyncSession,
    ctx: AuthContext,
    inst: ConnectorInstance,
    expected_version: int | None,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply ``ConnectorPatch``; returns the history diff (empty: nothing changed)."""
    if expected_version is not None and inst.version != expected_version:
        raise Conflict(
            f"version mismatch: connector is at version {inst.version}, "
            f"request was based on {expected_version}",
            current_version=inst.version,
            code="version_conflict",
        )
    errors: list[dict[str, Any]] = []
    for key in ("id", "kind"):
        if key in data and data[key] != getattr(inst, key):
            errors.append({"field": key, "message": "cannot be changed"})
    mm = rt.modules
    kind = kinds.get_kind(mm, inst.kind)
    available = kind is not None and kinds.available(mm, inst.kind)
    if not available and any(k in data for k in SENSITIVE_FIELDS):
        raise Conflict(
            "the connector kind is unavailable; config, secrets and match rules cannot change",
            code="kind_unavailable",
        )
    reg = await get_registry(session)
    current_secrets = load_secrets(rt, inst) if kind is not None else {}
    before = snapshot(inst, sorted(current_secrets))
    new_secrets = current_secrets
    config_model = None
    if "name" in data:
        name = " ".join(str(data.get("name") or "").split())
        if not 1 <= len(name) <= 200:
            errors.append({"field": "name", "message": "must be 1 to 200 characters"})
        elif await _name_taken(session, name, inst.id):
            raise Conflict(
                "a connector with this name exists", errors=[{"field": "name", "message": "taken"}]
            )
    if "mode" in data and data["mode"] not in ("apply", "propose"):
        errors.append({"field": "mode", "message": "must be apply or propose"})
    if kind is not None and "config" in data:
        config_model, cerr = validate_config(kind, data.get("config") or {})
        errors += cerr
    if kind is not None and "secrets" in data:
        new_secrets, serr = _merge_secrets(kind, current_secrets, data.get("secrets"))
        errors += serr or _secret_errors(kind, new_secrets)
    if kind is not None and "match_rules" in data:
        errors += validate_match_rules(reg, kind, data.get("match_rules"))
    errors += _check_schedule(data.get("schedule"), data.get("timezone"))
    errors += _check_numbers(data)
    if config_model is not None and kind is not None and not errors:
        errors += await kind_checks(session, ctx, kind, config_model)
    if errors:
        raise ValidationFailed("invalid connector", errors=errors)
    if "name" in data:
        inst.name = " ".join(str(data["name"]).split())
    for key in (
        "description",
        "enabled",
        "mode",
        "stale_after_runs",
        "stale_guard_percent",
        "timeout_seconds",
    ):
        if key in data:
            value = data[key]
            if key == "description":
                value = str(value or "")
            if key == "enabled":
                value = bool(value)
            setattr(inst, key, value)
    if "schedule" in data:
        inst.schedule = cron.validate(data["schedule"]) if data["schedule"] else None
    if data.get("timezone"):
        inst.timezone = str(data["timezone"])
    if "match_rules" in data:
        inst.match_rules = data["match_rules"]
    if config_model is not None:
        inst.config = dump_config(config_model)
    secrets_changed = new_secrets != current_secrets
    if secrets_changed:
        store_secrets(rt, inst, new_secrets)
    after = snapshot(inst, sorted(new_secrets))
    diff = history.diff_dicts(before, after)
    if not diff and not secrets_changed:
        return {}
    if secrets_changed:
        for name in sorted(set(current_secrets) | set(new_secrets)):
            if current_secrets.get(name) != new_secrets.get(name):
                diff[f"secrets.{name}"] = {
                    "old": "set" if name in current_secrets else None,
                    "new": "set" if name in new_secrets else None,
                }
    inst.version += 1
    inst.updated_at = clock.now()
    inst.updated_by = ctx.principal_id
    await session.flush()
    await sync_schedule(session, inst, inst.id)
    sensitive = any(k.split(".", 1)[0] in (*SENSITIVE_FIELDS, "mode") for k in diff)
    await history.record(
        session,
        ctx,
        entity_type="connector",
        entity_id=inst.id,
        action="updated",
        severity="high" if sensitive else "info",
        diff=diff,
        context={"connector_id": inst.id},
    )
    events.stage(session, _event("connector.updated", ctx, inst.id, inst.kind))
    return diff


async def delete_instance(
    rt: Runtime, session: AsyncSession, ctx: AuthContext, inst: ConnectorInstance
) -> None:
    active = await session.scalar(
        select(ConnectorRun.id)
        .where(ConnectorRun.instance_id == inst.id, ConnectorRun.status.in_(ACTIVE_RUN))
        .limit(1)
    )
    if active is not None:
        raise Conflict("a run of this connector is queued or running", run_id=active, code="run_active")
    names: list[str] = []
    try:
        names = sorted(load_secrets(rt, inst))
    except crypto.DecryptionError:
        names = []
    snap = snapshot(inst, names)
    instance_id, kind = inst.id, inst.kind
    await sync_schedule(session, None, instance_id)
    await session.execute(delete(ConnectorProposal).where(ConnectorProposal.instance_id == instance_id))
    await session.delete(inst)
    await session.flush()
    await history.record(
        session,
        ctx,
        entity_type="connector",
        entity_id=instance_id,
        action="deleted",
        severity="high",
        diff={k: {"old": v, "new": None} for k, v in snap.items() if v not in (None, "", {})},
        context={"connector_id": instance_id},
    )
    events.stage(session, _event("connector.deleted", ctx, instance_id, kind))


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------


async def instances_out(
    rt: Runtime, session: AsyncSession, rows: Sequence[ConnectorInstance]
) -> list[dict[str, Any]]:
    from assetra.core.connectors.runs import run_summary
    from assetra.core.jobs.service import principal_refs

    if not rows:
        return []
    ids = [r.id for r in rows]
    mm = rt.modules
    stats: dict[str, dict[str, int]] = {i: {"links": 0, "stale": 0, "open_proposals": 0} for i in ids}
    for iid, stale, count in (
        await session.execute(
            select(ConnectorLink.instance_id, ConnectorLink.stale, func.count())
            .where(ConnectorLink.instance_id.in_(ids))
            .group_by(ConnectorLink.instance_id, ConnectorLink.stale)
        )
    ).all():
        stats[iid]["links"] += int(count)
        if stale:
            stats[iid]["stale"] += int(count)
    for iid, count in (
        await session.execute(
            select(ConnectorProposal.instance_id, func.count())
            .where(ConnectorProposal.instance_id.in_(ids), ConnectorProposal.status == "open")
            .group_by(ConnectorProposal.instance_id)
        )
    ).all():
        stats[iid]["open_proposals"] = int(count)
    schedules = {
        s.owner_id: s
        for s in (
            await session.scalars(
                select(JobSchedule).where(JobSchedule.key.in_([schedule_key(i) for i in ids]))
            )
        ).all()
    }
    refs = await principal_refs(session, [p for r in rows for p in (r.created_by, r.updated_by)])
    out = []
    for inst in rows:
        last = (
            await session.scalars(
                select(ConnectorRun)
                .where(ConnectorRun.instance_id == inst.id, ConnectorRun.status.not_in(ACTIVE_RUN))
                .order_by(ConnectorRun.queued_at.desc(), ConnectorRun.id.desc())
                .limit(1)
            )
        ).first()
        active = (
            await session.scalars(
                select(ConnectorRun)
                .where(ConnectorRun.instance_id == inst.id, ConnectorRun.status.in_(ACTIVE_RUN))
                .order_by(ConnectorRun.queued_at.desc())
                .limit(1)
            )
        ).first()
        last_success = await session.scalar(
            select(func.max(ConnectorRun.finished_at)).where(
                ConnectorRun.instance_id == inst.id,
                ConnectorRun.dry_run.is_(False),
                ConnectorRun.status.in_(("succeeded", "completed_with_errors")),
            )
        )
        kind = kinds.get_kind(mm, inst.kind)
        available = kind is not None and kinds.available(mm, inst.kind)
        try:
            secret_names = sorted(load_secrets(rt, inst))
        except crypto.DecryptionError:
            secret_names = []
        policy = policy_of(kind, stored_config_model(kind, inst)) if kind is not None else OutboundPolicy()
        sch = schedules.get(inst.id)
        out.append(
            {
                "id": inst.id,
                "kind": inst.kind,
                "kind_name": kind.name if kind is not None else inst.kind,
                "kind_available": available,
                "module": kinds.module_of(mm, inst.kind) or "",
                "name": inst.name,
                "description": inst.description,
                "enabled": inst.enabled,
                "mode": inst.mode,
                "schedule": inst.schedule,
                "timezone": inst.timezone,
                "next_run_at": sch.next_run_at if sch is not None and inst.enabled and available else None,
                "stale_after_runs": inst.stale_after_runs,
                "stale_guard_percent": inst.stale_guard_percent,
                "timeout_seconds": inst.timeout_seconds,
                "match_rules": inst.match_rules,
                "effective_match_rules": kinds.effective_match_rules(kind, inst.match_rules) if kind else {},
                "config": dict(inst.config or {}),
                "secrets_set": secret_names,
                "outbound": outbound_out(policy),
                "last_run": run_summary(last),
                "last_success_at": last_success,
                "active_run": run_summary(active),
                "stats": stats[inst.id],
                "created_at": inst.created_at,
                "created_by": refs.get(inst.created_by) if inst.created_by else None,
                "updated_at": inst.updated_at,
                "updated_by": refs.get(inst.updated_by) if inst.updated_by else None,
                "version": inst.version,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Connection test
# ---------------------------------------------------------------------------


async def test_connection(
    rt: Runtime,
    session: AsyncSession,
    ctx: AuthContext,
    kind_key: str,
    config: Mapping[str, Any],
    secrets: Mapping[str, Any] | None,
    *,
    inst: ConnectorInstance | None = None,
) -> dict[str, Any]:
    mm = rt.modules
    kind = kinds.get_kind(mm, kind_key)
    if kind is None or not kinds.available(mm, kind_key):
        raise Conflict(f"connector kind {kind_key!r} is not available", code="kind_unavailable")
    if not kind.supports_test:
        raise Conflict(
            f"connector kind {kind_key!r} does not support connection tests", code="test_unsupported"
        )
    current = load_secrets(rt, inst) if inst is not None else {}
    merged, errors = _merge_secrets(kind, current, secrets)
    config_model, cerr = validate_config(kind, config)
    errors += cerr
    if not errors:
        errors += _secret_errors(kind, merged)
    if errors:
        raise ValidationFailed("invalid connector", errors=errors)
    if not (config_model is not None):
        raise RuntimeError("internal invariant violated")
    secret_obj = secrets_model(kind, merged)
    log = RunLog(now=clock.now)
    rctx = RunContext(
        rt=rt,
        instance_id=inst.id if inst is not None else "",
        instance_name=inst.name if inst is not None else "",
        run_id=None,
        dry_run=True,
        now=clock.now(),
        policy=policy_of(kind, config_model),
        log=log,
    )
    started = time.monotonic()
    out: dict[str, Any]
    try:
        async with asyncio.timeout(TEST_TIMEOUT):
            result = await kind.test(rctx, config_model, secret_obj)
        out = {"ok": result.ok, "message": result.message[:500], "details": result.details}
    except TimeoutError:
        out = {"ok": False, "message": f"test timed out after {TEST_TIMEOUT}s", "details": []}
    except OutboundRefused as exc:
        out = {"ok": False, "message": f"refused: {exc}"[:500], "details": []}
    except Exception as exc:
        out = {"ok": False, "message": f"{type(exc).__name__}: {exc}"[:500], "details": []}
    finally:
        await rctx.aclose()
    out["duration_ms"] = int((time.monotonic() - started) * 1000)
    out["details"] = [{"label": str(a), "value": str(b)[:500]} for a, b in out["details"]]
    if inst is not None:
        await history.record(
            session,
            ctx,
            entity_type="connector",
            entity_id=inst.id,
            action="tested",
            diff={"ok": out["ok"]},
            context={"connector_id": inst.id},
        )
    return out
