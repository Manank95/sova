"""Market themes: the cross-event layer (ledger B56, docs/design/themes.md).

An event is one headline; a theme is the thing several storylines are symptoms of
("hawkish Fed + AI unwind": equities, gold and crypto falling together). Themes persist:
they go dormant when nothing new arrives and are re-activated when it does, so a
statement made in September can be linked to the move it causes in November.

- `themes`: one row per theme with its current reading (main cause, stage, affected
  instruments, outliers, what to watch) and a centroid embedding for retrieval.
- `theme_events`: membership. `role='current'` for events of the theme itself,
  `role='antecedent'` for older events the analysis named as causes or precedents.
- `theme_watch_items` / `theme_watch_hits` (migration 0008): the "watch next" items each
  analysis issued and the later events that matched them - a theme's foresight, scored.
- `theme_attention` (0008): GDELT DOC 2.0 coverage volume and tone per theme per pass.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import EMBEDDING_DIM, created_at_col, uuid_pk

THEME_STATUSES = ("active", "dormant")
THEME_ROLES = ("current", "antecedent")


class Theme(Base):
    __tablename__ = "themes"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)  # the main cause, in two or three lines
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="active")
    # emerging | accelerating | peaking | fading (the analyst's reading, free text kept short)
    stage: Mapped[str | None] = mapped_column(String(20))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_analysed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=True)  # centroid of members
    # causal_chain, affected, outliers, watch_next, precedents, parent_theme_id, model ...
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        Index("ix_themes_status", "status"),
        Index("ix_themes_last_event_at", "last_event_at"),
    )


class ThemeEvent(Base):
    __tablename__ = "theme_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    theme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("themes.id"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(12), nullable=False, default="current")
    note: Mapped[str | None] = mapped_column(Text)  # why an antecedent matters
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (UniqueConstraint("theme_id", "event_id"),)


class ThemeWatchItem(Base):
    """One "watch next" item an analysis issued: a development the theme implies. It can
    be hit by an event discovered after `issued_at` and up to `expires_at`; an item with no
    hit by then is a miss. `retired_at` is set when a later analysis no longer lists it -
    the item stays scoreable until it expires (the claim was made). Rows are never edited
    after the fact except for `retired_at`, `embedding` (filled once) and `attrs.reissued`."""

    __tablename__ = "theme_watch_items"

    id: Mapped[uuid.UUID] = uuid_pk()
    theme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("themes.id"), nullable=False, index=True
    )
    what: Mapped[str] = mapped_column(Text, nullable=False)
    by_when: Mapped[str | None] = mapped_column(String(120))  # the analyst's own words
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=True)  # of `what`
    # terms: entity names / symbols the item names (overlap check); reissued: count
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (Index("ix_theme_watch_items_expires_at", "expires_at"),)


class ThemeWatchHit(Base):
    """A later event that matched a watch item: at most one row per (item, event)."""

    __tablename__ = "theme_watch_hits"

    id: Mapped[uuid.UUID] = uuid_pk()
    watch_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("theme_watch_items.id"), nullable=False, index=True
    )
    theme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("themes.id"), nullable=False, index=True
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    similarity: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)  # 1 - cosine dist
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)  # overlap
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (UniqueConstraint("watch_item_id", "event_id"),)


class ThemeAttention(Base):
    """One GDELT DOC 2.0 reading per theme per pass (intelligence/theme_attention.py):
    how much of the world's monitored news coverage matches the theme's query now against
    its trailing average, and the average tone of that coverage now against trailing.
    Append-only; `status='failed'` rows record a soft failure (throttled, non-JSON reply)."""

    __tablename__ = "theme_attention"

    id: Mapped[uuid.UUID] = uuid_pk()
    theme_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("themes.id"), nullable=False
    )
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    query: Mapped[str] = mapped_column(Text, nullable=False)
    timespan: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="ok")
    # volume: % of all coverage GDELT monitored in the time step that matched the query
    volume_latest: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    volume_avg: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    volume_ratio: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    # tone: GDELT average tone of the matching coverage (about -10 .. +10, 0 neutral)
    tone_latest: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    tone_avg: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    tone_delta: Mapped[Decimal | None] = mapped_column(Numeric(8, 4))
    window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    window_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # points, latest_points, error, terms ...
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (Index("ix_theme_attention_theme_id_fetched_at", "theme_id", "fetched_at"),)
