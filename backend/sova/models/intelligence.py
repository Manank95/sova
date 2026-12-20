"""Agents, versioned skills, agent runs, the message bus, and the predictions ledger.

The predictions ledger is the heart of the platform: predictions are
PRE-REGISTERED scoreable claims. Registration fields (claim, direction,
magnitude, horizon, confidence, registered_at) are immutable after insert —
enforced by a DB trigger (see migration) — so retrospective scoring can never
be gamed. Outcome fields are the only mutable part.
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
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk

AGENT_KINDS = ("orchestrator", "research", "strategy", "risk", "tax", "ingest")
SKILL_STATUSES = ("staged", "active", "retired", "rejected")
PREDICTION_STATUSES = ("open", "matured", "scored", "invalidated", "withdrawn")
DIRECTIONS = ("up", "down", "neutral", "volatile")


class Agent(Base):
    __tablename__ = "agents"

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    default_model: Mapped[str | None] = mapped_column(String(100))
    # e.g. {"schedule": "*/30 * * * *", "temperature": 0.2}
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('orchestrator','research','strategy','risk','tax','ingest')",
            name="kind",
        ),
    )


class Skill(Base):
    """A named capability (SOP/prompt/ruleset) owned by an agent or strategy."""

    __tablename__ = "skills"

    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id"), index=True
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    created_at: Mapped[datetime] = created_at_col()


class SkillVersion(Base):
    """Immutable content per version. Self-improvement = new staged version that
    must beat the incumbent on evidence before promotion (status -> active)."""

    __tablename__ = "skill_versions"

    id: Mapped[uuid.UUID] = uuid_pk()
    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skills.id"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)  # markdown SOP / prompt
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="staged")
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skill_versions.id")
    )
    # Evidence for promotion: backtest ids, calibration deltas, notes.
    evaluation: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # P5 M5 (migration 0016). Who activated it: a user id (dashboard) or "owner" (CLI);
    # NULL when the seed pack did. The owner's last decision on it, with their reason.
    promoted_by: Mapped[str | None] = mapped_column(String(100))
    decided_by: Mapped[str | None] = mapped_column(String(100))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("status IN ('staged','active','retired','rejected')", name="status"),
        UniqueConstraint("skill_id", "version"),
    )


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[uuid.UUID] = uuid_pk()
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id"), nullable=False, index=True
    )
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id")
    )
    trigger: Mapped[str] = mapped_column(String(20), nullable=False, default="schedule")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="running")
    started_at: Mapped[datetime] = created_at_col()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    output: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    error: Mapped[str | None] = mapped_column(Text)
    # Whose usage this is (metering, P5 plan §4). Set for chat turns; NULL for the
    # shared engine's runs, which belong to nobody in particular.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), index=True
    )

    __table_args__ = (
        CheckConstraint("trigger IN ('schedule','event','manual','message')", name="trigger"),
        CheckConstraint("status IN ('running','succeeded','failed')", name="status"),
    )


class AgentMessage(Base):
    """DB-backed inter-agent message bus. to_agent_id NULL means broadcast."""

    __tablename__ = "agent_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    from_agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id"), nullable=False
    )
    to_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id"), index=True
    )
    topic: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # Worker polling pattern: unprocessed messages first, FOR UPDATE SKIP LOCKED.
        Index(
            "ix_agent_messages_unprocessed",
            "created_at",
            postgresql_where="processed_at IS NULL",
        ),
    )


class Prediction(Base):
    __tablename__ = "predictions"

    id: Mapped[uuid.UUID] = uuid_pk()
    # --- Pre-registered, immutable after insert (DB trigger), including
    # attribution and rationale so calibration can never be re-attributed
    # or reasoning retroactively polished ---
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id"), index=True
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("strategies.id"), index=True
    )
    skill_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("skill_versions.id")
    )
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instruments.id"), index=True
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id")
    )
    market: Mapped[str | None] = mapped_column(String(40))
    direction: Mapped[str] = mapped_column(String(10), nullable=False)
    magnitude_min_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    magnitude_max_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    horizon_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    horizon_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    confidence: Mapped[Decimal] = mapped_column(Numeric(3, 2), nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    registered_at: Mapped[datetime] = created_at_col()
    # 'live' predictions are made in real time; 'retrodiction' ones are made by
    # replaying history with a time cutoff (as_of) to validate the pipeline.
    mode: Mapped[str] = mapped_column(String(12), nullable=False, default="live")
    as_of: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Registration extras (falsifier, base rate, magnitude basis) — immutable too.
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # --- Mutable outcome side ---
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="open", index=True)
    outcome: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    brier: Mapped[Decimal | None] = mapped_column(Numeric(6, 5))
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("direction IN ('up','down','neutral','volatile')", name="direction"),
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="confidence_range"),
        CheckConstraint(
            "status IN ('open','matured','scored','invalidated','withdrawn')", name="status"
        ),
        CheckConstraint("mode IN ('live','retrodiction')", name="mode"),
    )


class PredictionEvidence(Base):
    __tablename__ = "prediction_evidence"

    prediction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("predictions.id"), primary_key=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), primary_key=True, index=True
    )
