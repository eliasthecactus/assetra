"""Field definitions and per-type value validation for the JSON ``attributes`` document.

``validate_value`` checks and normalises one API value (JSON types). ``coerce_text`` turns an import cell
(string) into the JSON value first. References (``asset_ref``, ``principal_ref``) are only checked for
syntax here; the asset service verifies that the referenced rows exist.
"""

from __future__ import annotations

import ipaddress
import json
import re
from datetime import UTC, date, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, model_validator

FieldType = Literal[
    "string",
    "text",
    "int",
    "decimal",
    "bool",
    "date",
    "datetime",
    "enum",
    "multi_enum",
    "ip",
    "cidr",
    "mac",
    "fqdn",
    "url",
    "email",
    "semver",
    "money",
    "asset_ref",
    "principal_ref",
    "secret_ref",
]
Sensitivity = Literal["public", "internal", "confidential"]

FIELD_NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,62}")  # use fullmatch
# Names of core asset columns / filter fields; attributes must not shadow them.
RESERVED_FIELD_NAMES = frozenset(
    {
        "id",
        "type",
        "type_key",
        "type_name",
        "name",
        "status",
        "owner",
        "owner_id",
        "org_unit",
        "org_unit_id",
        "location",
        "location_id",
        "criticality",
        "tag",
        "tags",
        "attributes",
        "created_at",
        "updated_at",
        "created_by",
        "updated_by",
        "version",
        "deleted_at",
        "has",
        "missing",
    }
)
# Types whose values can be compared for uniqueness.
UNIQUE_CAPABLE = frozenset(
    {
        "string",
        "int",
        "decimal",
        "date",
        "datetime",
        "enum",
        "ip",
        "cidr",
        "mac",
        "fqdn",
        "url",
        "email",
        "semver",
        "asset_ref",
        "principal_ref",
        "secret_ref",
    }
)
NUMERIC = frozenset({"int", "decimal"})
STRING_MAX = 1000
TEXT_MAX = 65535


class FieldDef(BaseModel):
    """One attribute definition (YAML, type designer and API share this model)."""

    model_config = ConfigDict(extra="forbid")

    type: FieldType
    label: str | None = None
    help: str | None = None
    required: bool = False
    unique: bool = False
    default: Any = None
    regex: str | None = None
    values: list[str] | None = None
    ref_type: str | None = None
    many: bool = False
    min: float | None = None
    max: float | None = None
    sensitivity: Sensitivity = "internal"
    ai_excluded: bool = False
    source_of_truth: str | None = None
    notify_before_days: int | None = Field(default=None, ge=0, le=3650)
    group: str | None = None

    @model_validator(mode="after")
    def _check(self) -> FieldDef:
        errors = definition_errors(self)
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def to_json(self) -> dict[str, Any]:
        """Compact representation for storage: defaults dropped."""
        return self.model_dump(exclude_defaults=True)


def definition_errors(f: FieldDef) -> list[str]:
    """Static consistency checks of a field definition (type references are checked by the type service)."""
    errs: list[str] = []
    if f.type in ("enum", "multi_enum"):
        if not f.values:
            errs.append(f"{f.type} needs a non-empty 'values' list")
        elif len(set(f.values)) != len(f.values):
            errs.append("'values' must not contain duplicates")
    elif f.values is not None:
        errs.append("'values' is only allowed for enum and multi_enum")
    if f.ref_type is not None and f.type != "asset_ref":
        errs.append("'ref_type' is only allowed for asset_ref")
    if (f.min is not None or f.max is not None) and f.type not in NUMERIC:
        errs.append("'min'/'max' are only allowed for int and decimal")
    if f.min is not None and f.max is not None and f.min > f.max:
        errs.append("'min' must not exceed 'max'")
    if f.notify_before_days is not None and f.type not in ("date", "datetime"):
        errs.append("'notify_before_days' is only allowed for date and datetime")
    if f.unique and (f.many or f.type not in UNIQUE_CAPABLE):
        errs.append(f"'unique' is not supported for {'many ' if f.many else ''}{f.type} fields")
    if f.many and f.type in ("multi_enum", "bool", "text"):
        errs.append(f"'many' is not supported for {f.type}")
    if f.regex is not None:
        if f.type in NUMERIC or f.type in ("bool", "money", "multi_enum", "enum", "date", "datetime"):
            errs.append(f"'regex' is not supported for {f.type}")
        try:
            re.compile(f.regex)
        except re.error as exc:
            errs.append(f"invalid regex: {exc}")
    if f.default is not None:
        try:
            validate_value(f, f.default)
        except FieldError as exc:
            errs.append(f"invalid default: {exc}")
    return errs


class FieldError(ValueError):
    """Value does not match its field definition."""


_MAC_RE = re.compile(r"^[0-9a-f]{2}([:-]?)[0-9a-f]{2}(\1[0-9a-f]{2}){4}$")
_MAC_DOTTED_RE = re.compile(r"^[0-9a-f]{4}\.[0-9a-f]{4}\.[0-9a-f]{4}$")
_FQDN_LABEL_RE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
# Vault references: path-like (kv/data/app#key, op://vault/item/field), never free text with spaces.
_SECRET_REF_RE = re.compile(r"^[A-Za-z0-9_.:/@#+=-]{1,500}$")


def _string(value: Any, max_len: int) -> str:
    if not isinstance(value, str):
        raise FieldError("must be a string")
    if len(value) > max_len:
        raise FieldError(f"must be at most {max_len} characters")
    return value


def _number(f: FieldDef, value: Any) -> int | float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise FieldError("must be a number" if f.type == "decimal" else "must be an integer")
    if f.type == "int":
        if isinstance(value, float):
            if not value.is_integer():
                raise FieldError("must be an integer")
            value = int(value)
    else:
        value = float(value)
        if value != value or value in (float("inf"), float("-inf")):
            raise FieldError("must be a finite number")
    if f.min is not None and value < f.min:
        raise FieldError(f"must be at least {f.min:g}")
    if f.max is not None and value > f.max:
        raise FieldError(f"must be at most {f.max:g}")
    return value


def _scalar(f: FieldDef, value: Any) -> Any:
    t = f.type
    if t in NUMERIC:
        return _number(f, value)
    if t == "bool":
        if not isinstance(value, bool):
            raise FieldError("must be true or false")
        return value
    if t == "money":
        if not isinstance(value, dict) or set(value) != {"amount", "currency"}:
            raise FieldError("must be an object {amount, currency}")
        amount = value["amount"]
        if isinstance(amount, bool) or not isinstance(amount, int | float):
            raise FieldError("amount must be a number")
        currency = value["currency"]
        if not isinstance(currency, str) or not _CURRENCY_RE.match(currency):
            raise FieldError("currency must be an ISO 4217 code like CHF")
        return {"amount": amount, "currency": currency}
    if t == "multi_enum":
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise FieldError("must be a list of strings")
        allowed = f.values or []
        bad = [v for v in value if v not in allowed]
        if bad:
            raise FieldError(f"invalid value(s) {', '.join(bad)}; allowed: {', '.join(allowed)}")
        return list(dict.fromkeys(value))

    s = _string(value, TEXT_MAX if t == "text" else STRING_MAX)
    if t in ("string", "text"):
        out = s
    elif t == "enum":
        if s not in (f.values or []):
            raise FieldError(f"must be one of: {', '.join(f.values or [])}")
        out = s
    elif t == "date":
        try:
            out = date.fromisoformat(s).isoformat()
        except ValueError:
            raise FieldError("must be a date YYYY-MM-DD") from None
        if len(s) != 10:
            raise FieldError("must be a date YYYY-MM-DD")
    elif t == "datetime":
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            raise FieldError("must be an ISO 8601 timestamp") from None
        dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
        out = dt.isoformat().replace("+00:00", "Z")
    elif t == "ip":
        try:
            out = str(ipaddress.ip_address(s.strip()))
        except ValueError:
            raise FieldError("must be an IPv4 or IPv6 address") from None
    elif t == "cidr":
        try:
            out = str(ipaddress.ip_network(s.strip(), strict=True))
        except ValueError as exc:
            raise FieldError(f"must be a network in CIDR notation ({exc})") from None
    elif t == "mac":
        low = s.strip().lower()
        if _MAC_RE.match(low):
            digits = re.sub(r"[^0-9a-f]", "", low)
        elif _MAC_DOTTED_RE.match(low):
            digits = low.replace(".", "")
        else:
            raise FieldError("must be a MAC address")
        out = ":".join(digits[i : i + 2] for i in range(0, 12, 2))
    elif t == "fqdn":
        name = s.strip().lower().rstrip(".")
        labels = name.split(".")
        if len(name) > 253 or len(labels) < 2 or not all(_FQDN_LABEL_RE.match(lb) for lb in labels):
            raise FieldError("must be a fully qualified domain name")
        out = name
    elif t == "url":
        parts = urlsplit(s.strip())
        if not parts.scheme or not parts.netloc or " " in s.strip():
            raise FieldError("must be an absolute URL")
        out = s.strip()
    elif t == "email":
        try:
            out = validate_email(s.strip(), check_deliverability=False).normalized
        except EmailNotValidError as exc:
            raise FieldError(f"must be an email address ({exc})") from None
    elif t == "semver":
        if not _SEMVER_RE.match(s.strip()):
            raise FieldError("must be a semantic version like 1.2.3")
        out = s.strip()
    elif t in ("asset_ref", "principal_ref"):
        if not _UUID_RE.match(s.strip().lower()):
            raise FieldError("must be an id")
        out = s.strip().lower()
    elif t == "secret_ref":
        if not _SECRET_REF_RE.match(s) or "/" not in s:
            raise FieldError("must be a vault reference path (e.g. kv/app/db#password), never the secret")
        out = s
    else:  # pragma: no cover - Literal exhausts the cases
        raise FieldError(f"unsupported field type {t}")

    if f.regex is not None and not re.fullmatch(f.regex, out):
        raise FieldError(f"does not match the pattern {f.regex}")
    return out


def validate_value(f: FieldDef, value: Any) -> Any:
    """Validate and normalise a non-null value. Raises ``FieldError``."""
    if f.many:
        if not isinstance(value, list):
            raise FieldError("must be a list")
        out = []
        for i, item in enumerate(value):
            try:
                out.append(_scalar(f, item))
            except FieldError as exc:
                raise FieldError(f"item {i + 1}: {exc}") from None
        return _dedupe(out)
    return _scalar(f, value)


def _dedupe(values: list[Any]) -> list[Any]:
    seen: set[str] = set()
    out = []
    for v in values:
        key = json.dumps(v, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


def is_empty(value: Any) -> bool:
    return value is None or value == "" or value == []


_TRUE = {"true", "yes", "y", "1", "ja", "on", "x"}
_FALSE = {"false", "no", "n", "0", "nein", "off"}


def _coerce_scalar(f: FieldDef, text: str) -> Any:
    t = f.type
    if t == "int":
        try:
            return int(text)
        except ValueError:
            try:
                return float(text)  # "5.0" from spreadsheets; validate_value rejects fractions
            except ValueError:
                raise FieldError("must be an integer") from None
    if t == "decimal":
        try:
            return float(text.replace("'", ""))
        except ValueError:
            raise FieldError("must be a number") from None
    if t == "bool":
        low = text.lower()
        if low in _TRUE:
            return True
        if low in _FALSE:
            return False
        raise FieldError("must be true or false")
    if t == "money":
        parts = text.split()
        if len(parts) == 2:
            amount, currency = parts
            if amount.isalpha():
                amount, currency = currency, amount
            try:
                return {"amount": float(amount.replace("'", "")), "currency": currency.upper()}
            except ValueError:
                pass
        raise FieldError("must look like '1200.50 CHF'")
    return text


def _split_list(text: str) -> list[str]:
    if text.startswith("["):
        try:
            data = json.loads(text)
        except ValueError:
            raise FieldError("invalid JSON list") from None
        if not isinstance(data, list):
            raise FieldError("must be a list")
        return [str(x) for x in data]
    return [p.strip() for p in text.split(",") if p.strip()]


def coerce_value(f: FieldDef, value: Any) -> Any:
    """Turn an import value (CSV string or JSON value) into the API JSON value. Empty → None."""
    if value is None:
        return None
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text == "":
        return None
    if f.type == "multi_enum" or f.many:
        items = _split_list(text)
        if f.type == "multi_enum":
            return items
        return [_coerce_scalar(f, i) for i in items]
    if f.type in ("string", "text"):
        return value
    return _coerce_scalar(f, text)


def format_value(f: FieldDef | None, value: Any) -> str:
    """Render a stored value as one CSV cell (inverse of ``coerce_value``)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ", ".join(format_value(None, v) for v in value)
    if isinstance(value, dict) and set(value) == {"amount", "currency"}:
        return f"{value['amount']} {value['currency']}"
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, float) and value.is_integer() and f is not None and f.type == "int":
        return str(int(value))
    return str(value)


def search_tokens(value: Any) -> list[str]:
    """Flatten a value into strings for the denormalised ``search_text``."""
    if value is None:
        return []
    if isinstance(value, list):
        out: list[str] = []
        for v in value:
            out.extend(search_tokens(v))
        return out
    if isinstance(value, dict):
        return [str(v) for v in value.values()]
    if isinstance(value, bool):
        return []
    return [str(value)]
