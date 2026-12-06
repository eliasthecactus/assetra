"""Turn Pydantic model schemas into the JSON Schema subset of the API contract ("Connector schema format").

``$ref``/``$defs`` are inlined, ``Optional[X]`` becomes ``X`` (not required), titles Pydantic derives
from class names are dropped, objects get ``additionalProperties: false`` and ``x-assetra-*`` hints from
``json_schema_extra`` are kept. Anything the subset cannot express raises ``SchemaError`` (a module error at
start).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

ALLOWED_TYPES = ("object", "array", "string", "integer", "number", "boolean")
FORMATS = (
    "host",
    "fqdn",
    "ip",
    "cidr",
    "uri",
    "email",
    "cron",
    "timezone",
    "asset-ref",
    "textarea",
    "password",
    "pem",
)
_PYDANTIC_FORMATS = {"ipv4": "ip", "ipv6": "ip", "ipvanyaddress": "ip", "ipvanynetwork": "cidr", "uri": "uri"}
_KEEP = (
    "title",
    "description",
    "default",
    "examples",
    "minItems",
    "maxItems",
    "uniqueItems",
    "enum",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "writeOnly",
)
MAX_DEPTH = 4  # root + three levels


class SchemaError(ValueError):
    pass


def normalise_model(model: type[BaseModel]) -> dict[str, Any]:
    raw = model.model_json_schema(mode="validation")
    defs = raw.pop("$defs", {})
    out = _node(raw, defs, path="", depth=0, root=True)
    if out.get("type") != "object":
        raise SchemaError(f"{model.__name__}: the root must be an object")
    return out


def _resolve(node: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        name = str(node["$ref"]).rsplit("/", 1)[-1]
        if name not in defs:
            raise SchemaError(f"unresolvable reference {node['$ref']}")
        merged = dict(defs[name])
        merged.update({k: v for k, v in node.items() if k != "$ref"})
        node = merged
    return node


def _node(
    node: dict[str, Any], defs: dict[str, Any], *, path: str, depth: int, root: bool = False
) -> dict[str, Any]:
    if depth > MAX_DEPTH:
        raise SchemaError(f"{path or 'root'}: nested deeper than three levels")
    own_title = node.get("title") if "$ref" in node else None
    node = _resolve(dict(node), defs)
    if "anyOf" in node:
        options = [o for o in node["anyOf"] if o.get("type") != "null"]
        if len(options) != 1:
            raise SchemaError(f"{path or 'root'}: unions are not supported")
        extra = {k: v for k, v in node.items() if k != "anyOf"}
        if "$ref" in options[0] and "title" in extra:
            own_title = extra["title"]
        node = {**_resolve(dict(options[0]), defs), **extra}
    for bad in ("oneOf", "allOf", "not", "if", "then", "else", "patternProperties", "const", "prefixItems"):
        if bad in node:
            raise SchemaError(f"{path or 'root'}: {bad} is not supported")
    kind = node.get("type")
    if "enum" in node and kind is None:
        kind = "string"
    if kind not in ALLOWED_TYPES:
        raise SchemaError(f"{path or 'root'}: type {kind!r} is not supported")
    out: dict[str, Any] = {"type": kind}
    for key in _KEEP:
        if key in node and node[key] is not None:
            out[key] = node[key]
    if kind == "object":
        out.pop("title", None)  # Pydantic class names are no labels
        if own_title and not root:
            out["title"] = own_title
    fmt = node.get("format")
    if fmt is not None:
        fmt = _PYDANTIC_FORMATS.get(fmt, fmt)
        if fmt not in FORMATS:
            raise SchemaError(f"{path or 'root'}: format {fmt!r} is not supported")
        out["format"] = fmt
    for key, value in node.items():
        if key.startswith("x-assetra-"):
            out[key] = value
    if "enum" in out and kind != "string":
        raise SchemaError(f"{path or 'root'}: enums must be strings")
    if kind == "object":
        props = node.get("properties") or {}
        if not props and node.get("additionalProperties") not in (None, False):
            raise SchemaError(f"{path or 'root'}: free-form objects are not supported")
        out["properties"] = {
            name: _node(p, defs, path=f"{path}.{name}" if path else name, depth=depth + 1)
            for name, p in props.items()
        }
        required = [r for r in node.get("required", []) if r in props]
        if required:
            out["required"] = required
        out["additionalProperties"] = False
    elif kind == "array":
        items = node.get("items")
        if not isinstance(items, dict):
            raise SchemaError(f"{path or 'root'}: arrays need one item schema")
        out["items"] = _node(items, defs, path=f"{path}[]", depth=depth + 1)
        if out["items"]["type"] == "array":
            raise SchemaError(f"{path or 'root'}: arrays of arrays are not supported")
    return out


def validate_subset(schema: dict[str, Any], *, path: str = "", depth: int = 0) -> list[str]:
    """Problems of an already normalised schema against the subset (used by the meta-schema test)."""
    problems: list[str] = []
    allowed = {
        *_KEEP,
        "type",
        "format",
        "properties",
        "required",
        "additionalProperties",
        "items",
    }
    for key in schema:
        if key not in allowed and not key.startswith("x-assetra-"):
            problems.append(f"{path or 'root'}: keyword {key!r} outside the subset")
    if schema.get("type") not in ALLOWED_TYPES:
        problems.append(f"{path or 'root'}: bad type {schema.get('type')!r}")
    if "format" in schema and schema["format"] not in FORMATS:
        problems.append(f"{path or 'root'}: bad format {schema['format']!r}")
    if depth > MAX_DEPTH:
        problems.append(f"{path or 'root'}: too deep")
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False:
            problems.append(f"{path or 'root'}: additionalProperties must be false")
        for name, sub in (schema.get("properties") or {}).items():
            problems += validate_subset(sub, path=f"{path}.{name}" if path else name, depth=depth + 1)
    if schema.get("type") == "array":
        problems += validate_subset(schema.get("items") or {}, path=f"{path}[]", depth=depth + 1)
    return problems
