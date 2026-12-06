"""Read, interpolate and statically validate ``assetra.yaml`` (no database access).

Pipeline: bytes → ``yaml.safe_load`` → ``${...}`` interpolation of string values → schema validation. The
schema mirrors the admin API payload models (and reuses them), with unknown keys rejected everywhere.
Checks that need the database (permissions, module ids, type references, whether an object exists and
thus which fields are required) run when the file is applied, see ``apply.py``.

Error messages name the YAML path of the offending value (``auth_sources[0].issuer``) and never contain
values, so secrets cannot leak into logs.
"""

from __future__ import annotations

import hashlib
import os
import re
import types
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from assetra.api.schemas.assets import OrgUnitKind, TagCreate, TagPatch
from assetra.api.schemas.auth import (
    AdminSettingsPatch,
    AuthSourceCreate,
    AuthSourcePatch,
    RoleCreate,
    RolePatch,
)
from assetra.api.schemas.connectors import ConnectorCreate, ConnectorPatch
from assetra.api.schemas.types import RelationTypeCreate, RelationTypePatch, TypeCreate, TypePatch
from assetra.core.types.definitions import check_key

SECTIONS = (
    "settings",
    "modules",
    "auth_sources",
    "roles",
    "org_units",
    "tags",
    "types",
    "relation_types",
    "connectors",
)
LIST_SECTIONS = ("auth_sources", "roles", "org_units", "tags", "types", "relation_types", "connectors")
ORG_UNIT_SEPARATOR = "/"

Problem = tuple[str, str]


class ConfigError(Exception):
    """``assetra.yaml`` cannot be loaded or applied. ``problems``: (YAML path, message) pairs."""

    def __init__(self, problems: list[Problem], *, source: str | None = None) -> None:
        self.problems = problems
        self.source = source
        super().__init__(self.render())

    def with_source(self, source: str) -> ConfigError:
        return ConfigError(self.problems, source=source)

    def render(self) -> str:
        head = f"{self.source or 'assetra.yaml'} is invalid"
        lines = [f"  {path}: {message}" if path else f"  {message}" for path, message in self.problems]
        return head + (":\n" + "\n".join(lines) if lines else "")


def join(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    return f"{path}.{key}" if path else key


def field_path(prefix: str, dotted: str | None) -> str:
    """``role_mapping.0.scope`` (service error field) → ``<prefix>.role_mapping[0].scope``."""
    path = prefix
    for part in (dotted or "").split("."):
        if part:
            path = join(path, int(part) if part.isdigit() else part)
    return path


def pydantic_problems(exc: ValidationError, prefix: str, *, skip_extra: bool = False) -> list[Problem]:
    out: list[Problem] = []
    for err in exc.errors(include_input=False, include_url=False, include_context=False):
        if skip_extra and err["type"] == "extra_forbidden":
            continue  # reported (with the allowed keys) by unknown_keys
        path = prefix
        for part in err["loc"]:
            path = join(path, part)
        out.append((path, str(err["msg"]).removeprefix("Value error, ")))
    return out


# ---------------------------------------------------------------------------
# Unknown keys (the API models ignore extra keys; the file must not)
# ---------------------------------------------------------------------------


def _model_fields(models: Iterable[type[BaseModel]]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for model in models:
        for name, info in model.model_fields.items():
            fields.setdefault(name, info.annotation)
    return fields


def unknown_keys(annotation: Any, value: Any, path: str) -> list[Problem]:
    """Keys in ``value`` that ``annotation`` (a model, or containers/unions of models) does not define."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return unknown_keys(get_args(annotation)[0], value, path)
    if origin in (Union, types.UnionType):
        real = [a for a in get_args(annotation) if a is not type(None)]
        return unknown_keys(real[0], value, path) if len(real) == 1 else []
    if origin in (list, tuple, set, frozenset) and isinstance(value, list):
        args = get_args(annotation)
        return (
            [p for i, item in enumerate(value) for p in unknown_keys(args[0], item, join(path, i))]
            if args
            else []
        )
    if origin is dict and isinstance(value, dict):
        args = get_args(annotation)
        return (
            [p for k, v in value.items() for p in unknown_keys(args[1], v, join(path, str(k)))]
            if args
            else []
        )
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return keys_of_models([annotation], value, path)
    return []


def keys_of_models(models: Iterable[type[BaseModel]], value: Any, path: str) -> list[Problem]:
    if not isinstance(value, dict):
        return []
    fields = _model_fields(models)
    problems: list[Problem] = []
    for key, item in value.items():
        if key not in fields:
            problems.append((join(path, str(key)), f"unknown key (allowed: {', '.join(fields)})"))
        else:
            problems += unknown_keys(fields[key], item, join(path, str(key)))
    return problems


# ---------------------------------------------------------------------------
# Interpolation
# ---------------------------------------------------------------------------

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _resolve(ref: str, path: str, base_dir: Path, problems: list[Problem]) -> str:
    if ref.startswith("file:"):
        name = ref[len("file:") :].strip()
        if not name:
            problems.append((path, "'${file:...}' needs a path"))
            return ""
        target = Path(name)
        if not target.is_absolute():
            target = base_dir / target
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
            problems.append((path, f"file {str(target)!r} cannot be read ({reason})"))
            return ""
        if text.endswith("\r\n"):
            return text[:-2]
        return text[:-1] if text.endswith("\n") else text
    if not _ENV_NAME.fullmatch(ref):
        problems.append((path, f"invalid reference '${{{ref}}}' (use ${{NAME}} or ${{file:/path}})"))
        return ""
    value = os.environ.get(ref)
    if value is None:
        problems.append((path, f"environment variable {ref} is not set"))
        return ""
    return value


def interpolate_string(text: str, path: str, base_dir: Path, problems: list[Problem]) -> str:
    """``${NAME}`` → environment variable, ``${file:/path}`` → file content (one trailing newline
    stripped), ``$${`` → literal ``${``. Single pass: substituted values are never interpolated again."""
    if "$" not in text:
        return text
    out: list[str] = []
    i = 0
    while True:
        j = text.find("$", i)
        if j < 0:
            out.append(text[i:])
            break
        out.append(text[i:j])
        if text.startswith("$${", j):
            out.append("${")
            i = j + 3
        elif text.startswith("${", j):
            end = text.find("}", j + 2)
            if end < 0:
                problems.append((path, "unterminated '${' (write '$${' for a literal '${')"))
                out.append(text[j:])
                break
            out.append(_resolve(text[j + 2 : end], path, base_dir, problems))
            i = end + 1
        else:
            out.append("$")
            i = j + 1
    return "".join(out)


def interpolate(value: Any, path: str, base_dir: Path, problems: list[Problem]) -> Any:
    """Interpolate every string value of the parsed document (keys stay as written)."""
    if isinstance(value, str):
        return interpolate_string(value, path, base_dir, problems)
    if isinstance(value, list):
        return [interpolate(v, join(path, i), base_dir, problems) for i, v in enumerate(value)]
    if isinstance(value, dict):
        return {k: interpolate(v, join(path, str(k)), base_dir, problems) for k, v in value.items()}
    return value


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


class ConfigFile(BaseModel):
    """Top level of ``assetra.yaml``; items are checked per section against the API payload models."""

    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    settings: dict[str, Any] | None = None
    modules: dict[str, bool] | None = None
    auth_sources: list[Any] | None = None
    roles: list[Any] | None = None
    org_units: list[Any] | None = None
    tags: list[Any] | None = None
    types: list[Any] | None = None
    relation_types: list[Any] | None = None
    connectors: list[Any] | None = None  # since 1.2


class OrgUnitItem(BaseModel):
    """Org units are identified by their path (``parent`` path + ``name``); ids differ per instance."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    kind: OrgUnitKind | None = None
    parent: str | None = Field(default=None, min_length=1, max_length=2000)


@dataclass(frozen=True)
class Item:
    """One entry of a list section: its identity, YAML path and interpolated data."""

    section: str
    index: int
    key: str
    data: dict[str, Any]

    @property
    def path(self) -> str:
        return f"{self.section}[{self.index}]"


@dataclass
class LoadedConfig:
    source: str  # file path (or "<string>")
    sha256: str
    settings: dict[str, Any] = field(default_factory=dict)
    modules: dict[str, bool] = field(default_factory=dict)
    auth_sources: list[Item] = field(default_factory=list)
    roles: list[Item] = field(default_factory=list)
    org_units: list[Item] = field(default_factory=list)
    tags: list[Item] = field(default_factory=list)
    types: list[Item] = field(default_factory=list)
    relation_types: list[Item] = field(default_factory=list)
    connectors: list[Item] = field(default_factory=list)

    def items(self, section: str) -> list[Item]:
        result: list[Item] = getattr(self, section)
        return result

    def managed(self) -> dict[str, list[str]]:
        """Object keys per section that the file declares (the ``managed`` part of the status)."""
        out: dict[str, list[str]] = {"settings": sorted(self.settings), "modules": sorted(self.modules)}
        for section in LIST_SECTIONS:
            out[section] = sorted(item.key for item in self.items(section))
        return out


def org_unit_path(parent: str | None, name: str) -> str:
    parts = split_org_path(parent) if parent else []
    return ORG_UNIT_SEPARATOR.join([*parts, " ".join(name.split())])


def split_org_path(path: str) -> list[str]:
    return [" ".join(p.split()) for p in path.split(ORG_UNIT_SEPARATOR) if p.strip()]


@dataclass(frozen=True)
class _Section:
    key_field: str
    all_models: tuple[type[BaseModel], ...]  # allowed keys = union of their fields
    patch_model: type[BaseModel] | None  # value checks of the non-identity keys (all optional)
    identity: Callable[[str], str]  # validates/normalises the identity value
    fold_case: bool = False  # identities compare case-insensitively (tags, org units)
    extra_keys: tuple[str, ...] = ()  # non-identity keys checked separately (not in patch_model)


def _role_key(v: str) -> str:
    return RoleCreate._key(v)


def _source_id(v: str) -> str:
    return AuthSourceCreate._slug(v)


def _connector_id(v: str) -> str:
    from assetra.core.connectors.instances import SLUG

    if not SLUG.match(v):
        raise ValueError("must match ^[a-z][a-z0-9_-]{1,62}$")
    return v


def _tag_name(v: str) -> str:
    clean = " ".join(v.split())
    if not clean:
        raise ValueError("must not be empty")
    return clean


_SECTIONS: dict[str, _Section] = {
    "auth_sources": _Section("id", (AuthSourceCreate,), AuthSourcePatch, _source_id, extra_keys=("kind",)),
    "roles": _Section("key", (RoleCreate,), RolePatch, _role_key),
    "tags": _Section("name", (TagCreate,), TagPatch, _tag_name, fold_case=True),
    "types": _Section("key", (TypeCreate, TypePatch), TypePatch, check_key, extra_keys=("parent_key",)),
    "relation_types": _Section("key", (RelationTypeCreate,), RelationTypePatch, check_key),
    "connectors": _Section("id", (ConnectorCreate,), ConnectorPatch, _connector_id),
}


def _check_list_section(section: str, raw: list[Any], problems: list[Problem]) -> list[Item]:
    items: list[Item] = []
    seen: dict[str, int] = {}
    for index, entry in enumerate(raw):
        path = f"{section}[{index}]"
        if not isinstance(entry, dict):
            problems.append((path, "must be a mapping"))
            continue
        if section == "org_units":
            key = _check_org_unit(entry, path, problems)
        else:
            key = _check_item(_SECTIONS[section], entry, path, problems)
        if key is None:
            continue
        folded = key.lower() if section in ("tags", "org_units") else key
        if folded in seen:
            problems.append((path, f"duplicate of {section}[{seen[folded]}] ({key!r})"))
            continue
        seen[folded] = index
        items.append(Item(section, index, key, entry))
    return items


def _check_item(spec: _Section, entry: dict[str, Any], path: str, problems: list[Problem]) -> str | None:
    problems += keys_of_models(spec.all_models, entry, path)
    key: str | None = None
    raw_key = entry.get(spec.key_field)
    if not isinstance(raw_key, str) or not raw_key.strip():
        problems.append((join(path, spec.key_field), "required (a non-empty string)"))
    else:
        try:
            key = spec.identity(raw_key)
        except ValueError as exc:
            problems.append((join(path, spec.key_field), str(exc)))
    rest = {k: v for k, v in entry.items() if k != spec.key_field and k not in spec.extra_keys}
    if spec.patch_model is not None:
        try:
            spec.patch_model.model_validate(rest)
        except ValidationError as exc:
            problems += pydantic_problems(exc, path, skip_extra=True)
    if "kind" in spec.extra_keys and entry.get("kind", "oidc") != "oidc":
        problems.append((join(path, "kind"), "only 'oidc' is supported"))
    if "parent_key" in spec.extra_keys and entry.get("parent_key") is not None:
        if not isinstance(entry["parent_key"], str):
            problems.append((join(path, "parent_key"), "must be a type key"))
    return key


def _check_org_unit(entry: dict[str, Any], path: str, problems: list[Problem]) -> str | None:
    try:
        item = OrgUnitItem.model_validate(entry)
    except ValidationError as exc:
        problems += pydantic_problems(exc, path)
        return None
    if ORG_UNIT_SEPARATOR in item.name:
        problems.append(
            (join(path, "name"), f"must not contain {ORG_UNIT_SEPARATOR!r} (it separates path levels)")
        )
        return None
    if item.parent is not None and not split_org_path(item.parent):
        problems.append((join(path, "parent"), "empty path"))
        return None
    return org_unit_path(item.parent, item.name)


def validate_document(doc: Any, *, source: str, sha256: str) -> LoadedConfig:
    """Schema validation of an interpolated document."""
    if not isinstance(doc, dict):
        raise ConfigError(
            [("", "the file must contain a mapping (version: 1, settings: ..., ...)")], source=source
        )
    try:
        top = ConfigFile.model_validate(doc)
    except ValidationError as exc:
        raise ConfigError(pydantic_problems(exc, ""), source=source) from None
    problems: list[Problem] = []
    cfg = LoadedConfig(source=source, sha256=sha256)
    if top.settings:
        problems += keys_of_models([AdminSettingsPatch], top.settings, "settings")
        try:
            settings = AdminSettingsPatch.model_validate(top.settings)
            cfg.settings = settings.model_dump(exclude_unset=True, exclude_none=True)
        except ValidationError as exc:
            problems += pydantic_problems(exc, "settings", skip_extra=True)
    cfg.modules = dict(top.modules or {})
    for section in LIST_SECTIONS:
        raw = getattr(top, section)
        if raw:
            setattr(cfg, section, _check_list_section(section, raw, problems))
    if problems:
        raise ConfigError(problems, source=source)
    return cfg


def parse_config(text: str, *, source: str = "<string>", base_dir: Path | None = None) -> LoadedConfig:
    """Parse, interpolate and validate YAML text (``base_dir`` resolves relative ``${file:...}`` paths)."""
    sha = hashlib.sha256(text.encode()).hexdigest()
    return _parse(text, source=source, sha256=sha, base_dir=base_dir or Path.cwd())


def _parse(text: str, *, source: str, sha256: str, base_dir: Path) -> LoadedConfig:
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError([("", _yaml_message(exc))], source=source) from None
    if doc is None:
        raise ConfigError([("", "the file is empty")], source=source)
    problems: list[Problem] = []
    doc = interpolate(doc, "", base_dir, problems)
    if problems:
        raise ConfigError(problems, source=source)
    return validate_document(doc, source=source, sha256=sha256)


def _yaml_message(exc: yaml.YAMLError) -> str:
    """Position and problem of a YAML syntax error, without echoing the line (it may hold a secret)."""
    if isinstance(exc, yaml.MarkedYAMLError):
        mark = exc.problem_mark
        where = f"line {mark.line + 1}, column {mark.column + 1}: " if mark is not None else ""
        what = " ".join(p for p in (exc.context, exc.problem) if p)
        return f"YAML syntax error at {where}{what or 'invalid YAML'}"
    return "YAML syntax error"


def file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def load_config(path: Path | str) -> LoadedConfig:
    """Read and validate the file at ``path`` (``ConfigError`` on any problem)."""
    path = Path(path)
    source = str(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigError(
            [("", f"cannot read the file ({exc.strerror or type(exc).__name__})")], source=source
        ) from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigError([("", "the file is not valid UTF-8")], source=source) from None
    return _parse(text, source=source, sha256=hashlib.sha256(raw).hexdigest(), base_dir=path.parent)
