"""...

An event is one headline; a theme is the thing several storylines are symptoms of
("hawkish Fed + AI unwind": equities, gold and crypto falling together). Themes persist:
they go dormant when nothing new arrives and are re-activated when it does, so a
statement made in September can be linked to the move it causes in November.

- `themes`: one row per theme with its current reading (main cause, stage, affected
  instruments, outliers, what to watch) and a centroid embedding for retrieval.
- `theme_events`: membership. `role='current'` for events of the theme itself,
  `role='antecedent'` for older events the analysis named as causes or precedents.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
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
