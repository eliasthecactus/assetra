"""In-memory cache of type and relation type definitions.

Loaded from the database; every change of a type definition (designer, module sync) bumps the
``types.generation`` setting in the same transaction and reloads the cache. Readers call ``get_registry``,
which reloads when another process (or a rolled-back transaction) left the cache at a different generation.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.errors import NotFound
from assetra.core.models import AssetType, ModuleState, RelationType, Setting
from assetra.core.types.definitions import DEFAULT_STATUSES
from assetra.core.types.fields import FieldDef

GENERATION_KEY = "types.generation"


@dataclass
class TypeInfo:
    key: str
    name: str
    description: str
    icon: str
    parent_key: str | None
    module: str | None
    is_abstract: bool
    version: int
    fields: dict[str, FieldDef]
    custom_fields: dict[str, FieldDef]
    statuses: list[str] | None
    enabled: bool

    @property
    def editable(self) -> bool:
        return self.module is None


@dataclass(frozen=True)
class EffectiveField:
    name: str
    definition: FieldDef
    inherited_from: str
    custom: bool


@dataclass
class RelationTypeInfo:
    key: str
    name: str
    inverse_name: str
    from_types: list[str]
    to_types: list[str]
    cardinality: str
    propagates_protection: bool
    module: str | None
    enabled: bool

    @property
    def editable(self) -> bool:
        return self.module is None


def _fields(raw: dict[str, Any] | None, order: list[str] | None = None) -> dict[str, FieldDef]:
    """Field definitions in declaration order (``order``; JSONB on PostgreSQL reorders object keys)."""
    raw = raw or {}
    names = [n for n in (order or []) if n in raw]
    names += [n for n in raw if n not in names]
    return {name: FieldDef.model_validate(raw[name]) for name in names}


@dataclass
class TypeRegistry:
    types: dict[str, TypeInfo] = field(default_factory=dict)
    relation_types: dict[str, RelationTypeInfo] = field(default_factory=dict)
    children: dict[str, list[str]] = field(default_factory=dict)
    generation: int = -1
    _effective: dict[str, list[EffectiveField]] = field(default_factory=dict)

    # -- loading -----------------------------------------------------------------

    async def load(self, session: AsyncSession) -> None:
        await session.flush()  # sessions run with autoflush off; see pending module/type changes
        enabled_modules = {
            r.id for r in (await session.scalars(select(ModuleState).where(ModuleState.enabled))).all()
        }

        def is_enabled(module: str | None) -> bool:
            return module is None or module == "core" or module in enabled_modules

        types: dict[str, TypeInfo] = {}
        for row in (await session.scalars(select(AssetType))).all():
            schema = row.schema or {}
            types[row.key] = TypeInfo(
                key=row.key,
                name=row.name,
                description=row.description,
                icon=row.icon,
                parent_key=row.parent_key,
                module=row.module,
                is_abstract=row.is_abstract,
                version=row.version,
                fields=_fields(schema.get("fields"), schema.get("field_order")),
                custom_fields=_fields(row.custom_fields, schema.get("custom_field_order")),
                statuses=schema.get("statuses"),
                enabled=is_enabled(row.module),
            )
        rels: dict[str, RelationTypeInfo] = {}
        for r in (await session.scalars(select(RelationType))).all():
            rels[r.key] = RelationTypeInfo(
                key=r.key,
                name=r.name,
                inverse_name=r.inverse_name,
                from_types=list(r.from_types or []),
                to_types=list(r.to_types or []),
                cardinality=r.cardinality,
                propagates_protection=r.propagates_protection,
                module=r.module,
                enabled=is_enabled(r.module),
            )
        children: dict[str, list[str]] = {}
        for t in sorted(types.values(), key=lambda t: t.name.lower()):
            if t.parent_key:
                children.setdefault(t.parent_key, []).append(t.key)
        self.types = types
        self.relation_types = rels
        self.children = children
        self._effective = {}
        self.generation = await current_generation(session)

    # -- lookups -----------------------------------------------------------------

    def get(self, key: str) -> TypeInfo:
        info = self.types.get(key)
        if info is None:
            raise NotFound(f"asset type {key!r} does not exist")
        return info

    def get_relation(self, key: str) -> RelationTypeInfo:
        info = self.relation_types.get(key)
        if info is None:
            raise NotFound(f"relation type {key!r} does not exist")
        return info

    def lineage(self, key: str) -> list[str]:
        """[key, parent, grandparent, ...]."""
        out: list[str] = []
        current: str | None = key
        while current is not None and current in self.types and current not in out:
            out.append(current)
            current = self.types[current].parent_key
        return out

    def descendants(self, key: str) -> list[str]:
        out: list[str] = []
        stack = list(reversed(self.children.get(key, [])))
        while stack:
            k = stack.pop()
            out.append(k)
            stack.extend(reversed(self.children.get(k, [])))
        return out

    def expand_types(self, keys: Iterable[str]) -> set[str]:
        """The given keys plus all subtype keys (for ``type:x`` filters and scopes)."""
        out: set[str] = set()
        for k in keys:
            out.add(k)
            out.update(self.descendants(k))
        return out

    def is_a(self, key: str, ancestors: Iterable[str]) -> bool:
        return bool(set(self.lineage(key)) & set(ancestors))

    def effective_fields(self, key: str) -> list[EffectiveField]:
        """Inherited fields first (root → leaf), module fields before custom fields per level.

        A name defined twice in a lineage (only possible through a module upgrade colliding with a
        designer field) resolves to the first definition.
        """
        cached = self._effective.get(key)
        if cached is not None:
            return cached
        out: list[EffectiveField] = []
        seen: set[str] = set()
        for k in reversed(self.lineage(key)):
            info = self.types[k]
            for custom, defs in ((False, info.fields), (True, info.custom_fields)):
                for name, fdef in defs.items():
                    if name not in seen:
                        seen.add(name)
                        out.append(EffectiveField(name, fdef, k, custom))
        self._effective[key] = out
        return out

    def field_map(self, key: str) -> dict[str, EffectiveField]:
        return {f.name: f for f in self.effective_fields(key)}

    def lineage_field_names(self, key: str) -> set[str]:
        return {f.name for f in self.effective_fields(key)}

    def statuses(self, key: str) -> list[str]:
        for k in self.lineage(key):
            st = self.types[k].statuses
            if st:
                return list(st)
        return list(DEFAULT_STATUSES)

    def confidential_fields(self, key: str) -> set[str]:
        return {f.name for f in self.effective_fields(key) if f.definition.sensitivity == "confidential"}

    def fields_named(self, name: str) -> list[FieldDef]:
        """Every definition of an attribute name across all types (for typing filter values)."""
        out: list[FieldDef] = []
        for info in self.types.values():
            for defs in (info.fields, info.custom_fields):
                if name in defs:
                    out.append(defs[name])
        return out

    def tree_order(self, keys: Iterable[str] | None = None) -> list[str]:
        """Depth-first pre-order (parents before children, siblings by name)."""
        wanted = set(self.types if keys is None else keys)
        roots = sorted((t for t in self.types.values() if not t.parent_key), key=lambda t: t.name.lower())
        out: list[str] = []
        for root in roots:
            for k in [root.key, *self.descendants(root.key)]:
                if k in wanted:
                    out.append(k)
        return out


registry = TypeRegistry()


async def current_generation(session: AsyncSession) -> int:
    row = await session.get(Setting, GENERATION_KEY)
    return int(row.value) if row is not None and row.value is not None else 0


async def bump_generation(session: AsyncSession) -> None:
    row = await session.get(Setting, GENERATION_KEY)
    if row is None:
        session.add(Setting(key=GENERATION_KEY, value=1))
    else:
        row.value = int(row.value or 0) + 1
    await session.flush()


async def get_registry(session: AsyncSession) -> TypeRegistry:
    """The process-wide registry, reloaded if the stored generation moved."""
    if registry.generation != await current_generation(session):
        await registry.load(session)
    return registry


async def reload_registry(session: AsyncSession) -> TypeRegistry:
    """Bump the generation and reload; call after changing type rows or module states (same transaction)."""
    await bump_generation(session)
    await registry.load(session)
    return registry
