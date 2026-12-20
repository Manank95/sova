"""Chat sessions, their messages, and proposals (P5 M3, migration 0013).

Chat is per user: every query on these tables takes the caller's user id. A session is
never read through "view as". Deleting is soft (`deleted_at`).

A proposal is a drafted owner action that does nothing by itself: it holds the exact
request the owner would send, why the agent suggests it, the rows it rests on, and the
state it was drafted against (`expected`), so accepting a proposal whose ground has
moved is refused the way the controls refuse a stale screen (lessons/0028).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk

MESSAGE_STATUSES = ("running", "complete", "cancelled", "error")
PROPOSAL_STATUSES = ("proposed", "accepted", "rejected", "expired")
PROPOSAL_KINDS = ("action", "param", "allocation")


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # Off: this conversation can read but never draft a proposal or ask for a launch.
    actions_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # A launch the agent asked for, waiting for the user's explicit confirmation in
    # their next request ({token, tool, args, summary, created_at}); cleared by any
    # next message, confirmed or not.
    pending_launch: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = created_at_col()
    updated_at: Mapped[datetime] = created_at_col()
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set by POST .../cancel from any process; the turn loop reads it between steps.
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When a turn of this conversation first stored a successful call of a tool whose
    # output is untrusted (policy rule 5; migration 0018). Set once, never cleared: a long
    # chat does not forget what it read.
    read_untrusted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (Index("ix_chat_sessions_user_id_updated_at", "user_id", "updated_at"),)


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[uuid.UUID] = uuid_pk()
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_sessions.id"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(10), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The rows the answer cites: [{n, kind, id, label, untrusted, flagged}].
    refs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    # One summary per tool call: [{id, name, tier, args, ok, summary, refs, ms}]. Never
    # the tool's raw output.
    tool_calls: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id")
    )
    tokens_in: Mapped[int | None] = mapped_column(Integer)
    tokens_out: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="complete")
    created_at: Mapped[datetime] = created_at_col()
    # Written by the process running the turn while the message is `running` (migration
    # 0018): the sweep of abandoned turns reads it, so a live turn that sits inside one
    # slow tool is not taken for dead.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("role IN ('user','assistant')", name="role"),
        CheckConstraint("status IN ('running','complete','cancelled','error')", name="status"),
        Index("ix_chat_messages_session_id_created_at", "session_id", "created_at"),
        Index(
            "ix_chat_messages_running_session_id",
            "session_id",
            postgresql_where=text("status = 'running'"),
        ),
    )


class Proposal(Base):
    __tablename__ = "proposals"

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # {"action": ..., "params": {...}, "request": {"method", "path", "body"}}: the
    # request the owner would send, minus the reason they give when accepting.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    summary: Mapped[str] = mapped_column(String(300), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="proposed")
    # Who drafted it: 'chat_message' (id = the assistant message), 'agent_run', 'mcp'.
    created_by_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by_id: Mapped[str | None] = mapped_column(String(100))
    created_for: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id")
    )
    created_at: Mapped[datetime] = created_at_col()
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    # The audit row of the action an accepted proposal became.
    audit_id: Mapped[int | None] = mapped_column(BigInteger)
    # The state the proposal was drafted against; accept refuses when it has moved.
    expected: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint("kind IN ('action','param','allocation')", name="kind"),
        CheckConstraint("status IN ('proposed','accepted','rejected','expired')", name="status"),
        Index("ix_proposals_status_created_at", "status", "created_at"),
    )
