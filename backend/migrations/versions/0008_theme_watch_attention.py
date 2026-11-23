"""theme_watch_items + theme_watch_hits + theme_attention

Revision ID: 0008_theme_watch_attention
Revises: 0007_themes
Create Date: 2026-11-23

Additive only (three new tables, nothing existing is altered):
- `theme_watch_items` / `theme_watch_hits`: the "watch next" items a theme analysis issued
  and the later events that matched them, at most one hit per (item, event) - how a theme's
  foresight is scored (sova/intelligence/themes.py, docs/design/themes.md).
- `theme_attention`: one GDELT DOC 2.0 coverage-volume and tone reading per theme per pass
  (sova/intelligence/theme_attention.py).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0008_theme_watch_attention"
down_revision: str | None = "0007_themes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _attrs() -> sa.Column:
    return sa.Column(
        "attrs",
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text("'{}'::jsonb"),
    )


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    )


def upgrade() -> None:
    op.create_table(
        "theme_watch_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("theme_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("what", sa.Text(), nullable=False),
        sa.Column("by_when", sa.String(120), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("embedding", Vector(1024), nullable=True),
        _attrs(),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["themes.id"], name="fk_theme_watch_items_theme_id_themes"
        ),
    )
    op.create_index("ix_theme_watch_items_theme_id", "theme_watch_items", ["theme_id"])
    op.create_index("ix_theme_watch_items_expires_at", "theme_watch_items", ["expires_at"])
    op.create_table(
        "theme_watch_hits",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("watch_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("theme_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("similarity", sa.Numeric(5, 4), nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
        _attrs(),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["watch_item_id"],
            ["theme_watch_items.id"],
            name="fk_theme_watch_hits_watch_item_id_theme_watch_items",
        ),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["themes.id"], name="fk_theme_watch_hits_theme_id_themes"
        ),
        sa.ForeignKeyConstraint(
            ["event_id"], ["events.id"], name="fk_theme_watch_hits_event_id_events"
        ),
        sa.UniqueConstraint(
            "watch_item_id", "event_id", name="uq_theme_watch_hits_watch_item_id_event_id"
        ),
    )
    op.create_index("ix_theme_watch_hits_watch_item_id", "theme_watch_hits", ["watch_item_id"])
    op.create_index("ix_theme_watch_hits_theme_id", "theme_watch_hits", ["theme_id"])
    op.create_index("ix_theme_watch_hits_event_id", "theme_watch_hits", ["event_id"])
    op.create_table(
        "theme_attention",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("theme_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("timespan", sa.String(12), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("volume_latest", sa.Numeric(12, 6), nullable=True),
        sa.Column("volume_avg", sa.Numeric(12, 6), nullable=True),
        sa.Column("volume_ratio", sa.Numeric(10, 4), nullable=True),
        sa.Column("tone_latest", sa.Numeric(8, 4), nullable=True),
        sa.Column("tone_avg", sa.Numeric(8, 4), nullable=True),
        sa.Column("tone_delta", sa.Numeric(8, 4), nullable=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
        _attrs(),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["theme_id"], ["themes.id"], name="fk_theme_attention_theme_id_themes"
        ),
    )
    op.create_index(
        "ix_theme_attention_theme_id_fetched_at", "theme_attention", ["theme_id", "fetched_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_theme_attention_theme_id_fetched_at", table_name="theme_attention")
    op.drop_table("theme_attention")
    op.drop_index("ix_theme_watch_hits_event_id", table_name="theme_watch_hits")
    op.drop_index("ix_theme_watch_hits_theme_id", table_name="theme_watch_hits")
    op.drop_index("ix_theme_watch_hits_watch_item_id", table_name="theme_watch_hits")
    op.drop_table("theme_watch_hits")
    op.drop_index("ix_theme_watch_items_expires_at", table_name="theme_watch_items")
    op.drop_index("ix_theme_watch_items_theme_id", table_name="theme_watch_items")
    op.drop_table("theme_watch_items")
