"""Core tables. Modules own their tables in their own packages and migration branches."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from assetra.core.db import Base, JSONType, utcnow, uuid7

# ---------------------------------------------------------------------------
# Organisation and principals
# ---------------------------------------------------------------------------


class OrgUnit(Base):
    __tablename__ = "org_unit"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(40), default="department")  # department, site, cost_centre
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("org_unit.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (UniqueConstraint("parent_id", "name"),)


class Principal(Base):
    """User, group or service account. Users from an IdP are matched on (idp, external_id)."""

    __tablename__ = "principal"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    kind: Mapped[str] = mapped_column(String(20))  # user, group, service
    idp: Mapped[str] = mapped_column(String(80))  # "local" or auth_source.id
    external_id: Mapped[str | None] = mapped_column(String(500))  # OIDC "<issuer>|<sub>"
    username: Mapped[str | None] = mapped_column(String(200), unique=True)  # local accounts only
    display_name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    totp_secret_enc: Mapped[str | None] = mapped_column(Text)  # AES-GCM encrypted
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    # Last accepted TOTP time step: a code (or an older one) is accepted only once, in every worker.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, default=None)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_break_glass: Mapped[bool] = mapped_column(Boolean, default=False)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None]
    last_login_at: Mapped[datetime | None]
    org_unit_id: Mapped[str | None] = mapped_column(ForeignKey("org_unit.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)

    __table_args__ = (UniqueConstraint("idp", "external_id"),)


class Role(Base):
    __tablename__ = "role"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    permissions: Mapped[list[str]] = mapped_column(default=list)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class RoleAssignment(Base):
    """Role granted to a principal, optionally limited to a scope.

    scope = {"types": [...], "org_units": [...ids], "locations": [...asset ids], "tags": [...names]}
    ``source`` is "manual" or "idp:<auth_source_id>"; IdP-sourced rows are rewritten at every login.
    """

    __tablename__ = "role_assignment"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    principal_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), index=True)
    role_key: Mapped[str] = mapped_column(ForeignKey("role.key", ondelete="CASCADE"))
    scope: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    source: Mapped[str] = mapped_column(String(120), default="manual")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class GroupMembership(Base):
    __tablename__ = "group_membership"

    group_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), primary_key=True)
    member_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), primary_key=True)


class AuthSource(Base):
    """External identity provider. kind: "oidc" (LDAP arrives with the auth-ldap module)."""

    __tablename__ = "auth_source"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)  # slug, used in URLs
    kind: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(200))
    preset: Mapped[str] = mapped_column(String(40), default="generic")  # entra, authentik, keycloak, generic
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    secret_enc: Mapped[str | None] = mapped_column(Text)
    # [{"claim": "groups", "value": "<group id>", "role_key": "viewer", "scope": {...}|null}]
    role_mapping: Mapped[list[Any]] = mapped_column(default=list)
    jit_provisioning: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ApiToken(Base):
    __tablename__ = "api_token"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    principal_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    prefix: Mapped[str] = mapped_column(String(16))  # first chars, shown in UI
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 hex
    scopes: Mapped[list[str]] = mapped_column(default=list)  # permission strings
    expires_at: Mapped[datetime | None]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class UserSession(Base):
    """Server-side browser session. ``id`` is the SHA-256 of the cookie value."""

    __tablename__ = "user_session"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    principal_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    auth_source: Mapped[str] = mapped_column(String(80))  # "local" or auth_source.id
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    expires_at: Mapped[datetime]
    reauth_at: Mapped[datetime | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(400))


class Setting(Base):
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONType, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class ModuleState(Base):
    __tablename__ = "module_state"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[str | None] = mapped_column(String(40))
    changed_at: Mapped[datetime] = mapped_column(default=utcnow)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_key"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    principal_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    method: Mapped[str] = mapped_column(String(10))
    path: Mapped[str] = mapped_column(String(500))
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[Any] = mapped_column(JSONType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)


# ---------------------------------------------------------------------------
# Asset engine
# ---------------------------------------------------------------------------


class AssetType(Base):
    """Type definition. ``schema`` holds the type's own fields; inherited fields are resolved at runtime.

    schema = {"fields": {name: FieldDef}, "relations": {...}, "statuses": [...]|null}
    ``custom_fields`` are designer-added fields on module types (module YAML stays untouched on upgrade).
    ``module`` is the owning module id, "core" for built-ins, NULL for custom types.
    """

    __tablename__ = "asset_type"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    icon: Mapped[str] = mapped_column(String(80), default="box")
    parent_key: Mapped[str | None] = mapped_column(ForeignKey("asset_type.key", ondelete="RESTRICT"))
    module: Mapped[str | None] = mapped_column(String(80))
    schema: Mapped[dict[str, Any]] = mapped_column(default=dict)
    custom_fields: Mapped[dict[str, Any]] = mapped_column(default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_abstract: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class RelationType(Base):
    __tablename__ = "relation_type"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))  # "runs on"
    inverse_name: Mapped[str] = mapped_column(String(200))  # "runs"
    from_types: Mapped[list[str]] = mapped_column(default=list)  # empty = any
    to_types: Mapped[list[str]] = mapped_column(default=list)
    cardinality: Mapped[str] = mapped_column(String(20), default="many_to_many")
    propagates_protection: Mapped[bool] = mapped_column(Boolean, default=False)
    module: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Asset(Base):
    __tablename__ = "asset"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    type_key: Mapped[str] = mapped_column(ForeignKey("asset_type.key", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(40), index=True)
    owner_id: Mapped[str | None] = mapped_column(ForeignKey("principal.id", ondelete="SET NULL"), index=True)
    org_unit_id: Mapped[str | None] = mapped_column(
        ForeignKey("org_unit.id", ondelete="SET NULL"), index=True
    )
    location_id: Mapped[str | None] = mapped_column(ForeignKey("asset.id", ondelete="SET NULL"), index=True)
    criticality: Mapped[str | None] = mapped_column(String(20))  # low, medium, high, very_high
    attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)
    search_text: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(36))
    updated_by: Mapped[str | None] = mapped_column(String(36))
    version: Mapped[int] = mapped_column(Integer, default=1)
    deleted_at: Mapped[datetime | None] = mapped_column(index=True)

    tags: Mapped[list[Tag]] = relationship(secondary="asset_tag", lazy="selectin", order_by="Tag.name")

    __table_args__ = (Index("ix_asset_name", "name"),)


class Relation(Base):
    __tablename__ = "relation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    type_key: Mapped[str] = mapped_column(ForeignKey("relation_type.key", ondelete="RESTRICT"))
    from_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), index=True)
    to_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), index=True)
    attributes: Mapped[dict[str, Any]] = mapped_column(default=dict)
    valid_from: Mapped[datetime | None]
    valid_to: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(36))
    # Since 1.2: None = manual, "connector:<instance id>" = created by that connector instance.
    origin: Mapped[str | None] = mapped_column(String(80), default=None)

    __table_args__ = (UniqueConstraint("type_key", "from_id", "to_id"),)


class Tag(Base):
    __tablename__ = "tag"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    colour: Mapped[str] = mapped_column(String(20), default="#64748b")
    scope: Mapped[str | None] = mapped_column(String(80))  # optional asset type key restriction
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AssetTag(Base):
    __tablename__ = "asset_tag"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[str] = mapped_column(
        ForeignKey("tag.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class AttributeSource(Base):
    __tablename__ = "attribute_source"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True)
    field: Mapped[str] = mapped_column(String(120), primary_key=True)
    source: Mapped[str] = mapped_column(String(80))  # ui, api, import, connector:<id>, ai
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    observed_at: Mapped[datetime] = mapped_column(default=utcnow)
    # Since 1.2: connector run that wrote the value, and who locked the field when and why.
    run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    locked_by: Mapped[str | None] = mapped_column(String(36), default=None)
    locked_at: Mapped[datetime | None] = mapped_column(default=None)
    lock_reason: Mapped[str | None] = mapped_column(Text, default=None)


class ChangeEvent(Base):
    """Append-only, hash-chained history and audit log. Never updated or deleted."""

    __tablename__ = "change_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(40))  # asset, relation, asset_type, role, auth, ...
    entity_id: Mapped[str | None] = mapped_column(String(80))
    asset_id: Mapped[str | None] = mapped_column(String(36), index=True)  # no FK: survives purge
    actor_id: Mapped[str | None] = mapped_column(String(36), index=True)
    actor_name: Mapped[str] = mapped_column(String(200))
    source: Mapped[str] = mapped_column(String(80))  # ui, api, import, cli, system, mcp, ai
    action: Mapped[str] = mapped_column(String(80))  # created, updated, deleted, login, ...
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info, high
    diff: Mapped[dict[str, Any]] = mapped_column(default=dict)
    reason: Mapped[str | None] = mapped_column(Text)
    token_id: Mapped[str | None] = mapped_column(String(36))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)
    at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    # Since 1.2: connector_id, connector_name, connector_kind, run_id, proposal_id, job_run_id; hashed if set
    context: Mapped[dict[str, Any] | None] = mapped_column(default=None)


class SavedView(Base):
    """Saved asset list view: filters, columns and sort as reflected in the list URL."""

    __tablename__ = "saved_view"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    owner_id: Mapped[str] = mapped_column(ForeignKey("principal.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    # {"type": "laptop", "status": "in_use", "filter": "...", "q": "...", "columns": [...], "sort": "-name"}
    query: Mapped[dict[str, Any]] = mapped_column(default=dict)
    shared: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


# ---------------------------------------------------------------------------
# Jobs and outbox (since 1.2, ADR 0007)
# ---------------------------------------------------------------------------

_ACTIVE_RUN = text("status IN ('queued', 'running')")
_BigId = BigInteger().with_variant(Integer(), "sqlite")


class JobSchedule(Base):
    """Cron schedule of a module job (``job:<job id>``) or a connector instance (``connector:<id>``)."""

    __tablename__ = "job_schedule"

    key: Mapped[str] = mapped_column(String(160), primary_key=True)
    job_id: Mapped[str] = mapped_column(String(120))
    owner_kind: Mapped[str] = mapped_column(String(20))  # job, connector
    owner_id: Mapped[str] = mapped_column(String(120))
    cron: Mapped[str] = mapped_column(String(120))
    default_cron: Mapped[str | None] = mapped_column(String(120), default=None)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(default=None)
    last_enqueued_at: Mapped[datetime | None] = mapped_column(default=None)
    last_skipped_at: Mapped[datetime | None] = mapped_column(default=None)
    last_run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(36), default=None)

    __table_args__ = (Index("ix_job_schedule_due", "enabled", "next_run_at"),)


class JobRun(Base):
    """Queue and history: one row per attempt of a job."""

    __tablename__ = "job_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    job_id: Mapped[str] = mapped_column(String(120))
    module_id: Mapped[str] = mapped_column(String(80))
    schedule_key: Mapped[str | None] = mapped_column(String(160), default=None)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    triggered_by: Mapped[str | None] = mapped_column(String(36), default=None)
    attempt: Mapped[int] = mapped_column(Integer, default=1)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    retry_of: Mapped[str | None] = mapped_column(String(36), default=None)
    dedupe_key: Mapped[str | None] = mapped_column(String(200), default=None)
    run_after: Mapped[datetime] = mapped_column(default=utcnow)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=300)
    lease_owner: Mapped[str | None] = mapped_column(String(120), default=None)
    lease_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    heartbeat_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    duration_ms: Mapped[int | None] = mapped_column(Integer, default=None)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        Index("ix_job_run_due", "status", "run_after"),
        Index("ix_job_run_job", "job_id", "created_at"),
        Index("ix_job_run_finished", "finished_at"),
        Index(
            "ix_job_run_lease",
            "lease_expires_at",
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        Index(
            "ux_job_run_dedupe",
            "dedupe_key",
            unique=True,
            postgresql_where=_ACTIVE_RUN,
            sqlite_where=_ACTIVE_RUN,
        ),
    )


class JobWorker(Base):
    """A process running the job runner (in-process or ``assetra worker``)."""

    __tablename__ = "job_worker"

    id: Mapped[str] = mapped_column(String(120), primary_key=True)
    hostname: Mapped[str] = mapped_column(String(200))
    pid: Mapped[int] = mapped_column(Integer)
    version: Mapped[str] = mapped_column(String(40))
    in_process: Mapped[bool] = mapped_column(Boolean, default=True)
    concurrency: Mapped[int] = mapped_column(Integer, default=2)
    running: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)


class EventOutbox(Base):
    """Every domain event, written in the transaction of the change (durable delivery)."""

    __tablename__ = "event_outbox"

    id: Mapped[int] = mapped_column(_BigId, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    actor_id: Mapped[str | None] = mapped_column(String(36), default=None)
    source: Mapped[str] = mapped_column(String(80))
    occurred_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    dispatched_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (
        Index(
            "ix_event_outbox_pending",
            "id",
            postgresql_where=text("dispatched_at IS NULL"),
            sqlite_where=text("dispatched_at IS NULL"),
        ),
        Index("ix_event_outbox_created", "created_at"),
    )


class EventDelivery(Base):
    """Delivery of one outbox event to one durable subscriber."""

    __tablename__ = "event_delivery"

    id: Mapped[int] = mapped_column(_BigId, primary_key=True, autoincrement=True)
    event_id: Mapped[int] = mapped_column(_BigId, ForeignKey("event_outbox.id", ondelete="CASCADE"))
    subscriber_id: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending, delivered, dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(default=utcnow)
    lease_owner: Mapped[str | None] = mapped_column(String(120), default=None)
    lease_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(Text, default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (
        UniqueConstraint("event_id", "subscriber_id", name="uq_event_delivery"),
        Index("ix_event_delivery_due", "status", "next_attempt_at"),
    )


# ---------------------------------------------------------------------------
# Connectors (since 1.2, ADR 0008)
# ---------------------------------------------------------------------------


class ConnectorInstance(Base):
    __tablename__ = "connector_instance"

    id: Mapped[str] = mapped_column(String(63), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    mode: Mapped[str] = mapped_column(String(10), default="apply")
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    secrets_enc: Mapped[str | None] = mapped_column(Text, default=None)
    schedule: Mapped[str | None] = mapped_column(String(120), default=None)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    stale_after_runs: Mapped[int | None] = mapped_column(Integer, default=3)
    stale_guard_percent: Mapped[int | None] = mapped_column(Integer, default=50)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=3600)
    match_rules: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(36), default=None)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(36), default=None)
    version: Mapped[int] = mapped_column(Integer, default=1)


class ConnectorRun(Base):
    __tablename__ = "connector_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    instance_id: Mapped[str] = mapped_column(ForeignKey("connector_instance.id", ondelete="CASCADE"))
    job_run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    dry_run: Mapped[bool] = mapped_column(Boolean, default=False)
    partial: Mapped[bool] = mapped_column(Boolean, default=False)
    scope: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    triggered_by: Mapped[str | None] = mapped_column(String(36), default=None)
    queued_at: Mapped[datetime] = mapped_column(default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    stale_phase: Mapped[str | None] = mapped_column(String(20), default=None)
    failed_scopes: Mapped[list[Any]] = mapped_column(default=list)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    items_total: Mapped[int] = mapped_column(Integer, default=0)
    items_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    log_total: Mapped[int] = mapped_column(Integer, default=0)
    log_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    kind_version: Mapped[str] = mapped_column(String(20), default="")

    __table_args__ = (
        Index("ix_connector_run_instance", "instance_id", "queued_at"),
        Index("ix_connector_run_status", "status"),
    )


class ConnectorRunItem(Base):
    __tablename__ = "connector_run_item"

    run_id: Mapped[str] = mapped_column(ForeignKey("connector_run.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(24))
    type_key: Mapped[str] = mapped_column(String(80))
    external_id: Mapped[str | None] = mapped_column(String(500), default=None)
    asset_id: Mapped[str | None] = mapped_column(String(36), default=None)
    name: Mapped[str] = mapped_column(String(300), default="")
    changes: Mapped[dict[str, Any]] = mapped_column(default=dict)
    relation: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    message: Mapped[str | None] = mapped_column(Text, default=None)

    __table_args__ = (
        PrimaryKeyConstraint("run_id", "seq", name="pk_connector_run_item"),
        Index("ix_connector_run_item_action", "run_id", "action"),
    )


class ConnectorRunLog(Base):
    __tablename__ = "connector_run_log"

    run_id: Mapped[str] = mapped_column(ForeignKey("connector_run.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(default=utcnow)
    level: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(String(500), default=None)

    __table_args__ = (PrimaryKeyConstraint("run_id", "seq", name="pk_connector_run_log"),)


class ConnectorLink(Base):
    """External id of an object in a connector's source, linked to the asset it became or matched."""

    __tablename__ = "connector_link"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    instance_id: Mapped[str] = mapped_column(ForeignKey("connector_instance.id", ondelete="CASCADE"))
    type_key: Mapped[str] = mapped_column(String(80))
    external_id: Mapped[str] = mapped_column(String(500))
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"))
    scope_keys: Mapped[list[str]] = mapped_column(default=list)
    context: Mapped[dict[str, Any]] = mapped_column(default=dict)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    missed_runs: Mapped[int] = mapped_column(Integer, default=0)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_since: Mapped[datetime | None] = mapped_column(default=None)
    payload_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    asset_version: Mapped[int | None] = mapped_column(Integer, default=None)

    __table_args__ = (
        UniqueConstraint("instance_id", "type_key", "external_id", name="uq_connector_link_ext"),
        UniqueConstraint("instance_id", "asset_id", name="uq_connector_link_asset"),
        Index("ix_connector_link_asset", "asset_id"),
        Index("ix_connector_link_stale", "instance_id", "stale"),
    )


class ConnectorProposal(Base):
    """Review queue entry of an instance in propose mode."""

    __tablename__ = "connector_proposal"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    instance_id: Mapped[str] = mapped_column(ForeignKey("connector_instance.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(10))  # create, link
    status: Mapped[str] = mapped_column(String(10), default="open")  # open, accepted, rejected, obsolete
    type_key: Mapped[str] = mapped_column(String(80))
    external_id: Mapped[str] = mapped_column(String(500))
    target_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("asset.id", ondelete="SET NULL"), default=None
    )
    name: Mapped[str] = mapped_column(String(300), default="")
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    payload_hash: Mapped[str] = mapped_column(String(64))
    matched_by: Mapped[list[Any] | None] = mapped_column(default=None)
    first_run_id: Mapped[str] = mapped_column(String(36))
    last_run_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(36), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    decision_comment: Mapped[str | None] = mapped_column(Text, default=None)
    result_asset_id: Mapped[str | None] = mapped_column(String(36), default=None)

    __table_args__ = (
        Index(
            "ux_connector_proposal_open",
            "instance_id",
            "type_key",
            "external_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
            sqlite_where=text("status = 'open'"),
        ),
        Index("ix_connector_proposal_status", "status", "created_at"),
        Index("ix_connector_proposal_rejected", "instance_id", "type_key", "external_id", "payload_hash"),
    )


class RelationSource(Base):
    """A connector instance reporting a relation (created by it or also reported by it)."""

    __tablename__ = "relation_source"

    relation_id: Mapped[str] = mapped_column(ForeignKey("relation.id", ondelete="CASCADE"))
    instance_id: Mapped[str] = mapped_column(ForeignKey("connector_instance.id", ondelete="CASCADE"))
    scope_keys: Mapped[list[str]] = mapped_column(default=list)
    first_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_seen_run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    missed_runs: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        PrimaryKeyConstraint("relation_id", "instance_id", name="pk_relation_source"),
        Index("ix_relation_source_instance", "instance_id"),
    )
