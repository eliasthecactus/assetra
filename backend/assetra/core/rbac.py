"""Permissions, built-in roles, scopes and the per-request ``AuthContext``.

Permission strings follow ``<module>.<resource>:<action>`` (core resources omit the module part). Roles may
also grant ``*`` (everything) and ``<module>.*`` (every permission of that module).
Scopes limit a role assignment to part of the inventory; they are turned into SQL predicates in the
repository layer so API, UI and every future client see the same filtered result.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, false, or_, select

# ---------------------------------------------------------------------------
# Permission catalog (modules add their own through Registry.permissions)
# ---------------------------------------------------------------------------

CORE_PERMISSIONS: dict[str, str] = {
    "assets:read": "Read assets, relations and tags",
    "assets:write": "Create and edit assets, relations and tags",
    "assets:delete": "Soft-delete and restore assets",
    "assets:purge": "Permanently purge deleted assets",
    "assets:import": "Import assets from CSV or JSON",
    "assets:export": "Export assets to CSV or JSON",
    "assets:bulk": "Bulk create, update and delete",
    "assets.confidential:read": "Read fields marked confidential",
    "types:read": "Read asset and relation type definitions",
    "types:write": "Create and edit types, fields and relation types",
    "history:read": "Read the change history of all assets",
    "history.own:read": "Read own changes in the history",
    "audit:read": "Read the audit log",
    "audit:export": "Export and verify the audit log",
    "org:write": "Manage org units and tags",
    "tokens:manage": "Manage own personal API tokens",
    "admin.auth:manage": "Manage auth sources and settings",
    "admin.users:manage": "Manage users, service accounts and role assignments",
    "admin.roles:manage": "Manage roles",
    "admin.modules:manage": "Enable and disable modules",
    "admin.jobs:read": "Read job definitions, schedules, runs, runners and event deliveries",
    "admin.jobs:manage": "Trigger, retry and cancel jobs, change schedules, retry event deliveries",
    "connectors:read": "Read connector kinds, instances, runs, links and proposals",
    "connectors:manage": "Create, change, test and delete connector instances",
    "connectors:run": "Start, dry-run and cancel connector runs",
    "connectors:review": "Accept or reject connector proposals in the review queue",
}

ADMIN_WILDCARD = "*"


@dataclass(frozen=True)
class BuiltinRole:
    key: str
    name: str
    description: str
    permissions: tuple[str, ...]


BUILTIN_ROLES: tuple[BuiltinRole, ...] = (
    BuiltinRole("viewer", "Viewer", "Read assets", ("assets:read", "types:read", "tokens:manage")),
    BuiltinRole(
        "contributor",
        "Contributor",
        "Read and write assets within scope; sees own changes",
        ("assets:read", "assets:write", "types:read", "history.own:read", "tokens:manage"),
    ),
    BuiltinRole(
        "asset_manager",
        "Asset manager",
        "Full asset management incl. import, bulk edit and type designer",
        (
            "assets:read",
            "assets:write",
            "assets:delete",
            "assets:import",
            "assets:export",
            "assets:bulk",
            "types:read",
            "types:write",
            "history:read",
            "org:write",
            "isms:read",
            "tokens:manage",
            "connectors:read",
            "connectors:run",
            "connectors:review",
        ),
    ),
    BuiltinRole(
        "security_officer",
        "Security officer",
        "Read all incl. confidential fields; maintain ISMS data",
        (
            "assets:read",
            "assets.confidential:read",
            "assets:export",
            "types:read",
            "history:read",
            "isms:read",
            "isms:write",
            "tokens:manage",
            "connectors:read",
        ),
    ),
    BuiltinRole(
        "ciso",
        "CISO",
        "Read all; ISMS read, write and approve",
        (
            "assets:read",
            "assets.confidential:read",
            "assets:export",
            "types:read",
            "history:read",
            "isms:read",
            "isms:write",
            "isms:approve",
            "tokens:manage",
            "connectors:read",
        ),
    ),
    BuiltinRole(
        "auditor",
        "Auditor",
        "Read-only access to everything incl. full history and audit export",
        (
            "assets:read",
            "assets.confidential:read",
            "assets:export",
            "types:read",
            "history:read",
            "audit:read",
            "audit:export",
            "isms:read",
            "tokens:manage",
            "connectors:read",
            "admin.jobs:read",
        ),
    ),
    BuiltinRole("administrator", "Administrator", "Everything", (ADMIN_WILDCARD,)),
)


def permission_module(perm: str) -> str:
    """``isms`` for ``isms:read``, ``admin`` for ``admin.users:manage``."""
    return perm.split(":", 1)[0].split(".", 1)[0]


def permission_matches(granted: str, wanted: str) -> bool:
    """``*`` grants everything; ``<module>.*`` grants every permission of that module.

    ``isms.*`` matches ``isms:read`` as well as ``isms.<resource>:<action>`` (and ``isms.*`` itself), but
    not ``ismsx:read``.
    """
    if granted == ADMIN_WILDCARD or granted == wanted:
        return True
    if granted.endswith(".*"):
        module = granted[:-2]
        return bool(module) and wanted.startswith((f"{module}:", f"{module}."))
    return False


def is_known_permission(perm: str, catalog: Iterable[str]) -> bool:
    """A catalog key, ``*`` or ``<module>.*`` where ``<module>`` prefixes at least one catalog key."""
    if perm == ADMIN_WILDCARD or perm in catalog:
        return True
    if not perm.endswith(".*"):
        return False
    module = perm[:-2]
    return bool(module) and any(permission_module(k) == module for k in catalog)


# ---------------------------------------------------------------------------
# Scopes and grants
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Scope:
    """All non-empty dimensions must match (AND); values within a dimension are alternatives (OR)."""

    types: tuple[str, ...] = ()
    org_units: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, data: Mapping[str, Any] | None) -> Scope | None:
        if not data:
            return None
        scope = cls(
            types=tuple(data.get("types") or ()),
            org_units=tuple(data.get("org_units") or ()),
            locations=tuple(data.get("locations") or ()),
            tags=tuple(data.get("tags") or ()),
        )
        return None if scope.is_empty() else scope

    def is_empty(self) -> bool:
        return not (self.types or self.org_units or self.locations or self.tags)

    def to_json(self) -> dict[str, list[str]]:
        return {
            "types": list(self.types),
            "org_units": list(self.org_units),
            "locations": list(self.locations),
            "tags": list(self.tags),
        }

    def matches(
        self,
        *,
        type_lineage: Iterable[str],
        org_unit_id: str | None,
        location_id: str | None,
        tag_names: Iterable[str],
    ) -> bool:
        """Python-side check, used for create/update where the row is not yet in the database.

        ``type_lineage`` is the asset's type key plus all ancestor keys, so a scope on ``device``
        covers ``laptop``.
        """
        if self.types and not set(self.types) & set(type_lineage):
            return False
        if self.org_units and org_unit_id not in self.org_units:
            return False
        if self.locations and location_id not in self.locations:
            return False
        return not (self.tags and not set(self.tags) & set(tag_names))

    def predicate(self, expand_types: Callable[[Iterable[str]], set[str]]) -> ColumnElement[bool]:
        """SQL predicate on ``Asset``. ``expand_types`` returns the given keys plus all subtype keys."""
        from assetra.core.models import Asset, AssetTag, Tag

        parts: list[ColumnElement[bool]] = []
        if self.types:
            parts.append(Asset.type_key.in_(sorted(expand_types(self.types))))
        if self.org_units:
            parts.append(Asset.org_unit_id.in_(self.org_units))
        if self.locations:
            parts.append(Asset.location_id.in_(self.locations))
        if self.tags:
            parts.append(
                exists(
                    select(AssetTag.asset_id)
                    .join(Tag, Tag.id == AssetTag.tag_id)
                    .where(AssetTag.asset_id == Asset.id, Tag.name.in_(self.tags))
                )
            )
        return and_(*parts)


@dataclass(frozen=True)
class Grant:
    """Permissions from one role assignment (or token), valid within ``scope`` (None = everything)."""

    permissions: frozenset[str]
    scope: Scope | None = None
    role_key: str | None = None

    def allows(self, perm: str) -> bool:
        return any(permission_matches(p, perm) for p in self.permissions)


@dataclass
class AuthContext:
    """Who is calling and what they may do. Built once per request by ``core.auth``."""

    principal_id: str | None
    display_name: str
    kind: str  # user, service, system, anonymous
    source: str  # ui (session), api (token), cli, system
    grants: list[Grant] = field(default_factory=list)
    token_id: str | None = None
    session_id: str | None = None
    auth_source: str | None = None  # "local" or auth_source.id
    reauth_at: datetime | None = None
    is_break_glass: bool = False

    @classmethod
    def system(cls, source: str = "system", name: str = "system") -> AuthContext:
        return cls(
            principal_id=None,
            display_name=name,
            kind="system",
            source=source,
            grants=[Grant(frozenset({ADMIN_WILDCARD}))],
        )

    @property
    def is_authenticated(self) -> bool:
        return self.kind != "anonymous"

    def has(self, perm: str) -> bool:
        """True if any grant allows ``perm`` (possibly only within a scope)."""
        return any(g.allows(perm) for g in self.grants)

    def has_unscoped(self, perm: str) -> bool:
        return any(g.scope is None and g.allows(perm) for g in self.grants)

    def scopes_for(self, perm: str) -> list[Scope | None]:
        return [g.scope for g in self.grants if g.allows(perm)]

    @property
    def permissions(self) -> set[str]:
        out: set[str] = set()
        for g in self.grants:
            out |= g.permissions
        return out

    def effective_permissions(self, catalog: Iterable[str]) -> list[str]:
        """Expand wildcards against the permission catalog (for /meta/me)."""
        return sorted(p for p in catalog if self.has(p))

    def asset_filter(
        self, perm: str, expand_types: Callable[[Iterable[str]], set[str]]
    ) -> ColumnElement[bool] | None:
        """SQL predicate restricting ``Asset`` rows to what ``perm`` covers.

        Returns None when unrestricted, ``false()`` when no grant allows ``perm`` at all.
        """
        scopes = self.scopes_for(perm)
        if not scopes:
            return false()
        if any(s is None for s in scopes):
            return None
        return or_(*(s.predicate(expand_types) for s in scopes if s is not None))

    def can_on_asset(
        self,
        perm: str,
        *,
        type_lineage: Iterable[str],
        org_unit_id: str | None,
        location_id: str | None,
        tag_names: Iterable[str],
    ) -> bool:
        lineage = tuple(type_lineage)
        tags = tuple(tag_names)
        for scope in self.scopes_for(perm):
            if scope is None or scope.matches(
                type_lineage=lineage, org_unit_id=org_unit_id, location_id=location_id, tag_names=tags
            ):
                return True
        return False


ANONYMOUS = AuthContext(principal_id=None, display_name="anonymous", kind="anonymous", source="api")
