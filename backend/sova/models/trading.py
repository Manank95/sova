"""Strategies and the execution audit chain:
prediction -> signal -> decision -> order -> fill -> lot/position.

Every hop records who/why, so any position can be traced back to the events
and evidence that motivated it. Fills are append-only (DB trigger).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk

STRATEGY_FAMILIES = ("quant", "algo", "short_term", "long_term", "ai", "custom")
STRATEGY_STATUSES = ("draft", "staged", "backtest", "paper", "paused", "live", "retired")
SIGNAL_ACTIONS = ("buy", "sell", "close", "hold", "rebalance")
DECISION_STATUSES = ("proposed", "approved", "rejected", "expired", "executed")
ORDER_STATUSES = ("new", "submitted", "partially_filled", "filled", "cancelled", "rejected")


class Strategy(Base):
    __tablename__ = "strategies"

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    family: Mapped[str] = mapped_column(String(20), nullable=False)
    markets: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="draft")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Owner-authored strategies get close monitoring on the dashboard.
    is_custom: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "family IN ('quant','algo','short_term','long_term','ai','custom')",
            name="family",
        ),
        CheckConstraint(
            "status IN ('draft','staged','backtest','paper','paused','live','retired')",
            name="status",
        ),
    )


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[uuid.UUID] = uuid_pk()
    strategy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), nullable=False, index=True
    )
    skill_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skill_versions.id")
    )
    prediction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("predictions.id"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(12), nullable=False)
    strength: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    horizon: Mapped[str | None] = mapped_column(String(40))  # e.g. 'hours', 'days', 'months'
    rationale: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("action IN ('buy','sell','close','hold','rebalance')", name="action"),
    )


class Decision(Base):
    """The approval point. Risk checks are recorded on the decision itself."""

    __tablename__ = "decisions"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False, index=True
    )
    signal_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("signals.id"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False
    )
    decided_by_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    decided_by_id: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(12), nullable=False)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    notional: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    # Required: the recorded reason for every portfolio change.
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # [{"check": "max_position_pct", "passed": true, "detail": "..."}]
    risk_checks: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="proposed")
    created_at: Mapped[datetime] = created_at_col()
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "decided_by_kind IN ('user','agent','system','risk_engine')",
            name="decided_by_kind",
        ),
        CheckConstraint(
            "status IN ('proposed','approved','rejected','expired','executed')",
            name="status",
        ),
        CheckConstraint("action IN ('buy','sell','close','hold','rebalance')", name="action"),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[uuid.UUID] = uuid_pk()
    decision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("decisions.id"), nullable=False, index=True
    )
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False, index=True
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    order_type: Mapped[str] = mapped_column(String(10), nullable=False, default="market")
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    limit_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    stop_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    # Defense in depth: the DB itself refuses non-paper orders until the live
    # gate ships (constraint below is paper-only on purpose; see ADR-0005).
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="paper")
    broker: Mapped[str] = mapped_column(String(40), nullable=False, default="sim")
    broker_order_id: Mapped[str | None] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="new")
    placed_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("side IN ('buy','sell')", name="side"),
        CheckConstraint("order_type IN ('market','limit','stop')", name="order_type"),
        CheckConstraint("mode = 'paper'", name="paper_only"),
        CheckConstraint(
            "status IN ('new','submitted','partially_filled','filled','cancelled','rejected')",
            name="status",
        ),
        CheckConstraint("quantity > 0", name="quantity_positive"),
    )


class Fill(Base):
    """Executions. Append-only via DB trigger."""

    __tablename__ = "fills"

    id: Mapped[uuid.UUID] = uuid_pk()
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("orders.id"), nullable=False, index=True
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    fee: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, default=Decimal("0"))
    filled_at: Mapped[datetime] = created_at_col()

    __table_args__ = (CheckConstraint("quantity > 0", name="quantity_positive"),)


class Lot(Base):
    """Tax-lot tracking from day one — the future tax-strategist agent's hook."""

    __tablename__ = "lots"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False, index=True
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False, index=True
    )
    open_fill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("fills.id"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    quantity_remaining: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    cost_basis_per_unit: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    realized_pnl: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    # {"close_fill_ids": [...], "method": "FIFO"}
    close_detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    wash_sale_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class Position(Base):
    """Current holdings per portfolio+strategy+instrument (attribution stays honest)."""

    __tablename__ = "positions"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    avg_cost: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    updated_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        # Per-strategy attribution; NULL strategy = manual/owner position. NULLS
        # NOT DISTINCT keeps the manual bucket unique too (PG15+).
        UniqueConstraint(
            "portfolio_id", "strategy_id", "instrument_id", postgresql_nulls_not_distinct=True
        ),
    )


class Allocation(Base):
    """Capital split across strategies, with history. is_user_reserved buckets
    are untouchable by agents; limits can be user-set or workflow-suggested."""

    __tablename__ = "allocations"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False, index=True
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    target_pct: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False)
    min_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    max_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    loss_limit_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    profit_limit_pct: Mapped[Decimal | None] = mapped_column(Numeric(6, 3))
    is_user_reserved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    set_by_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    set_by_id: Mapped[str | None] = mapped_column(String(100))
    rationale: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[datetime] = created_at_col()
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "set_by_kind IN ('user','agent','system','risk_engine')", name="set_by_kind"
        ),
        CheckConstraint("target_pct >= 0 AND target_pct <= 100", name="target_pct_range"),
    )


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False
    )
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    equity: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    cash: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    exposure: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    positions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (UniqueConstraint("portfolio_id", "ts"),)


class RiskLimit(Base):
    """Deterministic risk-engine configuration. portfolio_id NULL = global."""

    __tablename__ = "risk_limits"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), index=True
    )
    key: Mapped[str] = mapped_column(String(60), nullable=False)
    # e.g. {"pct": 10} for max_position_pct; {"pct": 3} for max_daily_loss_pct
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    set_by_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    set_by_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "set_by_kind IN ('user','agent','system','risk_engine')", name="set_by_kind"
        ),
    )


class Backtest(Base):
    """The evidence register: a strategy is only 'validated' if a Backtest row
    with artifacts says so. Skill promotions and status changes reference these."""

    __tablename__ = "backtests"

    id: Mapped[uuid.UUID] = uuid_pk()
    strategy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), nullable=False, index=True
    )
    skill_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skill_versions.id")
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    universe: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # {"sharpe": ..., "max_drawdown_pct": ..., "hit_rate": ..., "trades": ...}
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    artifacts_path: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="running")
    started_at: Mapped[datetime] = created_at_col()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # 'degraded': the run completed but is not evidence (no trades, a universe symbol
    # without bars, or too few sessions) — see backtest.gate_reasons / promotion_blockers.
    __table_args__ = (
        CheckConstraint("status IN ('running','succeeded','degraded','failed')", name="status"),
    )
