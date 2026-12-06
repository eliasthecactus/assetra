"""Connectors, runs, links, review queue and asset provenance (contract sections since 1.2)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from assetra.api.schemas.assets import Asset, SourceInfo
from assetra.api.schemas.common import PrincipalRef, UtcDatetime

RunStatus = Literal["queued", "running", "succeeded", "completed_with_errors", "failed", "cancelled"]
RunItemAction = Literal[
    "create",
    "update",
    "link",
    "propose_create",
    "propose_link",
    "skip",
    "error",
    "stale",
    "unstale",
    "relation_create",
    "relation_remove",
    "proposal_obsolete",
]


class ConnectorTarget(BaseModel):
    type_key: str
    type_name: str
    fields: list[str]
    create_only: list[str]
    match_rules: list[list[str]]
    relations: list[str]


class ConnectorKind(BaseModel):
    key: str
    name: str
    description: str
    module: str
    version: str
    available: bool
    config_schema: dict[str, Any]
    secrets_schema: dict[str, Any] | None
    targets: list[ConnectorTarget]
    default_schedule: str | None
    default_timeout_seconds: int
    supports_test: bool
    supports_partial: bool
    outbound_summary: str


class ConnectorKindList(BaseModel):
    items: list[ConnectorKind]


class RunCounts(BaseModel):
    seen: int = 0
    matched: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    proposed: int = 0
    skipped: int = 0
    errors: int = 0
    warnings: int = 0
    stale: int = 0
    unstale: int = 0
    relations_created: int = 0
    relations_removed: int = 0
    fields_locked: int = 0
    fields_conflicting: int = 0


class ConnectorRunSummary(BaseModel):
    id: str
    status: RunStatus
    dry_run: bool
    partial: bool
    queued_at: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    counts: RunCounts


class OutboundInfo(BaseModel):
    hosts: list[str]
    endpoints: list[str]
    dns_servers: list[str]
    dynamic: str | None


class ConnectorStats(BaseModel):
    links: int
    stale: int
    open_proposals: int


class ConnectorInstance(BaseModel):
    id: str
    kind: str
    kind_name: str
    kind_available: bool
    module: str
    name: str
    description: str
    enabled: bool
    mode: Literal["apply", "propose"]
    schedule: str | None
    timezone: str
    next_run_at: UtcDatetime | None
    stale_after_runs: int | None
    stale_guard_percent: int | None
    timeout_seconds: int
    match_rules: dict[str, list[list[str]]] | None
    effective_match_rules: dict[str, list[list[str]]]
    config: dict[str, Any]
    secrets_set: list[str]
    outbound: OutboundInfo
    last_run: ConnectorRunSummary | None
    last_success_at: UtcDatetime | None
    active_run: ConnectorRunSummary | None
    stats: ConnectorStats
    created_at: UtcDatetime
    created_by: PrincipalRef | None
    updated_at: UtcDatetime
    updated_by: PrincipalRef | None
    version: int


class ConnectorInstanceList(BaseModel):
    items: list[ConnectorInstance]


class ConnectorCreate(BaseModel):
    """Validated in the service (errors name request paths); only the shape is checked here."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(max_length=63)
    kind: str = Field(max_length=40)
    name: str = Field(max_length=400)
    description: str | None = Field(default=None, max_length=4000)
    enabled: bool = True
    mode: str = "apply"
    schedule: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    stale_after_runs: int | None = 3
    stale_guard_percent: int | None = 50
    timeout_seconds: int | None = None
    match_rules: dict[str, Any] | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, Any] | None = None


class ConnectorPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = None
    kind: str | None = None
    name: str | None = Field(default=None, max_length=400)
    description: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None
    mode: str | None = None
    schedule: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    stale_after_runs: int | None = None
    stale_guard_percent: int | None = None
    timeout_seconds: int | None = None
    match_rules: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    secrets: dict[str, str | None] | None = None


class TestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any] | None = None
    secrets: dict[str, str | None] | None = None


class KindTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str | None] | None = None


class TestDetail(BaseModel):
    label: str
    value: str


class TestResult(BaseModel):
    ok: bool
    message: str
    duration_ms: int
    details: list[TestDetail]


class RunScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset_ids: list[str] = Field(max_length=1000)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
    scope: RunScopeBody | None = None


class FailedScope(BaseModel):
    key: str
    message: str


class ConnectorRun(BaseModel):
    id: str
    connector_id: str
    connector_name: str
    kind: str
    status: RunStatus
    dry_run: bool
    partial: bool
    scope: dict[str, list[str]] | None
    trigger: Literal["schedule", "manual", "event", "cli"]
    triggered_by: PrincipalRef | None
    job_run_id: str | None
    queued_at: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    duration_ms: int | None
    counts: RunCounts
    stale_phase: Literal["applied", "skipped_partial", "skipped_failed", "skipped_guard", "disabled"] | None
    failed_scopes: list[FailedScope]
    error: str | None
    items_total: int
    items_truncated: bool
    log_total: int
    log_truncated: bool


class AssetBrief(BaseModel):
    id: str
    name: str


class RelationEnd(BaseModel):
    id: str | None
    name: str


class RunItemRelation(BaseModel):
    type_key: str
    from_: RelationEnd = Field(alias="from", serialization_alias="from")
    to: RelationEnd

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)


class RunItem(BaseModel):
    seq: int
    action: RunItemAction
    type_key: str
    external_id: str | None
    asset: AssetBrief | None
    name: str
    changes: dict[str, Any]
    relation: RunItemRelation | None
    message: str | None


class RunLogLine(BaseModel):
    seq: int
    at: UtcDatetime
    level: Literal["debug", "info", "warning", "error"]
    message: str
    external_id: str | None


class LinkConnector(BaseModel):
    id: str
    name: str
    kind: str
    enabled: bool
    kind_available: bool


class AssetConnectorLink(BaseModel):
    connector: LinkConnector
    type_key: str
    external_id: str
    first_seen_at: UtcDatetime
    last_seen_at: UtcDatetime
    last_seen_run_id: str | None
    missed_runs: int
    stale: bool
    stale_since: UtcDatetime | None
    scope_keys: list[str]
    context: dict[str, Any]
    supports_refresh: bool


class LinkAsset(BaseModel):
    id: str
    name: str
    type_key: str
    status: str
    deleted: bool


class ConnectorLink(AssetConnectorLink):
    asset: LinkAsset


class AssetSources(BaseModel):
    stale: bool
    links: list[AssetConnectorLink]
    fields: dict[str, SourceInfo]


class LockChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lock: list[str] | None = Field(default=None, max_length=500)
    unlock: list[str] | None = Field(default=None, max_length=500)
    reason: str | None = None


# -- review queue ---------------------------------------------------------------------------------


class ProposalConnector(BaseModel):
    id: str
    name: str
    kind: str


class ProposalTarget(BaseModel):
    id: str
    name: str
    type_key: str
    status: str


class ProposalOther(BaseModel):
    id: str | None
    name: str
    type_key: str


class ProposalRelation(BaseModel):
    type_key: str
    direction: Literal["out", "in"]
    other: ProposalOther
    resolvable: bool


class ConnectorProposal(BaseModel):
    id: str
    connector: ProposalConnector
    kind: Literal["create", "link"]
    status: Literal["open", "accepted", "rejected", "obsolete"]
    type_key: str
    type_name: str
    external_id: str
    name: str
    target: ProposalTarget | None
    matched_by: list[str] | None
    values: dict[str, Any]
    changes: dict[str, Any]
    relations: list[ProposalRelation]
    redacted_fields: list[str]
    context: dict[str, Any]
    first_run_id: str
    last_run_id: str
    created_at: UtcDatetime
    updated_at: UtcDatetime
    decided_by: PrincipalRef | None
    decided_at: UtcDatetime | None
    decision_comment: str | None
    result_asset_id: str | None


class ProposalOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    status: str | None = None
    owner_id: str | None = None
    org_unit_id: str | None = None
    location_id: str | None = None
    criticality: str | None = None
    attributes: dict[str, Any] | None = None
    tags: list[str] | None = None


class ProposalAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overrides: ProposalOverrides | None = None
    reason: str | None = Field(default=None, max_length=4000)


class ProposalReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=4000)


class ProposalAcceptResult(BaseModel):
    proposal: ConnectorProposal
    asset: Asset


class BulkAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(min_length=1, max_length=200)
    reason: str | None = Field(default=None, max_length=4000)


class BulkReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[str] = Field(min_length=1, max_length=200)
    comment: str | None = Field(default=None, max_length=4000)


class ProposalResult(BaseModel):
    id: str
    ok: bool
    status: int
    error: str | None
    asset_id: str | None


class ProposalResultList(BaseModel):
    results: list[ProposalResult]
