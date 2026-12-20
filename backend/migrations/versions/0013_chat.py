"""chat

Revision ID: 0013_chat
Revises: 0012_news_stream_indexes
Create Date: 2026-12-20

Additive only. P5 M3 (docs/design/p5-dashboard-plan.md §5, §8):

- `chat_sessions`, `chat_messages`: the chat dock's transcript, per user.
- `proposals`: owner actions an agent drafted; nothing happens until the owner accepts.
- `agent_runs.user_id` (nullable): whose usage a run is, so a plan's chat allowance can
  be metered. Existing rows and every existing writer leave it NULL.

Safe to run again after a failure part-way: every step tolerates having been done.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_chat"
down_revision: str | None = "0012_news_stream_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _uuid(name: str, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def _jsonb(name: str, default: str | None, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=nullable,
        server_default=sa.text(default) if default else None,
    )


def _ts(name: str, nullable: bool = True, default: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=nullable,
        server_default=sa.func.now() if default else None,
    )


def upgrade() -> None:
    # `agent_runs` is written around the clock; adding a column needs a brief exclusive
    # lock on it. Give up rather than queue behind a long job and stall the worker.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.create_table(
        "chat_sessions",
        _uuid("id", nullable=False),
        _uuid("user_id", nullable=False),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("actions_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        _jsonb("pending_launch", None, nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
        _ts("deleted_at"),
        _ts("cancel_requested_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_sessions")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_chat_sessions_user_id_users")
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_chat_sessions_user_id_updated_at",
        "chat_sessions",
        ["user_id", "updated_at"],
        if_not_exists=True,
    )
    op.execute(
        "ALTER TABLE agent_runs ADD COLUMN IF NOT EXISTS user_id uuid "
        "CONSTRAINT fk_agent_runs_user_id_users REFERENCES users (id)"
    )
    op.create_index(op.f("ix_agent_runs_user_id"), "agent_runs", ["user_id"], if_not_exists=True)
    op.create_table(
        "chat_messages",
        _uuid("id", nullable=False),
        _uuid("session_id", nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        _jsonb("refs", "'[]'::jsonb"),
        _jsonb("tool_calls", "'[]'::jsonb"),
        _uuid("agent_run_id"),
        sa.Column("tokens_in", sa.Integer()),
        sa.Column("tokens_out", sa.Integer()),
        sa.Column("cost_usd", sa.Numeric(12, 6)),
        sa.Column("status", sa.String(10), nullable=False, server_default="complete"),
        _ts("created_at", nullable=False, default=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_chat_messages")),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["chat_sessions.id"],
            name=op.f("fk_chat_messages_session_id_chat_sessions"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_runs.id"],
            name=op.f("fk_chat_messages_agent_run_id_agent_runs"),
        ),
        sa.CheckConstraint("role IN ('user','assistant')", name=op.f("ck_chat_messages_role")),
        sa.CheckConstraint(
            "status IN ('running','complete','cancelled','error')",
            name=op.f("ck_chat_messages_status"),
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_chat_messages_session_id_created_at",
        "chat_messages",
        ["session_id", "created_at"],
        if_not_exists=True,
    )
    op.create_table(
        "proposals",
        _uuid("id", nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        _jsonb("payload", "'{}'::jsonb"),
        sa.Column("summary", sa.String(300), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        _jsonb("evidence", "'[]'::jsonb"),
        sa.Column("status", sa.String(10), nullable=False, server_default="proposed"),
        sa.Column("created_by_kind", sa.String(20), nullable=False),
        sa.Column("created_by_id", sa.String(100)),
        _uuid("created_for"),
        _ts("created_at", nullable=False, default=True),
        _uuid("decided_by"),
        _ts("decided_at"),
        sa.Column("decision_reason", sa.Text()),
        sa.Column("audit_id", sa.BigInteger()),
        _jsonb("expected", "'{}'::jsonb"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_proposals")),
        sa.ForeignKeyConstraint(
            ["created_for"], ["users.id"], name=op.f("fk_proposals_created_for_users")
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_proposals_decided_by_users")
        ),
        sa.CheckConstraint(
            "kind IN ('action','param','allocation')", name=op.f("ck_proposals_kind")
        ),
        sa.CheckConstraint(
            "status IN ('proposed','accepted','rejected','expired')",
            name=op.f("ck_proposals_status"),
        ),
        if_not_exists=True,
    )
    op.create_index(
        "ix_proposals_status_created_at",
        "proposals",
        ["status", "created_at"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("ix_proposals_status_created_at", table_name="proposals", if_exists=True)
    op.drop_table("proposals", if_exists=True)
    op.drop_index(
        "ix_chat_messages_session_id_created_at", table_name="chat_messages", if_exists=True
    )
    op.drop_table("chat_messages", if_exists=True)
    op.drop_index(op.f("ix_agent_runs_user_id"), table_name="agent_runs", if_exists=True)
    op.execute("ALTER TABLE agent_runs DROP COLUMN IF EXISTS user_id")
    op.drop_index("ix_chat_sessions_user_id_updated_at", table_name="chat_sessions", if_exists=True)
    op.drop_table("chat_sessions", if_exists=True)
