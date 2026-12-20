"""idempotency_search

Revision ID: 0011_idempotency_search
Revises: 0010_access_plans
Create Date: 2026-12-20

Additive only. P5 M1 (docs/design/p5-dashboard-plan.md §5, §6.8):

- `idempotency_keys`: one row per mutation request the dashboard sent, so a retried POST
  or PUT (a double click, a dropped connection) returns the first answer and has no
  second effect.
- `pg_trgm` and a trigram index on `events.title` for the search box. A substring match
  over the event titles was a 170 ms sequential scan at 128k rows; the index keeps it
  in single-digit milliseconds as the table grows. It is built CONCURRENTLY because the
  worker inserts events around the clock and must not wait for the build.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_idempotency_search"
down_revision: str | None = "0010_access_plans"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TITLE_INDEX = "ix_events_title_trgm"


def upgrade() -> None:
    """Safe to run again after a failure part-way. The index build runs outside the
    migration's transaction (CONCURRENTLY cannot run inside one), so everything before it
    is already committed when it starts and the revision is not yet stamped: each earlier
    step therefore tolerates having been done. A concurrent build that fails leaves an
    INVALID index under the same name, which `IF NOT EXISTS` would then keep forever, so
    a leftover that is not valid is dropped before building."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("route", sa.String(200), nullable=False),
        sa.Column(
            "response",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_idempotency_keys")),
        if_not_exists=True,
    )
    op.create_index(
        op.f("ix_idempotency_keys_created_at"),
        "idempotency_keys",
        ["created_at"],
        if_not_exists=True,
    )
    with op.get_context().autocommit_block():
        if not op.get_context().as_sql:
            invalid = (
                op.get_bind()
                .execute(
                    sa.text(
                        "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                        "WHERE c.relname = :name AND NOT i.indisvalid"
                    ),
                    {"name": TITLE_INDEX},
                )
                .first()
            )
            if invalid is not None:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {TITLE_INDEX}")
        op.create_index(
            TITLE_INDEX,
            "events",
            ["title"],
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            TITLE_INDEX, table_name="events", postgresql_concurrently=True, if_exists=True
        )
    op.drop_index(
        op.f("ix_idempotency_keys_created_at"), table_name="idempotency_keys", if_exists=True
    )
    op.drop_table("idempotency_keys", if_exists=True)
