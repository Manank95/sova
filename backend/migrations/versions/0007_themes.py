"""themes + theme_events: the cross-event theme layer

Revision ID: 0007_themes
Revises: 0006_decision_shadow
Create Date: 2026-11-21

Research was one swarm per event; nothing aggregated events into the market-wide theme
they belong to, or linked today's move to the older statement that caused it (ledger
B56). `themes` holds one persistent row per theme (reading + centroid embedding),
`theme_events` its member events and the older antecedents an analysis named. See
sova/models/themes.py and sova/intelligence/themes.py.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0007_themes"
down_revision: str | None = "0006_decision_shadow"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "themes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("stage", sa.String(20), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_analysed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("embedding", Vector(1024), nullable=True),
        sa.Column(
            "attrs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_index("ix_themes_status", "themes", ["status"])
    op.create_index("ix_themes_last_event_at", "themes", ["last_event_at"])
    op.create_table(
        "theme_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("theme_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(12), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["themes.id"], name="fk_theme_events_theme_id_themes"
        ),
        sa.ForeignKeyConstraint(
            ["event_id"], ["events.id"], name="fk_theme_events_event_id_events"
        ),
        sa.UniqueConstraint("theme_id", "event_id", name="uq_theme_events_theme_id_event_id"),
    )
    op.create_index("ix_theme_events_theme_id", "theme_events", ["theme_id"])
    op.create_index("ix_theme_events_event_id", "theme_events", ["event_id"])


def downgrade() -> None:
    op.drop_index("ix_theme_events_event_id", table_name="theme_events")
    op.drop_index("ix_theme_events_theme_id", table_name="theme_events")
    op.drop_table("theme_events")
    op.drop_index("ix_themes_last_event_at", table_name="themes")
    op.drop_index("ix_themes_status", table_name="themes")
    op.drop_table("themes")
