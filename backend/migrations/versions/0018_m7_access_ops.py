"""m7_access_ops

Revision ID: 0018_m7_access_ops
Revises: 0017_graph_rank_index
Create Date: 2026-12-20

Additive only (P5 M7, docs/design/p5-dashboard-plan.md "M7 plan"; ledger B73). No row is
deleted and no existing value changes, except the one backfill named below.

- `memories`: index on `supersedes_id` (the edit chain is walked by it); the column default
  of `scope` becomes `chat` (it was `all`; every writer already names a scope, so this only
  narrows what a row written without one would mean, lessons/0031).
- `chat_messages`: `heartbeat_at`, written by a running turn every few seconds so a turn
  that sits inside one tool past the turn timeout is not taken for dead; a partial index
  on `(session_id) WHERE status = 'running'` for the sweep that looks for them.
- `chat_sessions.read_untrusted_at`: when a turn of the conversation first stored a
  successful call of a tool whose output is untrusted. It replaces a JSON containment
  search over every stored message of the session. Backfilled here from the same stored
  calls with the tool names as they stand today (`UNTRUSTED_TOOLS`), so a conversation
  that had read fetched text before this migration still counts as having read it.
- `users.display`: the person's Display choices (mode, palette, font, radius, density,
  ticker), NULL until they save any.
- `audit_log (action, ts)`: the audit-log view filters by action and pages by time. Built
  CONCURRENTLY in its own step (lessons/0013): the worker appends to this table all day.

No vector index: semantic search is not built (ledger B75).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_m7_access_ops"
down_revision: str | None = "0017_graph_rank_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

AUDIT_INDEX = "ix_audit_log_action_ts"
RUNNING_INDEX = "ix_chat_messages_running_session_id"
SUPERSEDES_INDEX = "ix_memories_supersedes_id"

# The tools whose output is untrusted on the day of this migration
# (`sova.tools.registry`, `output_untrusted`). A snapshot on purpose: a migration does not
# import application code that moves on.
UNTRUSTED_TOOLS = (
    "activity",
    "attention",
    "audit_chain",
    "decisions",
    "event_detail",
    "events",
    "exposure",
    "ops_health",
    "prediction_detail",
    "predictions",
    "read_report",
    "reports_index",
    "review_queue",
    "search",
    "sources",
    "strategies_board",
    "strategy_detail",
    "strategy_spec",
    "theme_detail",
    "theme_events",
    "theme_watch",
    "themes",
    "ticker",
)


def _drop_invalid(name: str) -> None:
    """A concurrent build that failed leaves an INVALID index under the name, which
    `IF NOT EXISTS` would keep forever: drop it first (as 0017 does)."""
    if op.get_context().as_sql:
        return
    invalid = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE c.relname = :name AND NOT i.indisvalid"
            ),
            {"name": name},
        )
        .first()
    )
    if invalid is not None:
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")


def upgrade() -> None:
    # Short locks only: each ALTER below adds a nullable column or changes a default (no
    # table rewrite). Give up instead of queueing behind a long transaction.
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS display JSONB")
    op.execute("ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS read_untrusted_at TIMESTAMPTZ")
    op.execute("ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ")
    op.execute("ALTER TABLE memories ALTER COLUMN scope SET DEFAULT 'chat'")
    op.create_index(SUPERSEDES_INDEX, "memories", ["supersedes_id"], if_not_exists=True)
    op.create_index(
        RUNNING_INDEX,
        "chat_messages",
        ["session_id"],
        postgresql_where=sa.text("status = 'running'"),
        if_not_exists=True,
    )
    # The backfill: the earliest stored assistant message of each session that holds a
    # successful call of an untrusted tool. Same predicate as the search it replaces.
    containment = " OR ".join(
        f'm.tool_calls @> \'[{{"name": "{name}", "ok": true}}]\'::jsonb' for name in UNTRUSTED_TOOLS
    )
    op.execute(
        "UPDATE chat_sessions s SET read_untrusted_at = found.at FROM ("
        "  SELECT m.session_id, min(m.created_at) AS at FROM chat_messages m"
        f"  WHERE m.role = 'assistant' AND ({containment})"
        "  GROUP BY m.session_id"
        ") found WHERE found.session_id = s.id AND s.read_untrusted_at IS NULL"
    )
    # Its own step, outside the migration's transaction, re-runnable.
    with op.get_context().autocommit_block():
        _drop_invalid(AUDIT_INDEX)
        op.create_index(
            AUDIT_INDEX,
            "audit_log",
            ["action", "ts"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            AUDIT_INDEX, table_name="audit_log", postgresql_concurrently=True, if_exists=True
        )
    op.execute("SET LOCAL lock_timeout = '15s'")
    op.drop_index(RUNNING_INDEX, table_name="chat_messages", if_exists=True)
    op.drop_index(SUPERSEDES_INDEX, table_name="memories", if_exists=True)
    op.execute("ALTER TABLE memories ALTER COLUMN scope SET DEFAULT 'all'")
    op.execute("ALTER TABLE chat_messages DROP COLUMN IF EXISTS heartbeat_at")
    op.execute("ALTER TABLE chat_sessions DROP COLUMN IF EXISTS read_untrusted_at")
    op.execute("ALTER TABLE users DROP COLUMN IF EXISTS display")
