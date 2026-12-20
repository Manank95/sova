"""The knowledge graph: sources, documents, events, claims, entities, typed edges.

Knowledge is global (not per-tenant): it is the shared brain all agents read
and write. Tenancy applies to portfolios and trading, not to world knowledge.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from sova.db import Base
from sova.models._common import EMBEDDING_DIM, created_at_col, uuid_pk

SOURCE_KINDS = ("rss", "api", "edgar", "gdelt", "social", "manual", "agent")
ENTITY_KINDS = (
    "company",
    "person",
    "country",
    "region",
    "commodity",
    "currency",
    "crypto",
    "sector",
    "org",
    "instrument",
    "other",
)
NODE_TYPES = ("event", "entity", "prediction")
EDGE_RELATIONS = (
    "causes",
    "precedes",
    "correlates",
    "amplifies",
    "contradicts",
    "part_of",
    "affects",
    "derived_from",
    "links_to",
)


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    url: Mapped[str | None] = mapped_column(Text)
    # Learned reliability, updated by the retrospection loop as predictions score.
    reliability: Mapped[Decimal] = mapped_column(
        Numeric(3, 2), nullable=False, default=Decimal("0.50")
    )
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('rss','api','edgar','gdelt','social','manual','agent')",
            name="kind",
        ),
        CheckConstraint("reliability >= 0 AND reliability <= 1", name="reliability_range"),
    )


class Document(Base):
    """Raw ingested item (article, filing, post) kept for audit and re-processing."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("sources.id"), nullable=False, index=True
    )
    external_id: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    fetched_at: Mapped[datetime] = created_at_col()
    # SHA-256 of normalized content; the dedup key across sources.
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    text_excerpt: Mapped[str | None] = mapped_column(Text)
    raw: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Entity(Base):
    __tablename__ = "entities"

    id: Mapped[uuid.UUID] = uuid_pk()
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    # Canonical identifiers: {"ticker": "...", "cik": "...", "isin": "...", ...}
    canonical: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('company','person','country','region','commodity','currency',"
            "'crypto','sector','org','instrument','other')",
            name="kind",
        ),
        UniqueConstraint("kind", "name"),
    )


class Event(Base):
    """A canonicalized real-world happening. The node type of the graph brain."""

    __tablename__ = "events"

    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str] = mapped_column(Text, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    # Open taxonomy tag, e.g. 'geopolitics.conflict', 'macro.rates', 'filing.13f'
    event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    occurred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    discovered_at: Mapped[datetime] = created_at_col()
    # {"country": "IN", "region": "APAC", "lat": ..., "lon": ...} for the world map
    geo: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    importance: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, default=list)
    embedding = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(String(200), unique=True)
    # Set by the triage agent once importance/type/entities have been LLM-reviewed.
    triaged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    created_by_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="system")
    created_by_id: Mapped[str | None] = mapped_column(String(100))
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint(
            "created_by_kind IN ('user','agent','system','risk_engine')",
            name="created_by_kind",
        ),
        CheckConstraint(
            "importance IS NULL OR (importance >= 0 AND importance <= 1)",
            name="importance_range",
        ),
        # Substring search over titles for the dashboard search box (migration 0011).
        Index(
            "ix_events_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        # The dashboard's news stream (migration 0012): newest discovered first with
        # keyset paging; the same by feed, by importance and by country; the folded
        # copies of an event; and the events triage tied to a symbol.
        Index("ix_events_discovered_at_id", "discovered_at", "id"),
        Index("ix_events_created_by_id_discovered_at", "created_by_id", "discovered_at"),
        Index("ix_events_importance_discovered_at", "importance", "discovered_at"),
        Index("ix_events_country_discovered_at", text("(geo ->> 'country')"), "discovered_at"),
        Index(
            "ix_events_duplicate_of",
            text("(attrs ->> 'duplicate_of')"),
            postgresql_where=text("attrs ? 'duplicate_of'"),
        ),
        Index(
            "ix_events_triage_symbols",
            text("((attrs -> 'triage') -> 'affected_symbols')"),
            postgresql_using="gin",
        ),
        # The graph explorer (migration 0017): canonical events in the walk's rank order,
        # so the top events of an entity named by thousands are found by reading a few
        # hundred index rows (sova/api/v1/graph.py, `_mention_walk`).
        Index(
            "ix_events_graph_rank",
            text("COALESCE(importance, 0.25) DESC"),
            text("COALESCE(occurred_at, discovered_at) DESC"),
            "id",
            postgresql_where=text("NOT (attrs ? 'duplicate_of')"),
        ),
    )


class Claim(Base):
    """An atomic statement extracted from a document, tied to its evidence."""

    __tablename__ = "claims"

    id: Mapped[uuid.UUID] = uuid_pk()
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), nullable=False, index=True
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("documents.id"), index=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    claim_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2))
    extracted_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence_range",
        ),
    )


class EventEntity(Base):
    __tablename__ = "event_entities"

    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("events.id"), primary_key=True
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("entities.id"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(50), primary_key=True, default="subject")

    # The graph explorer counts the distinct events naming a busy entity from this alone
    # (migration 0017, sova/api/v1/graph.py `_mention_totals`).
    __table_args__ = (Index("ix_event_entities_entity_id_event_id", "entity_id", "event_id"),)


class Edge(Base):
    """Typed, weighted link between any two graph nodes (event/entity/prediction).

    Endpoints are polymorphic (type + id) rather than FKs so predictions and
    entities participate in the same graph as events. Integrity is enforced at
    the service layer; the graph gains flexibility in exchange.
    """

    __tablename__ = "edges"

    id: Mapped[uuid.UUID] = uuid_pk()
    src_type: Mapped[str] = mapped_column(String(12), nullable=False)
    src_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    dst_type: Mapped[str] = mapped_column(String(12), nullable=False)
    dst_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    relation: Mapped[str] = mapped_column(String(30), nullable=False)
    weight: Mapped[Decimal] = mapped_column(Numeric(4, 3), nullable=False, default=Decimal("0.5"))
    rationale: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_by_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="system")
    created_by_id: Mapped[str | None] = mapped_column(String(100))
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at_col()

    __table_args__ = (
        CheckConstraint("src_type IN ('event','entity','prediction')", name="src_type"),
        CheckConstraint("dst_type IN ('event','entity','prediction')", name="dst_type"),
        CheckConstraint(
            "relation IN ('causes','precedes','correlates','amplifies','contradicts',"
            "'part_of','affects','derived_from','links_to')",
            name="relation",
        ),
        Index("ix_edges_src", "src_type", "src_id"),
        Index("ix_edges_dst", "dst_type", "dst_id"),
    )
