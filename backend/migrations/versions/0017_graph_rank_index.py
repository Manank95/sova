"""graph_rank_index

Revision ID: 0017_graph_rank_index
Revises: 0016_skill_review
Create Date: 2026-12-20

Additive only: two indexes for the graph explorer (P5 M6, docs/design/p5-dashboard-plan.md
§6.4, sova/api/v1/graph.py). No table, column or row changes.

`ix_events_graph_rank` holds the canonical events (folded copies left out) in the walk's
rank order: triage importance (0.25 when untriaged), then time (occurred, else found),
then id. The top events of an entity are read by walking it and probing
`event_entities`' primary key, stopping at the per-node cap. Measured on the dev database
at 128k events and 58k mentions (EXPLAIN ANALYZE, inside a rolled-back transaction):

- the ten entities named by 1,000+ events, 12 each (a hop-2 frontier): 169 ms before
  (every mention joined to its event and sorted), 15 ms with the index;
- "United States" (15,212 mentions), 300 events: 126 ms before, 11 ms.

`ix_event_entities_entity_id_event_id` (entity_id, event_id) counts the distinct events naming
each busy entity from the index alone, for the walk's "links not read" figure: fifteen
entities with 1,000+ mentions, 48 ms before, 13 ms with it.

The expressions are written in the query as SQL text (`graph.EVENT_RANK`, `EVENT_TIME`,
`NOT_COPY`), not as bound parameters, so a prepared statement's generic plan still
matches the index. Built CONCURRENTLY: the worker inserts events around the clock.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_graph_rank_index"
down_revision: str | None = "0016_skill_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAME = "ix_events_graph_rank"
MENTIONS = "ix_event_entities_entity_id_event_id"


def _drop_invalid(name: str) -> None:
    """A concurrent build that failed leaves an INVALID index under the name, which
    `IF NOT EXISTS` would keep forever: drop it first."""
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
    """Re-runnable like 0012: outside the migration's transaction, `IF NOT EXISTS`, and an
    INVALID leftover of a failed concurrent build is dropped first."""
    with op.get_context().autocommit_block():
        _drop_invalid(NAME)
        op.create_index(
            op.f(NAME),
            "events",
            [
                sa.text("(coalesce(importance, 0.25)) DESC"),
                sa.text("(coalesce(occurred_at, discovered_at)) DESC"),
                "id",
            ],
            postgresql_where=sa.text("NOT (attrs ? 'duplicate_of')"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        _drop_invalid(MENTIONS)
        op.create_index(
            op.f(MENTIONS),
            "event_entities",
            ["entity_id", "event_id"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            op.f(MENTIONS),
            table_name="event_entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
        op.drop_index(op.f(NAME), table_name="events", postgresql_concurrently=True, if_exists=True)
