"""ISMS tables (own migration branch ``isms``)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from assetra.core.db import Base, JSONType, utcnow, uuid7

PENDING = "pending"


class Protection(Base):
    """Protection requirement of one asset. Values 1..4 (low .. very high), NULL = not rated.

    Primary assets store their rating here; supporting assets only store manual overrides.
    """

    __tablename__ = "isms_protection"

    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), primary_key=True)
    confidentiality: Mapped[int | None]
    integrity: Mapped[int | None]
    availability: Mapped[int | None]
    override: Mapped[bool] = mapped_column(Boolean, default=False)
    justification: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(36))


class ChangeRequest(Base):
    """A held-back protection change of a crown jewel, waiting for a second person (four-eyes principle).

    ``base_state`` is the state the request was made against (asset version, stored protection row); an
    approval re-checks it so a stale request cannot overwrite later changes.
    """

    __tablename__ = "isms_change_request"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uuid7)
    asset_id: Mapped[str] = mapped_column(ForeignKey("asset.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default=PENDING)
    confidentiality: Mapped[int | None]
    integrity: Mapped[int | None]
    availability: Mapped[int | None]
    override: Mapped[bool] = mapped_column(Boolean, default=False)
    justification: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    before: Mapped[dict[str, Any]] = mapped_column(JSONType)
    after: Mapped[dict[str, Any]] = mapped_column(JSONType)
    base_state: Mapped[dict[str, Any]] = mapped_column(JSONType)
    requested_by: Mapped[str | None] = mapped_column(String(36))
    requested_by_name: Mapped[str] = mapped_column(String(200))
    requested_at: Mapped[datetime] = mapped_column(default=utcnow)
    decided_by: Mapped[str | None] = mapped_column(String(36))
    decided_by_name: Mapped[str | None] = mapped_column(String(200))
    decided_at: Mapped[datetime | None]
    decision_comment: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        # at most one pending request per asset
        Index(
            "uq_isms_change_request_pending",
            "asset_id",
            unique=True,
            sqlite_where=text("status = 'pending'"),
            postgresql_where=text("status = 'pending'"),
        ),
    )
