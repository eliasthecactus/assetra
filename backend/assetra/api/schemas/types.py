"""Asset type and relation type schemas (designer API)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from assetra.core.types.definitions import Cardinality, check_fields, check_key, check_statuses
from assetra.core.types.fields import FieldDef


class EffectiveField(FieldDef):
    model_config = ConfigDict(extra="forbid")

    name: str
    inherited_from: str
    custom: bool


class AssetType(BaseModel):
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
    effective_fields: list[EffectiveField]
    statuses: list[str]
    lineage: list[str]
    subtypes: list[str]
    editable: bool
    enabled: bool
    asset_count: int


class AssetTypeList(BaseModel):
    items: list[AssetType]


class TypeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    icon: str = Field("box", max_length=80)
    parent_key: str | None = None
    is_abstract: bool = False
    fields: dict[str, FieldDef] = Field(default_factory=dict)
    statuses: list[str] | None = None

    @field_validator("key")
    @classmethod
    def _key(cls, v: str) -> str:
        return check_key(v)

    @field_validator("fields")
    @classmethod
    def _fields(cls, v: dict[str, FieldDef]) -> dict[str, FieldDef]:
        return check_fields(v)

    @field_validator("statuses")
    @classmethod
    def _statuses(cls, v: list[str] | None) -> list[str] | None:
        return check_statuses(v)


class TypePatch(BaseModel):
    """Custom types: everything but ``custom_fields``. Module types: ``custom_fields`` only."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    icon: str | None = Field(None, max_length=80)
    is_abstract: bool | None = None
    fields: dict[str, FieldDef] | None = None
    statuses: list[str] | None = None
    custom_fields: dict[str, FieldDef] | None = None

    @field_validator("fields", "custom_fields")
    @classmethod
    def _fields(cls, v: dict[str, FieldDef] | None) -> dict[str, FieldDef] | None:
        return v if v is None else check_fields(v)

    @field_validator("statuses")
    @classmethod
    def _statuses(cls, v: list[str] | None) -> list[str] | None:
        return check_statuses(v)


class RelationType(BaseModel):
    key: str
    name: str
    inverse_name: str
    from_types: list[str]
    to_types: list[str]
    cardinality: Literal["one_to_one", "one_to_many", "many_to_one", "many_to_many"]
    propagates_protection: bool
    module: str | None
    editable: bool


class RelationTypeList(BaseModel):
    items: list[RelationType]


class RelationTypeCreate(BaseModel):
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


class RelationTypePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=200)
    inverse_name: str | None = Field(None, min_length=1, max_length=200)
    from_types: list[str] | None = None
    to_types: list[str] | None = None
    cardinality: Cardinality | None = None
    propagates_protection: bool | None = None
