"""ISMS change requests (four-eyes approval for lowering the protection of crown jewels).

Revision ID: isms_0002
Revises: isms_0001
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from assetra.core.db import JSONType

revision = "isms_0002"
down_revision = "isms_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "isms_change_request",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("confidentiality", sa.Integer(), nullable=True),
        sa.Column("integrity", sa.Integer(), nullable=True),
        sa.Column("availability", sa.Integer(), nullable=True),
        sa.Column("override", sa.Boolean(), nullable=False),
        sa.Column("justification", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("before", JSONType, nullable=False),
        sa.Column("after", JSONType, nullable=False),
        sa.Column("base_state", JSONType, nullable=False),
        sa.Column("requested_by", sa.String(36), nullable=True),
        sa.Column("requested_by_name", sa.String(200), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.String(36), nullable=True),
        sa.Column("decided_by_name", sa.String(200), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name="fk_isms_change_request_asset_id_asset", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_isms_change_request"),
    )
    op.create_index("ix_isms_change_request_asset_id", "isms_change_request", ["asset_id"])
    op.create_index(
        "uq_isms_change_request_pending",
        "isms_change_request",
        ["asset_id"],
        unique=True,
        sqlite_where=sa.text("status = 'pending'"),
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("uq_isms_change_request_pending", table_name="isms_change_request")
    op.drop_index("ix_isms_change_request_asset_id", table_name="isms_change_request")
    op.drop_table("isms_change_request")
