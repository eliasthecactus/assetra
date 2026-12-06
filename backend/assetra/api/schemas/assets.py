"""Asset, relation, search, import, tag, org unit and saved view schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from assetra.api.schemas.common import PrincipalRef, Ref, TagRef, UtcDatetime

Criticality = Literal["low", "medium", "high", "very_high"]


class ConnectorRefShort(BaseModel):
    id: str
    name: str
    kind: str


class SourceInfo(BaseModel):
    """``FieldProvenance`` of the contract."""

    source: str
    observed_at: UtcDatetime
    locked: bool
    connector: ConnectorRefShort | None = None
    run_id: str | None = None
    locked_by: PrincipalRef | None = None
    locked_at: UtcDatetime | None = None
    lock_reason: str | None = None


class Asset(BaseModel):
    id: str
    type_key: str
    type_name: str
    name: str
    status: str
    owner: PrincipalRef | None
    org_unit: Ref | None
    location: Ref | None
    criticality: Criticality | None
    attributes: dict[str, Any]
    redacted_fields: list[str]
    sources: dict[str, SourceInfo]
    stale: bool = False
    tags: list[TagRef]
    created_at: UtcDatetime
    updated_at: UtcDatetime
    created_by: str | None
    updated_by: str | None
    version: int
    deleted_at: UtcDatetime | None


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type_key: str
    name: str = Field(min_length=1, max_length=300)
    status: str | None = None
    owner_id: str | None = None
    org_unit_id: str | None = None
    location_id: str | None = None
    criticality: Criticality | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    reason: str | None = Field(None, max_length=2000)


class AssetPatch(BaseModel):
    """All optional; attributes are merged (null deletes a key); tags replace the current set."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=300)
    status: str | None = None
    owner_id: str | None = None
    org_unit_id: str | None = None
    location_id: str | None = None
    criticality: Criticality | None = None
    attributes: dict[str, Any] | None = None
    tags: list[str] | None = None
    reason: str | None = Field(None, max_length=2000)


# -- relations and impact ------------------------------------------------------


class RelationOther(BaseModel):
    id: str
    name: str
    type_key: str
    status: str


class RelationView(BaseModel):
    id: str
    type_key: str
    label: str
    direction: Literal["out", "in"]
    other: RelationOther
    attributes: dict[str, Any]
    valid_from: UtcDatetime | None
    valid_to: UtcDatetime | None
    created_at: UtcDatetime
    origin: Literal["manual", "connector"] = "manual"
    reported_by: list[Ref] = Field(default_factory=list)


class RelationViewList(BaseModel):
    items: list[RelationView]


class RelationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type_key: str
    target_id: str
    direction: Literal["out", "in"] = "out"
    attributes: dict[str, Any] = Field(default_factory=dict)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    reason: str | None = Field(None, max_length=2000)


class ImpactNode(BaseModel):
    id: str
    name: str
    type_key: str
    status: str
    criticality: Criticality | None
    side: Literal["root", "dependency", "dependent"]
    depth: int


class ImpactEdge(BaseModel):
    id: str
    type_key: str
    from_id: str
    to_id: str
    label: str


class ImpactGraph(BaseModel):
    nodes: list[ImpactNode]
    edges: list[ImpactEdge]


# -- bulk ------------------------------------------------------------------------


class BulkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["create"]
    data: AssetCreate


class BulkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["update"]
    id: str
    version: int
    data: AssetPatch


class BulkDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"]
    id: str


class BulkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operations: list[BulkCreate | BulkUpdate | BulkDelete] = Field(
        min_length=1, max_length=1000, json_schema_extra={"discriminator": {"propertyName": "op"}}
    )
    reason: str | None = Field(None, max_length=2000)


class BulkResultItem(BaseModel):
    index: int
    op: Literal["create", "update", "delete"]
    id: str
    version: int


class BulkResult(BaseModel):
    results: list[BulkResultItem]


# -- search ----------------------------------------------------------------------


class SearchHit(BaseModel):
    id: str
    name: str
    type_key: str
    type_name: str
    status: str
    snippet: str


class SearchResult(BaseModel):
    items: list[SearchHit]


# -- import ----------------------------------------------------------------------


class ImportError_(BaseModel):
    model_config = ConfigDict(title="ImportRowError")

    row: int
    field: str | None
    message: str


class ImportPreview(BaseModel):
    row: int
    action: Literal["create", "update", "unchanged", "error"]
    id: str | None
    name: str
    changes: dict[str, dict[str, Any]]


class ImportResult(BaseModel):
    dry_run: bool
    total: int
    created: int
    updated: int
    unchanged: int
    failed: int
    errors: list[ImportError_]
    preview: list[ImportPreview]


# -- tags, org units, principals, views -------------------------------------------


class TagOut(TagRef):
    scope: str | None
    usage: int


class TagList(BaseModel):
    items: list[TagOut]


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    colour: str = Field("#64748b", pattern=r"^#[0-9a-fA-F]{6}$")
    scope: str | None = None


class TagPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=100)
    colour: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")
    scope: str | None = None


class OrgUnitOut(BaseModel):
    id: str
    name: str
    kind: str
    parent_id: str | None


class OrgUnitList(BaseModel):
    items: list[OrgUnitOut]


OrgUnitKind = Literal["department", "site", "cost_centre", "team", "company"]


class OrgUnitCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    kind: OrgUnitKind = "department"
    parent_id: str | None = None


class OrgUnitPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    kind: OrgUnitKind | None = None
    parent_id: str | None = None


class PrincipalList(BaseModel):
    items: list[PrincipalRef]


class ViewQuery(BaseModel):
    """Asset list state as reflected in the list URL; unknown keys are kept for the UI."""

    model_config = ConfigDict(extra="allow")

    type: str | None = None
    status: str | None = None
    filter: str | None = None
    q: str | None = None
    columns: list[str] | None = None
    sort: str | None = None


class SavedView(BaseModel):
    id: str
    owner_id: str
    name: str
    query: ViewQuery
    shared: bool
    created_at: UtcDatetime
    updated_at: UtcDatetime


class SavedViewList(BaseModel):
    items: list[SavedView]


class SavedViewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    query: ViewQuery
    shared: bool = False


class SavedViewPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    query: ViewQuery | None = None
    shared: bool | None = None
