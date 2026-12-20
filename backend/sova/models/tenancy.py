"""Users, portfolios, and grants. Multi-tenant from day one (single user today)."""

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


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    # 'owner' runs the platform; 'invited' users get access only via grants.
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="invited")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = created_at_col()
    # The person's Display choices (P5 M7, migration 0018): {mode, palette, font, radius,
    # density, ticker}; NULL until they save any. Looks only, never a permission.
    display: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    __table_args__ = (CheckConstraint("role IN ('owner','invited')", name="role"),)


class Portfolio(Base):
    __tablename__ = "portfolios"

    id: Mapped[uuid.UUID] = uuid_pk()
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    base_currency: Mapped[str] = mapped_column(String(10), nullable=False, default="USD")
    # 'live' rows can exist for future planning, but no execution path accepts them
    # until the live gate opens (ADR-0005).
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="paper")
    initial_capital: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal("0")
    )
    # Capital reserved for the owner's manual decisions; agents must never touch it.
    reserved_capital: Mapped[Decimal] = mapped_column(
        Numeric(20, 4), nullable=False, default=Decimal("0")
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint("mode IN ('paper','live')", name="mode"),
        CheckConstraint("reserved_capital >= 0", name="reserved_nonneg"),
    )


class PortfolioGrant(Base):
    __tablename__ = "portfolio_grants"

    id: Mapped[uuid.UUID] = uuid_pk()
    portfolio_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("portfolios.id"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False, index=True
    )
    # view: read-only; trade: may act within limits; manage: full control incl. grants.
    scope: Mapped[str] = mapped_column(String(20), nullable=False)
    granted_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at_col()
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("scope IN ('view','trade','manage')", name="scope"),
        UniqueConstraint("portfolio_id", "user_id", "scope"),
    )


# ---------------------------------------------------------------- access and plans (P5)
# Sections decide what a user may SEE; a plan decides what they may SPEND (chat, agents,
# intelligence). Controls, operations, review and access admin are admin-only and are not
# representable here: the CHECK below refuses them (docs/design/p5-dashboard-plan.md §4).
GRANTABLE_SECTIONS = (
    "performance",
    "portfolio",
    "positions",
    "calls",
    "themes",
    "news",
    "reports",
)
ADMIN_SECTIONS = ("review", "ops", "controls", "access")
CAPABILITIES = ("chat", "agents", "intelligence")


class Plan(Base):
    """A named set of metered capabilities. `entitlements` is
    `{capability: {"enabled": bool, ...limits}}` for each of CAPABILITIES."""

    __tablename__ = "plans"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    entitlements: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()


class UserAccess(Base):
    """What one invited user may see. Owners need no row: they see everything."""

    __tablename__ = "user_access"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), primary_key=True
    )
    sections: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    report_kinds: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    hide_amounts: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    plan_key: Mapped[str] = mapped_column(
        String(40), ForeignKey("plans.key"), nullable=False, default="family"
    )
    # Per-user changes on top of the plan, same shape as Plan.entitlements.
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    updated_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "sections <@ ARRAY[" + ",".join(f"'{s}'" for s in GRANTABLE_SECTIONS) + "]::text[]",
            name="grantable_sections",
        ),
    )
