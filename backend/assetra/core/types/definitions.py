"""Type and relation type definitions as written in module YAML files (also used by the designer)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from assetra.core.types.fields import FIELD_NAME_RE, RESERVED_FIELD_NAMES, FieldDef

KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,62}")
STATUS_MAX_LENGTH = 40  # Asset.status is String(40)
STATUS_RE = re.compile(r"[a-z][a-z0-9_]*")
DEFAULT_STATUSES = ["planned", "in_stock", "in_use", "in_repair", "retired", "disposed"]
Cardinality = Literal["one_to_one", "one_to_many", "many_to_one", "many_to_many"]
BUILTIN_DIR = Path(__file__).parent / "builtin"


def check_key(value: str) -> str:
    if not KEY_RE.fullmatch(value):
        raise ValueError("must match ^[a-z][a-z0-9_]{0,62}$")
    return value


def check_fields(fields: dict[str, FieldDef]) -> dict[str, FieldDef]:
    for name in fields:
        if not FIELD_NAME_RE.fullmatch(name):
            raise ValueError(f"field name {name!r} must match ^[a-z][a-z0-9_]{{0,62}}$")
        if name in RESERVED_FIELD_NAMES:
            raise ValueError(f"field name {name!r} is reserved for a core asset field")
    return fields


def status_errors(statuses: list[str]) -> list[str]:
    """Problems with a lifecycle status list (empty list = valid)."""
    if not statuses:
        return ["statuses must not be empty"]
    errors = []
    if len(set(statuses)) != len(statuses):
        errors.append("statuses must be unique")
    for s in statuses:
        if len(s) > STATUS_MAX_LENGTH:
            errors.append(f"status {s!r} is longer than {STATUS_MAX_LENGTH} characters")
        elif not STATUS_RE.fullmatch(s):
            errors.append(f"status {s!r} must match ^[a-z][a-z0-9_]{{0,39}}$")
    return errors


def check_statuses(statuses: list[str] | None) -> list[str] | None:
    if statuses is None:
        return None
    errors = status_errors(statuses)
    if errors:
        raise ValueError("; ".join(errors))
    return statuses


class TypeDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    parent: str | None = None
    icon: str = "box"
    abstract: bool = False
    statuses: list[str] | None = None
    fields: dict[str, FieldDef] = Field(default_factory=dict)

    @field_validator("key", "parent")
    @classmethod
    def _key(cls, v: str | None) -> str | None:
        return v if v is None else check_key(v)

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: dict[str, FieldDef]) -> dict[str, FieldDef]:
        return check_fields(v)

    @field_validator("statuses")
    @classmethod
    def _statuses(cls, v: list[str] | None) -> list[str] | None:
        return check_statuses(v)

    def stored_schema(self) -> dict[str, Any]:
        # JSONB (PostgreSQL) does not keep object key order, so declaration order is stored explicitly.
        return {
            "fields": {k: f.to_json() for k, f in self.fields.items()},
            "field_order": list(self.fields),
            "statuses": self.statuses,
        }


class RelationDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str = Field(min_length=1, max_length=200)
    inverse_name: str = Field(min_length=1, max_length=200)
    from_types: list[str] = Field(default_factory=list)
    to_types: list[str] = Field(default_factory=list)
    cardinality: Cardinality = "many_to_many"
    propagates_protection: bool = False

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:
        return check_key(v)


def _load_yaml(path: Path) -> Any:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_type_files(paths: list[Path]) -> list[TypeDefinition]:
    """Each file holds one type (mapping) or several (``types:`` list)."""
    out: list[TypeDefinition] = []
    for path in paths:
        data = _load_yaml(path)
        items = data["types"] if isinstance(data, dict) and "types" in data else [data]
        for item in items:
            try:
                out.append(TypeDefinition.model_validate(item))
            except ValidationError as exc:
                raise RuntimeError(f"invalid asset type definition in {path}: {exc}") from exc
    return out


def load_relation_files(paths: list[Path]) -> list[RelationDefinition]:
    """``relations.yaml``: mapping ``key: {name, inverse_name, ...}``."""
    out: list[RelationDefinition] = []
    for path in paths:
        data = _load_yaml(path) or {}
        for key, item in (data.get("relations") or data).items():
            try:
                out.append(RelationDefinition.model_validate({"key": key, **item}))
            except ValidationError as exc:
                raise RuntimeError(f"invalid relation type {key!r} in {path}: {exc}") from exc
    return out


def builtin_type_files() -> list[Path]:
    return sorted((BUILTIN_DIR / "types").glob("*.yaml"))


def builtin_relation_files() -> list[Path]:
    return [BUILTIN_DIR / "relations.yaml"]
