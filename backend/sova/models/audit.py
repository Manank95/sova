"""Append-only audit log. UPDATE/DELETE are blocked by a DB trigger."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = created_at_col()
    actor_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    object_type: Mapped[str | None] = mapped_column(String(60))
    object_id: Mapped[str | None] = mapped_column(String(100))
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    session_id: Mapped[str | None] = mapped_column(String(100))

    __table_args__ = (
        CheckConstraint("actor_kind IN ('user','agent','system','risk_engine')", name="actor_kind"),
        Index("ix_audit_log_object", "object_type", "object_id"),
        # The audit-log view: one action, newest first (migration 0018).
        Index("ix_audit_log_action_ts", "action", "ts"),
    )


class IdempotencyKey(Base):
    """One mutation request of `/api/v1` (migration 0011). A repeat of the same
    `Idempotency-Key` returns `response` and changes nothing. `response` holds the
    result and a hash of the request body, so a key reused for a different request is
    refused rather than answered with someone else's result."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    actor: Mapped[str] = mapped_column(String(100), nullable=False)
    route: Mapped[str] = mapped_column(String(200), nullable=False)
    response: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (Index("ix_idempotency_keys_created_at", "created_at"),)
