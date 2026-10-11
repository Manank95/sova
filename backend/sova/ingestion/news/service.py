"""News ingestion: NewsSource items -> documents (dedup by content hash)
-> entity links -> canonical events + claims. Deterministic, no LLM."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.ingestion.entities.linker import Gazetteer, link
from sova.ingestion.events.canonicalizer import upsert_event_from_document
from sova.models import Document, Source
from sova.providers.base import NewsItem, NewsSource, SourceNotEntitled

log = logging.getLogger(__name__)

# source name -> UTC day on which the "not entitled" skip was last logged at INFO.
# In-process (the worker is one process); a restart logs once more, which is fine.
_skip_logged: dict[str, date] = {}


@dataclass
class IngestStats:
    fetched: int = 0
    new_documents: int = 0
    duplicates: int = 0
    new_events: int = 0
    linked_instruments: int = 0
    errors: list[str] = field(default_factory=list)
    # Set when the source declined us softly (SourceNotEntitled: premium endpoint, quota);
    # not a failure, so `errors` stays empty and the worker summary shows the reason.
    skipped: str | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def content_hash(item: NewsItem) -> str:
    basis = (item.url or "") + "|" + item.title.strip().lower()
    if not item.url and item.text:
        basis += "|" + item.text.strip().lower()[:500]
    return hashlib.sha256(basis.encode()).hexdigest()


def ensure_source_row(session: Session, source: NewsSource, url: str | None = None) -> Source:
    row = session.execute(select(Source).where(Source.name == source.name)).scalar_one_or_none()
    if row is None:
        row = Source(kind=source.kind, name=source.name, url=url, config={})
        session.add(row)
        session.flush()
    return row


def ingest_source(
    session: Session, source: NewsSource, since: datetime | None = None, limit: int = 100
) -> IngestStats:
    stats = IngestStats()
    source_row = ensure_source_row(session, source, getattr(source, "url", None))
    items = source.fetch(since=since, limit=limit)
    gazetteer = Gazetteer.load(session)  # once per run, not per document
    stats.fetched = len(items)
    now = datetime.now(UTC)

    for item in items:
        if not item.title:
            continue
        h = content_hash(item)
        exists = session.execute(
            select(Document.id).where(Document.content_hash == h)
        ).scalar_one_or_none()
        if exists:
            stats.duplicates += 1
            continue
        doc = Document(
            source_id=source_row.id,
            external_id=(item.external_id or "")[:500] or None,
            url=item.url,
            title=item.title[:2000],
            published_at=item.published_at or now,
            content_hash=h,
            text_excerpt=(item.text or "")[:4000] or None,
            raw={**item.raw, "symbols": item.symbols},
        )
        session.add(doc)
        session.flush()
        stats.new_documents += 1

        try:
            links = link(session, f"{item.title}. {item.text or ''}", item.symbols, gazetteer)
            stats.linked_instruments += len(links.instrument_ids)
            _, created = upsert_event_from_document(
                session, doc, links, created_by_id=f"ingest.{source.name}"
            )
            if created:
                stats.new_events += 1
        except Exception as exc:  # keep ingesting; record the failure
            log.exception("canonicalization failed for %s", item.url)
            stats.errors.append(f"{item.url}: {type(exc).__name__}: {exc}")

    source_row.config = {
        **source_row.config,
        "last_fetch_at": now.isoformat(),
        "last_stats": stats.as_dict(),
    }
    return stats


def ingest_source_safe(
    session: Session, source: NewsSource, since: datetime | None = None, limit: int = 100
) -> IngestStats:
    """ingest_source inside a savepoint: one failing source can't poison the
    transaction for the others, and the failure is recorded on the source row."""
    try:
        with session.begin_nested():
            return ingest_source(session, source, since=since, limit=limit)
    except SourceNotEntitled as exc:
        reason = f"{type(exc).__name__}: {exc}"[:500]
        now = datetime.now(UTC)
        today = now.date()
        if _skip_logged.get(source.name) != today:
            _skip_logged[source.name] = today
            log.info("ingest skipped %s (not entitled today): %s", source.name, exc)
        else:
            log.debug("ingest skipped %s (not entitled today): %s", source.name, exc)
        row = ensure_source_row(session, source, getattr(source, "url", None))
        row.config = {**row.config, "last_skip": reason, "last_skip_at": now.isoformat()}
        stats = IngestStats()
        stats.skipped = reason
        return stats
    except Exception as exc:
        log.warning("ingest failed for %s: %s: %s", source.name, type(exc).__name__, exc)
        row = ensure_source_row(session, source, getattr(source, "url", None))
        row.config = {
            **row.config,
            "last_error": f"{type(exc).__name__}: {exc}"[:500],
            "last_error_at": datetime.now(UTC).isoformat(),
        }
        stats = IngestStats()
        stats.errors.append(f"{type(exc).__name__}: {exc}")
        return stats
