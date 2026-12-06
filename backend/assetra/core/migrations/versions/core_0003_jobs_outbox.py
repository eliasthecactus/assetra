"""Job runner and durable outbox: job_schedule, job_run, job_worker, event_outbox, event_delivery;
change_event.context.

Revision ID: core_0003
Revises: core_0002
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from assetra.core.db import JSONType

revision = "core_0003"
down_revision = "core_0002"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)
BIG_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
ACTIVE = sa.text("status IN ('queued', 'running')")


def _ts(name: str, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, TS, nullable=nullable)


def upgrade() -> None:
    op.add_column("change_event", sa.Column("context", JSONType, nullable=True))

    op.create_table(
        "job_schedule",
        sa.Column("key", sa.String(160), nullable=False),
        sa.Column("job_id", sa.String(120), nullable=False),
        sa.Column("owner_kind", sa.String(20), nullable=False),
        sa.Column("owner_id", sa.String(120), nullable=False),
        sa.Column("cron", sa.String(120), nullable=False),
        sa.Column("default_cron", sa.String(120), nullable=True),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        _ts("next_run_at", nullable=True),
        _ts("last_enqueued_at", nullable=True),
        _ts("last_skipped_at", nullable=True),
        sa.Column("last_run_id", sa.String(36), nullable=True),
        _ts("updated_at"),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.PrimaryKeyConstraint("key", name="pk_job_schedule"),
    )
    op.create_index("ix_job_schedule_due", "job_schedule", ["enabled", "next_run_at"])

    op.create_table(
        "job_run",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("job_id", sa.String(120), nullable=False),
        sa.Column("module_id", sa.String(80), nullable=False),
        sa.Column("schedule_key", sa.String(160), nullable=True),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("triggered_by", sa.String(36), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("retry_of", sa.String(36), nullable=True),
        sa.Column("dedupe_key", sa.String(200), nullable=True),
        _ts("run_after"),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("lease_owner", sa.String(120), nullable=True),
        _ts("lease_expires_at", nullable=True),
        _ts("heartbeat_at", nullable=True),
        _ts("started_at", nullable=True),
        _ts("finished_at", nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("result", JSONType, nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_job_run"),
    )
    op.create_index("ix_job_run_due", "job_run", ["status", "run_after"])
    op.create_index("ix_job_run_job", "job_run", ["job_id", "created_at"])
    op.create_index("ix_job_run_finished", "job_run", ["finished_at"])
    running = sa.text("status = 'running'")
    op.create_index(
        "ix_job_run_lease", "job_run", ["lease_expires_at"], postgresql_where=running, sqlite_where=running
    )
    op.create_index(
        "ux_job_run_dedupe",
        "job_run",
        ["dedupe_key"],
        unique=True,
        postgresql_where=ACTIVE,
        sqlite_where=ACTIVE,
    )

    op.create_table(
        "job_worker",
        sa.Column("id", sa.String(120), nullable=False),
        sa.Column("hostname", sa.String(200), nullable=False),
        sa.Column("pid", sa.Integer(), nullable=False),
        sa.Column("version", sa.String(40), nullable=False),
        sa.Column("in_process", sa.Boolean(), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("running", sa.Integer(), nullable=False),
        _ts("started_at"),
        _ts("last_seen_at"),
        sa.PrimaryKeyConstraint("id", name="pk_job_worker"),
    )

    op.create_table(
        "event_outbox",
        sa.Column("id", BIG_ID, autoincrement=True, nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("payload", JSONType, nullable=False),
        sa.Column("actor_id", sa.String(36), nullable=True),
        sa.Column("source", sa.String(80), nullable=False),
        _ts("occurred_at"),
        _ts("created_at"),
        _ts("dispatched_at", nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_event_outbox"),
    )
    pending = sa.text("dispatched_at IS NULL")
    op.create_index(
        "ix_event_outbox_pending", "event_outbox", ["id"], postgresql_where=pending, sqlite_where=pending
    )
    op.create_index("ix_event_outbox_created", "event_outbox", ["created_at"])

    op.create_table(
        "event_delivery",
        sa.Column("id", BIG_ID, autoincrement=True, nullable=False),
        sa.Column("event_id", BIG_ID, nullable=False),
        sa.Column("subscriber_id", sa.String(160), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        _ts("next_attempt_at", nullable=True),
        sa.Column("lease_owner", sa.String(120), nullable=True),
        _ts("lease_expires_at", nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        _ts("delivered_at", nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["event_outbox.id"],
            name="fk_event_delivery_event_id_event_outbox",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_event_delivery"),
        sa.UniqueConstraint("event_id", "subscriber_id", name="uq_event_delivery"),
    )
    op.create_index("ix_event_delivery_due", "event_delivery", ["status", "next_attempt_at"])


def downgrade() -> None:
    for table in ("event_delivery", "event_outbox", "job_worker", "job_run", "job_schedule"):
        op.drop_table(table)
    with op.batch_alter_table("change_event") as batch:
        batch.drop_column("context")
