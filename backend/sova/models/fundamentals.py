"""Per-day fundamentals cache (migration 0005), read and written by
`sova.ingestion.fundamentals.yfinance_fundamentals`.

Why a table and not `instruments.meta`: the long-term screen reads ~500 NSE names a
week, but only shortlisted candidates become instruments. An instrument row per
universe name would silently enrol all 500 in the yfinance news watchlist and the
`bars.in` job (both iterate active equity instruments), blowing their budgets. The
cache therefore lives beside the instruments table, keyed by canonical symbol + day.

The model lives under `sova.models` so that importing the package registers the table
on `Base.metadata` (what `alembic check` / autogenerate compare against); the
ingestion package re-exports it for its callers.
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
