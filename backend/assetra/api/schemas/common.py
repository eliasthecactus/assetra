"""Schemas used across routers (see "Shared schemas" in docs/api-contract.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, WithJsonSchema, field_serializer

from assetra.core.models import ChangeEvent as ChangeEventRow


def _iso_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


# ISO 8601 UTC with "Z" suffix, as the contract requires.
UtcDatetime = Annotated[
    datetime,
    PlainSerializer(_iso_z, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "date-time"}, mode="serialization"),
]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
    total: int


class Ref(BaseModel):
    id: str
    name: str


class TagRef(BaseModel):
    id: str
    name: str
    colour: str


class PrincipalRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    display_name: str
    email: str | None = None
    kind: Literal["user", "group", "service"]


class Scope(BaseModel):
    types: list[str] = Field(default_factory=list)
    org_units: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class UiMenuItem(BaseModel):
    label: str
    route: str
    icon: str
    permission: str | None = None


class UiAssetTab(BaseModel):
    id: str
    label: str
    permission: str | None = None


class ModuleUi(BaseModel):
    menu: list[UiMenuItem] = Field(default_factory=list)
    asset_tabs: list[UiAssetTab] = Field(default_factory=list)


class ModuleInfo(BaseModel):
    id: str
    name: str
    version: str
    description: str
    depends_on: list[str]
    default_enabled: bool
    enabled: bool
    ui: ModuleUi


class ChangeContext(BaseModel):
    """Since 1.2: what a history event belongs to (all keys optional)."""

    model_config = ConfigDict(extra="allow")

    connector_id: str | None = None
    connector_name: str | None = None
    connector_kind: str | None = None
    run_id: str | None = None
    proposal_id: str | None = None
    job_run_id: str | None = None


class ChangeEvent(BaseModel):
    id: int
    entity_type: str
    entity_id: str | None
    asset_id: str | None
    actor_id: str | None
    actor_name: str
    source: str
    action: str
    severity: Literal["info", "high"]
    diff: dict[str, Any]
    reason: str | None
    at: UtcDatetime
    context: ChangeContext | None = None

    @field_serializer("context")
    def _context(self, value: ChangeContext | None) -> dict[str, Any] | None:
        return value.model_dump(exclude_none=True) if value is not None else None

    @classmethod
    def from_row(cls, ev: ChangeEventRow, diff: dict[str, Any] | None = None) -> ChangeEvent:
        return cls(
            id=ev.id,
            entity_type=ev.entity_type,
            entity_id=ev.entity_id,
            asset_id=ev.asset_id,
            actor_id=ev.actor_id,
            actor_name=ev.actor_name,
            source=ev.source,
            action=ev.action,
            severity="high" if ev.severity == "high" else "info",
            diff=(ev.diff or {}) if diff is None else diff,
            reason=ev.reason,
            at=ev.at,
            context=ChangeContext.model_validate(ev.context) if ev.context else None,
        )
