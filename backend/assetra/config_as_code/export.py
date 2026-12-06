"""Export the current custom configuration as an ``assetra.yaml`` that applies without changes.

Secrets are never exported: an auth source with a client secret gets a ``${<ID>_CLIENT_SECRET}``
placeholder. Literal ``${`` in exported strings is escaped as ``$${``.
"""

from __future__ import annotations

import re
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra import __version__
from assetra.config_as_code.loader import ORG_UNIT_SEPARATOR
from assetra.core.auth import oidc, store
from assetra.core.db import utcnow
from assetra.core.models import AuthSource, OrgUnit, Role, Tag
from assetra.core.rbac import Scope
from assetra.core.runtime import Runtime
from assetra.core.types.registry import get_registry


def secret_placeholder(source_id: str) -> str:
    return "${" + re.sub(r"[^A-Z0-9]", "_", source_id.upper()) + "_CLIENT_SECRET}"


def _escape(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("${", "$${")
    if isinstance(value, list):
        return [_escape(v) for v in value]
    if isinstance(value, dict):
        return {k: _escape(v) for k, v in value.items()}
    return value


async def _org_unit_paths(db: AsyncSession, warnings: list[str]) -> tuple[dict[str, str], list[OrgUnit]]:
    """Path per org unit id. Units whose name contains the separator (and their children) are skipped."""
    units = {u.id: u for u in (await db.scalars(select(OrgUnit))).all()}
    paths: dict[str, str | None] = {}

    def path_of(unit_id: str, seen: tuple[str, ...] = ()) -> str | None:
        if unit_id in paths:
            return paths[unit_id]
        unit = units[unit_id]
        result: str | None
        if ORG_UNIT_SEPARATOR in unit.name or unit_id in seen:
            result = None
        elif unit.parent_id is None or unit.parent_id not in units:
            result = unit.name
        else:
            parent = path_of(unit.parent_id, (*seen, unit_id))
            result = None if parent is None else f"{parent}{ORG_UNIT_SEPARATOR}{unit.name}"
        paths[unit_id] = result
        return result

    exported: list[OrgUnit] = []
    for unit_id, unit in units.items():
        if path_of(unit_id) is None:
            warnings.append(
                f"org unit {unit.name!r} ({unit_id}) skipped: '/' in its name or in a parent's name"
            )
        else:
            exported.append(unit)
    known = {k: v for k, v in paths.items() if v is not None}
    exported.sort(key=lambda u: (known[u.id].count(ORG_UNIT_SEPARATOR), known[u.id].lower()))
    return known, exported


def _scope(raw: dict[str, Any] | None, unit_paths: dict[str, str]) -> dict[str, Any] | None:
    scope = Scope.from_json(raw)
    if scope is None:
        return None
    data = scope.to_json()
    data["org_units"] = [unit_paths.get(u, u) for u in data["org_units"]]
    return {k: v for k, v in data.items() if v}


async def export_config(rt: Runtime) -> tuple[dict[str, Any], list[str]]:
    """The configuration document and warnings about objects that could not be exported."""
    warnings: list[str] = []
    mm = rt.modules
    async with rt.db.sessionmaker() as db:
        reg = await get_registry(db)
        doc: dict[str, Any] = {"version": 1}
        doc["settings"] = _escape((await store.auth_settings(db, rt.settings)).as_dict())
        doc["modules"] = {mid: mm.is_enabled(mid) for mid in mm.dependency_order()}

        unit_paths, units = await _org_unit_paths(db, warnings)

        types: list[dict[str, Any]] = []
        for key in reg.tree_order():
            info = reg.types[key]
            if not info.enabled:
                continue
            if info.module is None:
                entry: dict[str, Any] = {
                    "key": info.key,
                    "name": info.name,
                    "description": info.description,
                    "icon": info.icon,
                }
                if info.parent_key:
                    entry["parent_key"] = info.parent_key
                entry["is_abstract"] = info.is_abstract
                entry["fields"] = {n: f.to_json() for n, f in info.fields.items()}
                if info.statuses is not None:
                    entry["statuses"] = list(info.statuses)
                types.append(entry)
            elif info.custom_fields:
                types.append(
                    {
                        "key": info.key,
                        "custom_fields": {n: f.to_json() for n, f in info.custom_fields.items()},
                    }
                )
        relation_types = [
            {
                "key": r.key,
                "name": r.name,
                "inverse_name": r.inverse_name,
                "from_types": list(r.from_types),
                "to_types": list(r.to_types),
                "cardinality": r.cardinality,
                "propagates_protection": r.propagates_protection,
            }
            for r in sorted(reg.relation_types.values(), key=lambda r: r.key)
            if r.module is None
        ]
        if types:
            doc["types"] = _escape(types)
        if relation_types:
            doc["relation_types"] = _escape(relation_types)

        org_units = []
        for unit in units:
            path = unit_paths[unit.id]
            entry = {"name": unit.name, "kind": unit.kind}
            if ORG_UNIT_SEPARATOR in path:
                entry["parent"] = path.rsplit(ORG_UNIT_SEPARATOR, 1)[0]
            org_units.append(entry)
        if org_units:
            doc["org_units"] = _escape(org_units)

        tags = []
        for tag in sorted((await db.scalars(select(Tag))).all(), key=lambda t: t.name.lower()):
            item: dict[str, Any] = {"name": tag.name, "colour": tag.colour}
            if tag.scope is not None:
                item["scope"] = tag.scope
            tags.append(item)
        if tags:
            doc["tags"] = _escape(tags)

        roles = [
            {
                "key": r.key,
                "name": r.name,
                "description": r.description,
                "permissions": list(r.permissions or []),
            }
            for r in (await db.scalars(select(Role).where(Role.builtin.is_(False)).order_by(Role.key))).all()
        ]
        if roles:
            doc["roles"] = _escape(roles)

        sources = []
        for src in (await db.scalars(select(AuthSource).order_by(AuthSource.id))).all():
            cfg = src.config or {}
            preset = oidc.PRESETS.get(src.preset, oidc.PRESETS["generic"])
            mapping = []
            for rule in src.role_mapping or []:
                out = {
                    "claim": rule.get("claim"),
                    "value": rule.get("value"),
                    "role_key": rule.get("role_key"),
                }
                scope = _scope(rule.get("scope"), unit_paths)
                if scope:
                    out["scope"] = scope
                mapping.append(out)
            source: dict[str, Any] = _escape(
                {
                    "id": src.id,
                    "name": src.name,
                    "preset": src.preset,
                    "enabled": src.enabled,
                    "issuer": str(cfg.get("issuer", "")),
                    "client_id": str(cfg.get("client_id", "")),
                }
            )
            if src.secret_enc:
                source["client_secret"] = secret_placeholder(src.id)
            source.update(
                _escape(
                    {
                        "scopes": list(cfg.get("scopes") or preset["scopes"]),
                        "groups_claim": str(cfg.get("groups_claim") or preset["groups_claim"]),
                        "role_mapping": mapping,
                        "jit_provisioning": src.jit_provisioning,
                    }
                )
            )
            sources.append(source)
        if sources:
            doc["auth_sources"] = sources

        connectors = await _connectors(rt, db, warnings)
        if connectors:
            doc["connectors"] = connectors
    return doc, warnings


def connector_secret_placeholder(instance_id: str, secret: str) -> str:
    def norm(v: str) -> str:
        return re.sub(r"[^A-Z0-9]", "_", v.upper())

    return "${CONNECTOR_" + norm(instance_id) + "_" + norm(secret) + "}"


async def _connectors(rt: Runtime, db: AsyncSession, warnings: list[str]) -> list[dict[str, Any]]:
    from assetra.core import crypto
    from assetra.core.connectors import instances
    from assetra.core.models import ConnectorInstance

    out: list[dict[str, Any]] = []
    for inst in (await db.scalars(select(ConnectorInstance).order_by(ConnectorInstance.id))).all():
        entry: dict[str, Any] = _escape(
            {
                "id": inst.id,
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
            }
        )
        if inst.match_rules is not None:
            entry["match_rules"] = _escape(inst.match_rules)
        entry["config"] = _escape(dict(inst.config or {}))
        try:
            names = sorted(instances.load_secrets(rt, inst))
        except crypto.DecryptionError:
            warnings.append(f"connector {inst.id}: stored secrets cannot be decrypted; secrets not exported")
            names = []
        if names:
            entry["secrets"] = {n: connector_secret_placeholder(inst.id, n) for n in names}
        out.append(entry)
    return out


def export_yaml(doc: dict[str, Any]) -> str:
    header = (
        f"# Assetra configuration as code, exported {utcnow().strftime('%Y-%m-%d %H:%M')} UTC "
        f"from Assetra {__version__}.\n"
        "# Secrets are not exported: set the ${...} variables (or use ${file:/path}) before applying.\n"
    )
    return header + yaml.safe_dump(
        doc, sort_keys=False, allow_unicode=True, default_flow_style=False, width=110
    )
