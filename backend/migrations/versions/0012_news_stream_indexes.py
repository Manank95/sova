"""news_stream_indexes

Revision ID: 0012_news_stream_indexes
Revises: 0011_idempotency_search
Create Date: 2026-12-20

Additive only: six indexes on `events` for the dashboard's news views (P5 M2,
docs/design/p5-dashboard-plan.md §6.4). No table, column or row changes.

Measured on the dev database at 128k events (EXPLAIN ANALYZE, before): the stream had no
index on `discovered_at`, so every page read all 36k triaged rows and sorted them
(25-40 ms, growing with the table by 2-4k rows a day); counting an event's folded copies
was a sequential scan (47 ms).

- `ix_events_discovered_at_id` (discovered_at, id): the stream's order and its keyset
  cursor, the `since` / `until` window, the untriaged list, the per-feed 30-day counts.
- `ix_events_created_by_id_discovered_at`: the stream of one feed (`?source=`).
- `ix_events_importance_discovered_at`: `?min_importance=`. Few events are important, so
  without it the planner reads every triaged row to find them (31 ms, measured).
- `ix_events_country_discovered_at` ((geo ->> 'country'), discovered_at): `?country=`.
  A rare country otherwise walks the whole stream to find nothing.
- `ix_events_duplicate_of` ((attrs ->> 'duplicate_of')) WHERE attrs ? 'duplicate_of':
  the near-identical events folded into each event of a page.
- `ix_events_triage_symbols` GIN ((attrs -> 'triage') -> 'affected_symbols'): `?symbol=`,
  as a jsonb containment.

Each is built CONCURRENTLY: the worker inserts events around the clock and must not wait
for a build.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_news_stream_indexes"
down_revision: str | None = "0011_idempotency_search"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# name -> (columns or expressions, extra keyword arguments of create_index)
INDEXES: dict[str, tuple[list, dict]] = {
    "ix_events_discovered_at_id": (["discovered_at", "id"], {}),
    "ix_events_created_by_id_discovered_at": (["created_by_id", "discovered_at"], {}),
    "ix_events_importance_discovered_at": (["importance", "discovered_at"], {}),
    "ix_events_country_discovered_at": ([sa.text("(geo ->> 'country')"), "discovered_at"], {}),
    "ix_events_duplicate_of": (
        [sa.text("(attrs ->> 'duplicate_of')")],
        {"postgresql_where": sa.text("attrs ? 'duplicate_of'")},
    ),
    "ix_events_triage_symbols": (
        [sa.text("((attrs -> 'triage') -> 'affected_symbols')")],
        {"postgresql_using": "gin"},
    ),
}


def upgrade() -> None:
    """Safe to run again after a failure part-way, the way 0011 is: every build runs
    outside the migration's transaction (CONCURRENTLY cannot run inside one), so an
    earlier index is already there when a later one fails and the revision is not yet
    stamped. `IF NOT EXISTS` skips what was built; a concurrent build that failed leaves
    an INVALID index under the same name, which `IF NOT EXISTS` would keep forever, so a
    leftover that is not valid is dropped first."""
    with op.get_context().autocommit_block():
        for name, (columns, options) in INDEXES.items():
            if not op.get_context().as_sql:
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
            op.create_index(
                op.f(name),
                "events",
                columns,
                postgresql_concurrently=True,
                if_not_exists=True,
                **options,
            )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in reversed(INDEXES):
            op.drop_index(
                op.f(name), table_name="events", postgresql_concurrently=True, if_exists=True
            )
