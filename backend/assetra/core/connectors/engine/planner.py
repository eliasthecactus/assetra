"""Planning one reported object: normalise, find its asset (asset id, link, match rules), decide and merge.

Planning reads only the in-memory state (indexes of live assets per target type, the instance's links) plus,
for objects that may change an existing asset, that asset's attribute sources. It never writes; the engine
applies a plan and then updates the in-memory state, so the next object sees the result.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from assetra.core.assets.service import CORE_KEYS, CRITICALITY, default_status
from assetra.core.connectors.kinds import effective_match_rules
from assetra.core.connectors.sdk import ConnectorKind, ExternalObject, Target
from assetra.core.models import Asset, AttributeSource, ConnectorInstance, ConnectorLink
from assetra.core.types.fields import FieldError, is_empty, validate_value
from assetra.core.types.registry import TypeRegistry
from assetra.core.types.service import SOURCE_OF_TRUTH

_HEX_DROP = re.compile(r"[\s:\-]")
NAME_MAX = 300


@dataclass
class Snap:
    """In-memory copy of a live asset (or a dry-run placeholder)."""

    id: str
    type_key: str
    version: int
    name: str
    status: str
    owner_id: str | None
    org_unit_id: str | None
    location_id: str | None
    criticality: str | None
    attributes: dict[str, Any]
    placeholder: bool = False

    def value(self, key: str) -> Any:
        if key in CORE_KEYS:
            return getattr(self, key)
        return self.attributes.get(key)

    def set(self, key: str, value: Any) -> None:
        if key in CORE_KEYS:
            setattr(self, key, value)
        elif value is None:
            self.attributes.pop(key, None)
        else:
            self.attributes[key] = value

    @classmethod
    def of(cls, row: Asset) -> Snap:
        return cls(
            id=row.id,
            type_key=row.type_key,
            version=row.version,
            name=row.name,
            status=row.status,
            owner_id=row.owner_id,
            org_unit_id=row.org_unit_id,
            location_id=row.location_id,
            criticality=row.criticality,
            attributes=dict(row.attributes or {}),
        )


SNAP_COLUMNS = (
    Asset.id,
    Asset.type_key,
    Asset.version,
    Asset.name,
    Asset.status,
    Asset.owner_id,
    Asset.org_unit_id,
    Asset.location_id,
    Asset.criticality,
    Asset.attributes,
)


def snap_row(r: Any) -> Snap:
    return Snap(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], dict(r[9] or {}))


@dataclass
class LinkInfo:
    id: str | None  # None: planned in a dry run
    type_key: str
    external_id: str
    asset_id: str
    payload_hash: str | None
    asset_version: int | None
    stale: bool
    scope_keys: list[str]
    missed_runs: int
    last_seen_run_id: str | None


@dataclass
class Normalised:
    obj: ExternalObject
    target: Target
    fields: dict[str, Any]  # core keys and attribute names; None = reported empty
    match: dict[str, Any]
    payload_hash: str
    warnings: list[str] = field(default_factory=list)


@dataclass
class Plan:
    action: str  # create, update, link, unchanged, propose_create, propose_link, skip, error, ignored
    norm: Normalised
    asset: Snap | None = None
    link: LinkInfo | None = None
    matched_by: list[str] | None = None
    inventory: bool = False
    data: dict[str, Any] = field(default_factory=dict)  # AssetCreate / AssetPatch body
    changes: dict[str, Any] = field(default_factory=dict)  # flat keys as in history diffs
    message: str | None = None
    locked: int = 0
    conflicting: int = 0

    @property
    def name(self) -> str:
        if self.asset is not None and self.action not in ("create", "propose_create"):
            return self.asset.name
        return str(self.data.get("name") or self.norm.fields.get("name") or self.norm.obj.external_id)[
            :NAME_MAX
        ]


def normalizer(target: Target, key: str) -> str:
    return target.normalize.get(key, "lower" if key == "name" else "exact")


def norm_key(kind: str, value: Any) -> str | None:
    if value is None or value == "" or isinstance(value, (list, dict)):
        return None
    text = value if isinstance(value, str) else json.dumps(value)
    if kind == "lower":
        return text.lower()
    if kind == "hex":
        return _HEX_DROP.sub("", text).lower()
    return text


def flat_key(key: str) -> str:
    return key if key in CORE_KEYS else f"attributes.{key}"


class TypeIndex:
    """Live assets of a target type and its subtypes, with lookup tables per match rule."""

    def __init__(self, target: Target, types: set[str], rules: list[list[str]]) -> None:
        self.target = target
        self.types = types
        self.rules = [tuple(r) for r in rules]
        self.assets: dict[str, Snap] = {}
        self.tables: dict[tuple[str, ...], dict[tuple[str, ...], set[str]]] = {r: {} for r in self.rules}

    def _key(self, rule: tuple[str, ...], get: Any) -> tuple[str, ...] | None:
        out = []
        for f in rule:
            k = norm_key(normalizer(self.target, f), get(f))
            if k is None:
                return None
            out.append(k)
        return tuple(out)

    def add(self, snap: Snap) -> None:
        self.assets[snap.id] = snap
        for rule, table in self.tables.items():
            key = self._key(rule, snap.value)
            if key is not None:
                table.setdefault(key, set()).add(snap.id)

    def remove(self, asset_id: str) -> None:
        snap = self.assets.pop(asset_id, None)
        if snap is None:
            return
        for rule, table in self.tables.items():
            key = self._key(rule, snap.value)
            if key is not None and key in table:
                table[key].discard(asset_id)

    def candidates(self, rule: tuple[str, ...], values: Mapping[str, Any]) -> set[str] | None:
        key = self._key(rule, values.get)
        if key is None:
            return None
        return set(self.tables.get(rule, {}).get(key, set()))


@dataclass
class SourceRow:
    source: str
    locked: bool


class Planner:
    def __init__(
        self,
        *,
        reg: TypeRegistry,
        kind: ConnectorKind,
        inst: ConnectorInstance,
        instances: Mapping[str, tuple[bool, str]],  # id -> (enabled, kind) of every instance
    ) -> None:
        self.reg = reg
        self.kind = kind
        self.inst = inst
        self.source = f"connector:{inst.id}"
        self.instances = dict(instances)
        self.rules = effective_match_rules(kind, inst.match_rules)
        self.indexes: dict[str, TypeIndex] = {}
        self.links: dict[tuple[str, str], LinkInfo] = {}
        self.by_asset: dict[str, LinkInfo] = {}
        self.rejected: set[tuple[str, str, str]] = set()
        self._sot: dict[str, dict[str, str]] = {}
        self._placeholders = 0

    # -- loading ---------------------------------------------------------------------------

    async def load_links(self, session: AsyncSession) -> None:
        rows = (
            await session.execute(
                select(
                    ConnectorLink.id,
                    ConnectorLink.type_key,
                    ConnectorLink.external_id,
                    ConnectorLink.asset_id,
                    ConnectorLink.payload_hash,
                    ConnectorLink.asset_version,
                    ConnectorLink.stale,
                    ConnectorLink.scope_keys,
                    ConnectorLink.missed_runs,
                    ConnectorLink.last_seen_run_id,
                ).where(ConnectorLink.instance_id == self.inst.id)
            )
        ).all()
        for r in rows:
            self.add_link(
                LinkInfo(r[0], r[1], r[2], r[3], r[4], r[5], bool(r[6]), list(r[7] or []), r[8], r[9])
            )

    def add_link(self, link: LinkInfo) -> None:
        self.links[(link.type_key, link.external_id)] = link
        self.by_asset[link.asset_id] = link

    async def index(self, session: AsyncSession, target: Target, *, reload: bool = False) -> TypeIndex:
        idx = self.indexes.get(target.type_key)
        if idx is not None and not reload:
            return idx
        types = self.reg.expand_types([target.type_key]) if target.type_key in self.reg.types else set()
        idx = TypeIndex(target, types, self.rules.get(target.type_key, []))
        if types:
            last = ""
            while True:
                rows = (
                    await session.execute(
                        select(*SNAP_COLUMNS)
                        .where(Asset.type_key.in_(types), Asset.deleted_at.is_(None), Asset.id > last)
                        .order_by(Asset.id)
                        .limit(5000)
                    )
                ).all()
                if not rows:
                    break
                for r in rows:
                    idx.add(snap_row(r))
                last = rows[-1][0]
        if idx is not None and reload and target.type_key in self.indexes:
            # keep dry-run placeholders
            for snap in self.indexes[target.type_key].assets.values():
                if snap.placeholder:
                    idx.add(snap)
        self.indexes[target.type_key] = idx
        return idx

    def snap(self, asset_id: str) -> Snap | None:
        for idx in self.indexes.values():
            s = idx.assets.get(asset_id)
            if s is not None:
                return s
        return None

    async def fetch_snap(self, session: AsyncSession, asset_id: str) -> tuple[Snap | None, bool]:
        """(snapshot, deleted) from the database for assets outside the loaded indexes."""
        row = (
            await session.execute(select(*SNAP_COLUMNS, Asset.deleted_at).where(Asset.id == asset_id))
        ).first()
        if row is None:
            return None, False
        return snap_row(row), row[10] is not None

    def update_snap(self, snap: Snap) -> None:
        for idx in self.indexes.values():
            if snap.type_key in idx.types:
                idx.remove(snap.id)
                idx.add(snap)

    def new_placeholder(self) -> str:
        self._placeholders += 1
        return f"dry:{self._placeholders}"

    # -- normalisation ---------------------------------------------------------------------

    def sot_map(self, type_key: str) -> dict[str, str]:
        cached = self._sot.get(type_key)
        if cached is None:
            cached = {}
            if type_key in self.reg.types:
                for f in self.reg.effective_fields(type_key):
                    sot = f.definition.source_of_truth
                    if sot:
                        cached[f.name] = sot if SOURCE_OF_TRUTH.match(sot) else "manual"
            self._sot[type_key] = cached
        return cached

    def normalise(self, obj: ExternalObject) -> Normalised | str:
        """Normalised object, or an error message."""
        target = self.kind.target(obj.type_key)
        if target is None:
            return f"type {obj.type_key!r} is not a target of kind {self.kind.key}"
        if obj.type_key not in self.reg.types:
            return f"type {obj.type_key!r} is not installed"
        if not obj.external_id or len(obj.external_id) > 500:
            return "external id must be 1 to 500 characters"
        fmap = self.reg.field_map(obj.type_key)
        out: dict[str, Any] = {}
        warnings: list[str] = []
        statuses = self.reg.statuses(obj.type_key)
        for key, value in obj.fields.items():
            if key not in target.fields:
                warnings.append(f"field {key!r} is not writable by this connector; dropped")
                continue
            if key in CORE_KEYS:
                if value is None:
                    if key in ("name", "status"):
                        continue
                    out[key] = None
                elif key == "name":
                    name = " ".join(str(value).split())[:NAME_MAX]
                    if name:
                        out[key] = name
                elif key == "status":
                    if value in statuses:
                        out[key] = value
                    else:
                        warnings.append(f"status {value!r} is not a status of {obj.type_key}; dropped")
                elif key == "criticality":
                    if value in CRITICALITY:
                        out[key] = value
                    else:
                        warnings.append(f"criticality {value!r} is invalid; dropped")
                else:
                    out[key] = str(value)
                continue
            f = fmap.get(key)
            if f is None:
                warnings.append(f"field {key!r} does not exist on {obj.type_key}; dropped")
                continue
            if value is None or is_empty(value):
                out[key] = None
                continue
            try:
                out[key] = validate_value(f.definition, value)
            except FieldError as exc:
                warnings.append(f"invalid value for {key}: {exc}; dropped")
        payload = {
            "t": obj.type_key,
            "f": out,
            "m": obj.match,
            "a": obj.asset_id,
            "mode": self.inst.mode,
            "sot": self.sot_map(obj.type_key),
            "v": self.kind.version,
        }
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        return Normalised(obj, target, out, dict(obj.match), digest, warnings)

    # -- identity ----------------------------------------------------------------------------

    def _match_values(self, norm: Normalised) -> dict[str, Any]:
        values = dict(norm.fields)
        values.update(norm.match)
        return values

    def match(self, idx: TypeIndex, norm: Normalised) -> tuple[Snap | None, list[str] | None, str | None]:
        """(asset, matched rule, error)."""
        values = self._match_values(norm)
        for rule in idx.rules:
            found = idx.candidates(rule, values)
            if not found:
                continue
            if len(found) > 1:
                return None, None, f"ambiguous match on [{', '.join(rule)}]: {len(found)} assets"
            asset_id = next(iter(found))
            other = self.by_asset.get(asset_id)
            if other is not None and (other.type_key, other.external_id) != (
                norm.obj.type_key,
                norm.obj.external_id,
            ):
                return (
                    None,
                    None,
                    (
                        f"matching asset on [{', '.join(rule)}] is already linked to "
                        f"{other.external_id!r} of this connector"
                    ),
                )
            return idx.assets[asset_id], list(rule), None
        return None, None, None

    # -- merge -------------------------------------------------------------------------------

    def excluded_by_sot(self, type_key: str, key: str) -> bool:
        sot = self.sot_map(type_key).get(key)
        if sot is None:
            return False
        if sot == "manual":
            return True
        if sot.startswith("kind:"):
            return sot[5:] != self.kind.key
        return sot[len("connector:") :] != self.inst.id

    def create_data(self, norm: Normalised) -> tuple[dict[str, Any], dict[str, Any], int]:
        """AssetCreate body, changes and the number of fields excluded by ``source_of_truth``."""
        type_key = norm.obj.type_key
        data: dict[str, Any] = {"type_key": type_key, "attributes": {}}
        changes: dict[str, Any] = {}
        conflicting = 0
        for key, value in norm.fields.items():
            if value is None:
                continue
            if key not in CORE_KEYS and self.excluded_by_sot(type_key, key):
                conflicting += 1
                continue
            if key in CORE_KEYS:
                data[key] = value
            else:
                data["attributes"][key] = value
            changes[flat_key(key)] = {"old": None, "new": value}
        if not data.get("name"):
            data["name"] = norm.obj.external_id[:NAME_MAX]
            changes["name"] = {"old": None, "new": data["name"]}
        if not data.get("status"):
            data["status"] = default_status(self.reg, type_key)
            changes["status"] = {"old": None, "new": data["status"]}
        return data, changes, conflicting

    def merge(
        self,
        norm: Normalised,
        snap: Snap,
        sources: Mapping[str, SourceRow],
        live_others: set[str],
    ) -> tuple[dict[str, Any], dict[str, Any], int, int]:
        """AssetPatch body, changes, fields_locked, fields_conflicting (merge rules 3 to 8)."""
        data: dict[str, Any] = {}
        attrs: dict[str, Any] = {}
        changes: dict[str, Any] = {}
        locked = conflicting = 0
        for key, new in norm.fields.items():
            if key in norm.target.create_only:
                continue
            cur = snap.value(key)
            if cur == new or (is_empty(cur) and is_empty(new)):
                continue
            src = sources.get(key)
            if src is not None and src.locked:
                locked += 1
                continue
            sot = self.sot_map(snap.type_key).get(key) if key not in CORE_KEYS else None
            if sot is not None and self.excluded_by_sot(snap.type_key, key):
                conflicting += 1
                continue
            other = (
                src.source[len("connector:") :]
                if src is not None and src.source.startswith("connector:")
                else None
            )
            if sot is None and other is not None and other != self.inst.id and other in live_others:
                conflicting += 1
                continue
            if new is None:
                own = other == self.inst.id or (
                    sot == f"kind:{self.kind.key}"
                    and other is not None
                    and self.instances.get(other, (False, ""))[1] == self.kind.key
                )
                if not own:
                    continue
            if key in CORE_KEYS:
                data[key] = new
            else:
                attrs[key] = new
            changes[flat_key(key)] = {"old": cur, "new": new}
        if attrs:
            data["attributes"] = attrs
        return data, changes, locked, conflicting

    async def sources_of(self, session: AsyncSession, asset_id: str) -> dict[str, SourceRow]:
        rows = (
            await session.execute(
                select(AttributeSource.field, AttributeSource.source, AttributeSource.locked).where(
                    AttributeSource.asset_id == asset_id
                )
            )
        ).all()
        return {f: SourceRow(s, bool(lk)) for f, s, lk in rows}

    async def live_others(
        self, session: AsyncSession, asset_id: str, sources: Iterable[SourceRow]
    ) -> set[str]:
        """Other instances whose values on this asset still count as incumbent (merge rule 6)."""
        wanted = {
            s.source[len("connector:") :]
            for s in sources
            if s.source.startswith("connector:") and s.source != self.source
        }
        wanted = {w for w in wanted if self.instances.get(w, (False, ""))[0]}
        if not wanted:
            return set()
        rows = (
            await session.scalars(
                select(ConnectorLink.instance_id).where(
                    ConnectorLink.asset_id == asset_id,
                    ConnectorLink.instance_id.in_(wanted),
                    ConnectorLink.stale.is_(False),
                )
            )
        ).all()
        return set(rows)

    # -- planning ----------------------------------------------------------------------------

    async def plan(self, session: AsyncSession, norm: Normalised) -> Plan:
        obj = norm.obj
        key = (obj.type_key, obj.external_id)
        idx = await self.index(session, norm.target)
        link = self.links.get(key)
        snap: Snap | None = None
        matched_by: list[str] | None = None
        inventory = False
        if obj.asset_id:
            inventory = True
            snap = idx.assets.get(obj.asset_id)
            if snap is None:
                return Plan(
                    "error", norm, message=f"asset {obj.asset_id} is not a live asset of type {obj.type_key}"
                )
            if link is not None and link.asset_id != snap.id:
                return Plan(
                    "error", norm, message=f"the external id is linked to another asset ({link.asset_id})"
                )
            other = self.by_asset.get(snap.id)
            if other is not None and (other.type_key, other.external_id) != key:
                return Plan(
                    "error",
                    norm,
                    message=f"the asset is already linked to {other.external_id!r} of this connector",
                )
        elif link is not None:
            snap = self.snap(link.asset_id)
            if snap is None:
                found, deleted = await self.fetch_snap(session, link.asset_id)
                if found is None or deleted:
                    return Plan("skip", norm, link=link, message="asset is deleted")
                snap = found
        else:
            snap, matched_by, error = self.match(idx, norm)
            if error:
                return Plan("error", norm, message=error)
        if snap is None:
            data, changes, conflicting = self.create_data(norm)
            if self.inst.mode == "propose":
                if (obj.type_key, obj.external_id, norm.payload_hash) in self.rejected:
                    return Plan("ignored", norm, message="rejected earlier with the same data")
                return Plan("propose_create", norm, data=data, changes=changes, conflicting=conflicting)
            return Plan("create", norm, data=data, changes=changes, conflicting=conflicting)
        linked = link is not None and link.asset_id == snap.id
        if (
            linked
            and link is not None
            and link.payload_hash == norm.payload_hash
            and link.asset_version == snap.version
        ):
            return Plan("unchanged", norm, asset=snap, link=link, inventory=inventory)
        if snap.placeholder:
            sources: dict[str, SourceRow] = {}
            others: set[str] = set()
        else:
            sources = await self.sources_of(session, snap.id)
            others = await self.live_others(session, snap.id, sources.values())
        data, changes, locked, conflicting = self.merge(norm, snap, sources, others)
        common: dict[str, Any] = {
            "asset": snap,
            "link": link if linked else None,
            "matched_by": matched_by,
            "inventory": inventory,
            "data": data,
            "changes": changes,
            "locked": locked,
            "conflicting": conflicting,
        }
        if not linked:
            if self.inst.mode == "propose" and not inventory:
                if (obj.type_key, obj.external_id, norm.payload_hash) in self.rejected:
                    return Plan("ignored", norm, message="rejected earlier with the same data")
                return Plan("propose_link", norm, **common)
            return Plan("link", norm, **common)
        return Plan("update" if data else "unchanged", norm, **common)
