"""Per-day fundamentals cache (migration 0005).

"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk


class FundamentalsSnapshot(Base):
    __tablename__ = "fundamentals_snapshots"

    id: Mapped[uuid.UUID] = uuid_pk()
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="yfinance")
    # Normalised FundamentalsRecord fields (see yfinance_fundamentals.FundamentalsRecord)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    missing: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    error: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        UniqueConstraint("symbol", "as_of", "source"),
        Index("ix_fundamentals_snapshots_as_of", "as_of"),
    )
