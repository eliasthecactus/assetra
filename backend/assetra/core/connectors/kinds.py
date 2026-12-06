"""Connector kinds contributed by modules: lookup, availability, schemas and the API representation."""

from __future__ import annotations

from typing import Any

from assetra.core.connectors.schema import SchemaError, normalise_model
from assetra.core.connectors.sdk import ConnectorKind, Target
from assetra.core.errors import NotFound
from assetra.core.modules import ModuleManager
from assetra.core.types.registry import TypeRegistry

_objects: dict[type[ConnectorKind], ConnectorKind] = {}
_schemas: dict[type[ConnectorKind], tuple[dict[str, Any], dict[str, Any] | None]] = {}


def kind_class(mm: ModuleManager, key: str) -> tuple[str, type[ConnectorKind]] | None:
    return mm.kinds.get(key)


def get_kind(mm: ModuleManager, key: str) -> ConnectorKind | None:
    entry = mm.kinds.get(key)
    if entry is None:
        return None
    cls = entry[1]
    obj = _objects.get(cls)
    if obj is None:
        obj = cls()
        _objects[cls] = obj
    return obj


def require_kind(mm: ModuleManager, key: str) -> ConnectorKind:
    kind = get_kind(mm, key)
    if kind is None:
        raise NotFound(f"connector kind {key!r} not found")
    return kind


def module_of(mm: ModuleManager, key: str) -> str | None:
    entry = mm.kinds.get(key)
    return entry[0] if entry else None


def available(mm: ModuleManager, key: str) -> bool:
    module = module_of(mm, key)
    return module is not None and mm.owner_enabled(module)


def schemas(kind: ConnectorKind) -> tuple[dict[str, Any], dict[str, Any] | None]:
    cls = type(kind)
    cached = _schemas.get(cls)
    if cached is None:
        config = normalise_model(kind.config_model)
        secrets = None
        if kind.secrets_model is not None:
            secrets = normalise_model(kind.secrets_model)
            for name, prop in (secrets.get("properties") or {}).items():
                if prop.get("type") != "string":
                    raise SchemaError(f"secret {name} of kind {kind.key} must be a string")
                prop["writeOnly"] = True
                prop.setdefault("format", "password")
                prop.pop("default", None)
        cached = (config, secrets)
        _schemas[cls] = cached
    return cached


def check_kinds(mm: ModuleManager) -> None:
    """Fail the start if a kind's schemas cannot be expressed in the subset (module error)."""
    for key in mm.kinds:
        kind = get_kind(mm, key)
        if not (kind is not None):
            raise RuntimeError("internal invariant violated")
        try:
            schemas(kind)
        except SchemaError as exc:
            raise RuntimeError(f"connector kind {key!r} ({module_of(mm, key)}): {exc}") from None


def effective_match_rules(
    kind: ConnectorKind, overrides: dict[str, Any] | None
) -> dict[str, list[list[str]]]:
    out: dict[str, list[list[str]]] = {}
    for t in kind.targets:
        if overrides is not None and t.type_key in overrides:
            out[t.type_key] = [list(r) for r in overrides[t.type_key]]
        else:
            out[t.type_key] = [list(r) for r in t.match_rules]
    return out


def target_out(reg: TypeRegistry, t: Target) -> dict[str, Any]:
    info = reg.types.get(t.type_key)
    return {
        "type_key": t.type_key,
        "type_name": info.name if info else t.type_key,
        "fields": sorted(t.fields),
        "create_only": sorted(t.create_only),
        "match_rules": [list(r) for r in t.match_rules],
        "relations": sorted(t.relations),
    }


def kind_out(mm: ModuleManager, reg: TypeRegistry, key: str) -> dict[str, Any]:
    kind = require_kind(mm, key)
    config_schema, secrets_schema = schemas(kind)
    return {
        "key": kind.key,
        "name": kind.name,
        "description": kind.description,
        "module": module_of(mm, key),
        "version": kind.version,
        "available": available(mm, key),
        "config_schema": config_schema,
        "secrets_schema": secrets_schema,
        "targets": [target_out(reg, t) for t in kind.targets],
        "default_schedule": kind.default_schedule,
        "default_timeout_seconds": kind.default_timeout,
        "supports_test": kind.supports_test,
        "supports_partial": kind.supports_partial,
        "outbound_summary": kind.outbound_summary,
    }
