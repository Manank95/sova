"""Owner memory (P5 M4, migration 0014): notes to agents, never configuration.

A memory is one short plain-text note a user wants Sova's agents to keep in mind: a
preference ("answer in INR"), a decision ("no more calls on GDELT-only stories"), a
correction ("small cap means under $2 billion"), or a fact. It is shown to agents as a
labelled block (`sova.intelligence.memories.memories_block`) and changes nothing else:
it cannot carry a risk limit, an allocation, bounds, promotion, trading permissions or
access. The CHECKs below refuse the scopes that would aim at those; the content rule in
code refuses the texts (`memories.refusal`).

Lifecycle, every step one `audit_log` row (ids in `audit_ids`):
- an agent PROPOSES (`proposed`); the user accepts (`active`), accepts an edited text
  (the proposal becomes `superseded` by a new `active` row the user wrote), or rejects
  (`rejected`). An agent's row can be `active` only with a human decision on it (CHECK).
- the user creates a note directly (`active` at once).
- an edit is a NEW row that `supersedes_id` the old one, which becomes `superseded`: the
  text of a row never changes, so the history is kept.
- delete is soft (`deleted`, `deleted_at`) and reversible (restore -> `active`).

Rows belong to one user: every query takes the caller's user id.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import created_at_col, uuid_pk

MEMORY_KINDS = ("preference", "decision", "correction", "fact")
MEMORY_STATUSES = ("proposed", "active", "superseded", "deleted", "rejected")
MEMORY_TEXT_MIN, MEMORY_TEXT_MAX = 3, 500
# A scope names who the note is for: `all`, `chat`, an agent key or a strategy key. Words
# that would aim a note at the fund's controls are refused by the database as well as in
# code (`memories.scope_refusal`). Kept in step with sova/intelligence/memories.py.
SCOPE_PATTERN = r"^[a-z0-9][a-z0-9_.:-]{0,99}$"
# Whole words only (between the start, the end, `.`, `_`, `:` or `-`): `olive_oil` is a
# scope, `risk.limits` is not. Postgres regex: `(^|[._:-])word([._:-]|$)`.
SCOPE_FORBIDDEN = (
    r"(^|[._:-])(risk|limits?|allocations?|allocator|bounds?|promotions?|promote|paper_mode"
    r"|papermode|live|real_money|brokers?|users?|access|admins?|permissions?|grants?"
    r"|entitlements?|plans?|reserve|orders?)([._:-]|$)"
)


def _in(values: tuple[str, ...]) -> str:
    return "(" + ",".join(f"'{v}'" for v in values) + ")"


class Memory(Base):
    __tablename__ = "memories"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # No wide default: a row written without a scope is for chat (lessons/0031); the
    # column's server default says the same since migration 0018.
    scope: Mapped[str] = mapped_column(String(100), nullable=False, default="chat")
    text: Mapped[str] = mapped_column(String(MEMORY_TEXT_MAX), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="proposed")
    # Who wrote the text: 'user' (id = user id) or 'agent' (id = the chat message or the
    # agent run that proposed it); `created_via` says through which door.
    created_by_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    created_by_id: Mapped[str | None] = mapped_column(String(100))
    created_via: Mapped[str] = mapped_column(String(20), nullable=False, default="api")
    # Why it was written: the agent's reason (model-written) or the user's own.
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The rows a proposal rests on: [{kind, id, label}].
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, default=list)
    created_at: Mapped[datetime] = created_at_col()
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("memories.id")
    )
    audit_ids: Mapped[list[int]] = mapped_column(ARRAY(BigInteger), nullable=False, default=list)

    __table_args__ = (
        CheckConstraint(f"kind IN {_in(MEMORY_KINDS)}", name="kind"),
        CheckConstraint(f"status IN {_in(MEMORY_STATUSES)}", name="status"),
        CheckConstraint("created_by_kind IN ('user','agent')", name="created_by_kind"),
        CheckConstraint(
            f"char_length(text) BETWEEN {MEMORY_TEXT_MIN} AND {MEMORY_TEXT_MAX}",
            name="text_length",
        ),
        CheckConstraint(
            f"scope ~ '{SCOPE_PATTERN}' AND scope !~ '{SCOPE_FORBIDDEN}'", name="scope"
        ),
        # An agent's note reaches agents only through a person's decision.
        CheckConstraint(
            "created_by_kind = 'user' OR status IN ('proposed','rejected') "
            "OR decided_by IS NOT NULL",
            name="agent_needs_decision",
        ),
        CheckConstraint("status <> 'deleted' OR deleted_at IS NOT NULL", name="deleted_at"),
        Index("ix_memories_user_id_status_created_at", "user_id", "status", "created_at"),
        Index("ix_memories_supersedes_id", "supersedes_id"),
    )
