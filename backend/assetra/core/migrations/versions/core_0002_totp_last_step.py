"""Persist the last accepted TOTP time step per principal (replay protection across workers and restarts).

Revision ID: core_0002
Revises: core_0001
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "core_0002"
down_revision = "core_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("principal", sa.Column("totp_last_step", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("principal") as batch:
        batch.drop_column("totp_last_step")
