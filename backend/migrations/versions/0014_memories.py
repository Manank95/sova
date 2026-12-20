"""memories

Revision ID: 0014_memories
Revises: 0013_chat
Create Date: 2026-12-20

Additive only. P5 M4 (docs/design/p5-dashboard-plan.md §10, sova/models/memory.py):

- `memories`: owner notes to agents (preference / decision / correction / fact), with
  provenance, the proposal flow (proposed -> active | superseded | rejected), soft delete
  and supersede-on-edit history. CHECKs: the kinds and statuses, the text length, a scope
  that names who reads the note and never the fund's controls, and "an agent's note is
  active only with a person's decision on it".

No existing table, column or row changes. Safe to run again after a failure part-way:
every step tolerates having been done.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014_memories"
down_revision: str | None = "0013_chat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Kept literal on purpose: a migration states the schema of its day, whatever the model
# says later (sova/models/memory.py holds the same values).
KINDS = "('preference','decision','correction','fact')"
STATUSES = "('proposed','active','superseded','deleted','rejected')"
SCOPE_PATTERN = r"^[a-z0-9][a-z0-9_.:-]{0,99}$"
SCOPE_FORBIDDEN = (
    r"(risk|limit|allocat|bound|promot|paper_?mode|live|real_?money|broker|user|access|admin"
    r"|permission|grant|entitle|plan|reserve|order)"
)


def _uuid(name: str, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def upgrade() -> None:
    # The foreign keys take a brief lock on `users`; give up rather than queue behind a
    # long job and stall the worker.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "memories",
        _uuid("id", nullable=False),
        _uuid("user_id", nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("scope", sa.String(100), nullable=False, server_default="all"),
        sa.Column("text", sa.String(500), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="proposed"),
        sa.Column("created_by_kind", sa.String(10), nullable=False),
        sa.Column("created_by_id", sa.String(100)),
        sa.Column("created_via", sa.String(20), nullable=False, server_default="api"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        _uuid("decided_by"),
        sa.Column("decision_reason", sa.Text()),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        _uuid("supersedes_id"),
        sa.Column(
            "audit_ids",
            postgresql.ARRAY(sa.BigInteger()),
            nullable=False,
            server_default=sa.text("'{}'::bigint[]"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_memories")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_memories_user_id_users")),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_memories_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"], ["memories.id"], name=op.f("fk_memories_supersedes_id_memories")
        ),
        sa.CheckConstraint(f"kind IN {KINDS}", name=op.f("ck_memories_kind")),
        sa.CheckConstraint(f"status IN {STATUSES}", name=op.f("ck_memories_status")),
        sa.CheckConstraint(
            "created_by_kind IN ('user','agent')", name=op.f("ck_memories_created_by_kind")
        ),
        sa.CheckConstraint(
            "char_length(text) BETWEEN 3 AND 500", name=op.f("ck_memories_text_length")
        ),
        sa.CheckConstraint(
            f"scope ~ '{SCOPE_PATTERN}' AND scope !~ '{SCOPE_FORBIDDEN}'",
            name=op.f("ck_memories_scope"),
        ),
        sa.CheckConstraint(
            "created_by_kind = 'user' OR status IN ('proposed','rejected') "
            "OR decided_by IS NOT NULL",
            name=op.f("ck_memories_agent_needs_decision"),
        ),
        sa.CheckConstraint(
            "status <> 'deleted' OR deleted_at IS NOT NULL", name=op.f("ck_memories_deleted_at")
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_memories_user_id_status_created_at",
        "memories",
        ["user_id", "status", "created_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_memories_user_id_status_created_at", table_name="memories", if_exists=True)
    op.drop_table("memories", if_exists=True)
