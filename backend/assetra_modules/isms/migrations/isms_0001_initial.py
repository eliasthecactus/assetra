"""ISMS protection requirements.

Revision ID: isms_0001
Revises:
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "isms_0001"
down_revision = None
branch_labels = ("isms",)
depends_on = "core_0001"


def upgrade() -> None:
    op.create_table(
        "isms_protection",
        sa.Column("asset_id", sa.String(36), nullable=False),
        sa.Column("confidentiality", sa.Integer(), nullable=True),
        sa.Column("integrity", sa.Integer(), nullable=True),
        sa.Column("availability", sa.Integer(), nullable=True),
        sa.Column("override", sa.Boolean(), nullable=False),
        sa.Column("justification", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["asset.id"], name="fk_isms_protection_asset_id_asset", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("asset_id", name="pk_isms_protection"),
    )


def downgrade() -> None:
    op.drop_table("isms_protection")
