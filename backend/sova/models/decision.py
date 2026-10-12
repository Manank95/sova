"""decision_shadow (migration 0006): one row per (event, decision provider) with the
provider's answers to the triage pre-filter questions, written by
`sova.intelligence.decision_shadow` next to - never instead of - triage's verdict.

The shadow A/B (docs/research/jev-typesafe-2026-10.md) compares these rows with the
triage fields on `events` (`importance`, `event_type`, `attrs.triage`,
`attrs.injection_flag`) and, through `prediction_evidence`, with the Brier scores of
the predictions that followed. Triage's own verdict is never changed by a shadow row."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk


class DecisionShadow(Base):
    __tablename__ = "decision_shadow"

    id: Mapped[uuid.UUID] = uuid_pk()
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(20), nullable=False)  # 'jev' | 'llm'
    model: Mapped[str] = mapped_column(String(100), nullable=False)  # e.g. jev-1.13.0
    # Score `market_importance` normalised to 0-1 (level / top level) so it is directly
    # comparable with events.importance.
    importance_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    event_type: Mapped[str | None] = mapped_column(String(100))
    # Noul answers are probabilities, kept as such (>= 0.5 counts as a flag).
    needs_human_review: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    is_market_relevant: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    confidences: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    probabilities: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        UniqueConstraint("event_id", "provider"),
        Index("ix_decision_shadow_created_at", "created_at"),
    )
