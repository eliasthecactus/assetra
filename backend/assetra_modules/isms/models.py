"""ISMS tables (own migration branch ``isms``)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from assetra.core.db import Base, utcnow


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
