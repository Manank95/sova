"""Tradeable instruments and market data bars."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk

ASSET_CLASSES = ("equity", "etf", "crypto", "forex", "commodity", "future", "index")


class Instrument(Base):
    __tablename__ = "instruments"

    id: Mapped[uuid.UUID] = uuid_pk()
    symbol: Mapped[str] = mapped_column(String(40), nullable=False)
    exchange: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    asset_class: Mapped[str] = mapped_column(String(20), nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="USD")
    name: Mapped[str | None] = mapped_column(String(300))
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id"), index=True
    )
    # Structural trading constraints the risk engine enforces, e.g.
    # {"leveraged": 3, "max_holding_days": 2} for decay-prone leveraged ETFs.
    # {"display_only": true}: a price to show, not a thing to research (`researchable`).
    constraints: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "asset_class IN ('equity','etf','crypto','forex','commodity','future','index')",
            name="asset_class",
        ),
        UniqueConstraint("symbol", "exchange"),
    )


def researchable() -> Any:
    """Instruments the models may be told about: all but the display-only ones."""
    return Instrument.constraints["display_only"].astext.is_distinct_from("true")


def fund_known() -> Any:
    """Instruments of the fund: all but those only the owner's manual account has met. Their
    existence says what the owner picked, so search and the instrument page leave them out."""
    return Instrument.is_active.is_(True) | Instrument.meta["manual_only"].astext.is_distinct_from(
        "true"
    )


class Bar(Base):
    """OHLCV bar. Plain indexed table for now; partitioning is a later migration."""

    __tablename__ = "bars"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False
    )
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timeframe: Mapped[str] = mapped_column(String(8), nullable=False)  # '1m','1h','1d'
    open: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    high: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    low: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    close: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    volume: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    source: Mapped[str | None] = mapped_column(String(50))

    __table_args__ = (UniqueConstraint("instrument_id", "timeframe", "ts"),)


class CorporateAction(Base):
    """A split (or reverse split) seen for an instrument and applied to the stored bars and
    the paper ledger exactly once (sova/execution/corporate_actions.py, lessons/0025).
    `ratio` is new shares per old share: 2 for a 2-for-1 split, 0.1 for a 1-for-10."""

    __tablename__ = "corporate_actions"

    id: Mapped[uuid.UUID] = uuid_pk()
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="split")
    ex_date: Mapped[date] = mapped_column(Date, nullable=False)
    ratio: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    source: Mapped[str | None] = mapped_column(String(50))
    # what was changed: lots, positions, orders scaled / cancelled, bars re-pulled / scaled
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint("kind IN ('split')", name="kind"),
        CheckConstraint("ratio > 0", name="ratio_positive"),
        UniqueConstraint("instrument_id", "kind", "ex_date"),
    )
