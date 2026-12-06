"""Connector framework: instances, runs (items, log), links, proposals, relation sources; relation.origin and
attribute_source run and lock columns.

Revision ID: core_0004
Revises: core_0003
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from assetra.core.db import JSONType

revision = "core_0004"
down_revision = "core_0003"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def _ts(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, TS, nullable=nullable)


def _fk_instance(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["instance_id"],
        ["connector_instance.id"],
        name=f"fk_{table}_instance_id_connector_instance",
        ondelete="CASCADE",
    )


def upgrade() -> None:
    op.add_column("relation", sa.Column("origin", sa.String(80), nullable=True))
    op.add_column("attribute_source", sa.Column("run_id", sa.String(36), nullable=True))
    op.add_column("attribute_source", sa.Column("locked_by", sa.String(36), nullable=True))
    op.add_column("attribute_source", _ts("locked_at", nullable=True))
    op.add_column("attribute_source", sa.Column("lock_reason", sa.Text(), nullable=True))

    op.create_table(
        "connector_instance",
        sa.Column("id", sa.String(63), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("config", JSONType, nullable=False),
        sa.Column("secrets_enc", sa.Text(), nullable=True),
        sa.Column("schedule", sa.String(120), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("stale_after_runs", sa.Integer(), nullable=True),
        sa.Column("stale_guard_percent", sa.Integer(), nullable=True),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("match_rules", JSONType, nullable=True),
        _ts("created_at"),
        sa.Column("created_by", sa.String(36), nullable=True),
        _ts("updated_at"),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_connector_instance"),
    )

    op.create_table(
        "connector_run",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("instance_id", sa.String(63), nullable=False),
        sa.Column("job_run_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("dry_run", sa.Boolean(), nullable=False),
        sa.Column("partial", sa.Boolean(), nullable=False),
        sa.Column("scope", JSONType, nullable=True),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("triggered_by", sa.String(36), nullable=True),
        _ts("queued_at"),
        _ts("started_at", nullable=True),
        _ts("finished_at", nullable=True),
        sa.Column("counts", JSONType, nullable=False),
        sa.Column("stale_phase", sa.String(20), nullable=True),
        sa.Column("failed_scopes", JSONType, nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("items_total", sa.Integer(), nullable=False),
        sa.Column("items_truncated", sa.Boolean(), nullable=False),
        sa.Column("log_total", sa.Integer(), nullable=False),
        sa.Column("log_truncated", sa.Boolean(), nullable=False),
        sa.Column("kind_version", sa.String(20), nullable=False),
        _fk_instance("connector_run"),
        sa.PrimaryKeyConstraint("id", name="pk_connector_run"),
    )
    op.create_index("ix_connector_run_instance", "connector_run", ["instance_id", "queued_at"])
    op.create_index("ix_connector_run_status", "connector_run", ["status"])

    op.create_table(
        "connector_run_item",
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("type_key", sa.String(80), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("asset_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("changes", JSONType, nullable=False),
        sa.Column("relation", JSONType, nullable=True),
        sa.Column("message", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["connector_run.id"],
            name="fk_connector_run_item_run_id_connector_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "seq", name="pk_connector_run_item"),
    )
    op.create_index("ix_connector_run_item_action", "connector_run_item", ["run_id", "action"])

    op.create_table(
        "connector_run_log",
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        _ts("at"),
        sa.Column("level", sa.String(10), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["connector_run.id"],
            name="fk_connector_run_log_run_id_connector_run",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", "seq", name="pk_connector_run_log"),
    )

    op.create_table(
        "connector_link",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("instance_id", sa.String(63), nullable=False),
        sa.Column("type_key", sa.String(80), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=False),
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("scope_keys", JSONType, nullable=False),
        sa.Column("context", JSONType, nullable=False),
        _ts("first_seen_at"),
        _ts("last_seen_at"),
        sa.Column("last_seen_run_id", sa.String(36), nullable=True),
        sa.Column("missed_runs", sa.Integer(), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False),
        _ts("stale_since", nullable=True),
        sa.Column("payload_hash", sa.String(64), nullable=True),
        sa.Column("asset_version", sa.Integer(), nullable=True),
        _fk_instance("connector_link"),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name="fk_connector_link_asset_id_asset", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_connector_link"),
        sa.UniqueConstraint("instance_id", "type_key", "external_id", name="uq_connector_link_ext"),
        sa.UniqueConstraint("instance_id", "asset_id", name="uq_connector_link_asset"),
    )
    op.create_index("ix_connector_link_asset", "connector_link", ["asset_id"])
    op.create_index("ix_connector_link_stale", "connector_link", ["instance_id", "stale"])

    op.create_table(
        "connector_proposal",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("instance_id", sa.String(63), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("type_key", sa.String(80), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=False),
        sa.Column("target_asset_id", sa.String(36), nullable=True),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("matched_by", JSONType, nullable=True),
        sa.Column("first_run_id", sa.String(36), nullable=False),
        sa.Column("last_run_id", sa.String(36), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.Column("decided_by", sa.String(36), nullable=True),
        _ts("decided_at", nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("result_asset_id", sa.String(36), nullable=True),
        _fk_instance("connector_proposal"),
        sa.ForeignKeyConstraint(
            ["target_asset_id"],
            ["asset.id"],
            name="fk_connector_proposal_target_asset_id_asset",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_connector_proposal"),
    )
    open_only = sa.text("status = 'open'")
    op.create_index(
        "ux_connector_proposal_open",
        "connector_proposal",
        ["instance_id", "type_key", "external_id"],
        unique=True,
        postgresql_where=open_only,
        sqlite_where=open_only,
    )
    op.create_index("ix_connector_proposal_status", "connector_proposal", ["status", "created_at"])
    op.create_index(
        "ix_connector_proposal_rejected",
        "connector_proposal",
        ["instance_id", "type_key", "external_id", "payload_hash"],
    )

    op.create_table(
        "relation_source",
        sa.Column("relation_id", sa.String(36), nullable=False),
        sa.Column("instance_id", sa.String(63), nullable=False),
        sa.Column("scope_keys", JSONType, nullable=False),
        _ts("first_seen_at"),
        _ts("last_seen_at"),
        sa.Column("last_seen_run_id", sa.String(36), nullable=True),
        sa.Column("missed_runs", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["relation_id"],
            ["relation.id"],
            name="fk_relation_source_relation_id_relation",
            ondelete="CASCADE",
        ),
        _fk_instance("relation_source"),
        sa.PrimaryKeyConstraint("relation_id", "instance_id", name="pk_relation_source"),
    )
    op.create_index("ix_relation_source_instance", "relation_source", ["instance_id"])


def downgrade() -> None:
    for table in (
        "relation_source",
        "connector_proposal",
        "connector_link",
        "connector_run_log",
        "connector_run_item",
        "connector_run",
        "connector_instance",
    ):
        op.drop_table(table)
    with op.batch_alter_table("attribute_source") as batch:
        for col in ("lock_reason", "locked_at", "locked_by", "run_id"):
            batch.drop_column(col)
    with op.batch_alter_table("relation") as batch:
        batch.drop_column("origin")
