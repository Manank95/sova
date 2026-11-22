"""What a structured source already has in the store, read ONCE when the sources are built
(before any network request, so no transaction waits on a feed for it).

The ingestion service identifies a document by a hash of URL + title. For EDGAR and GDELT
the title is something the adapter composes (form, item labels, ticker; or a headline that
depends on whether the slice's GKG file could be read), so the same filing or article could
be stored twice under two titles. These helpers give the adapters the stable identity the
feed itself provides — the accession number for a filing, the article URL for GDELT — so a
filing or article that is already stored is not emitted again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Document, Source

LOOKBACK_DAYS = 4  # the news job re-reads two days; the feeds reach back about two


def stored_external_ids(
    session: Session | None, kind: str, days: int = LOOKBACK_DAYS
) -> frozenset[str]:
    """`documents.external_id` of every document of this source kind fetched recently."""
    return _recent(session, Document.external_id, kind, days)


def stored_urls(session: Session | None, kind: str, days: int = LOOKBACK_DAYS) -> frozenset[str]:
    """`documents.url` of every document of this source kind fetched recently."""
    return _recent(session, Document.url, kind, days)


def _recent(session: Session | None, column, kind: str, days: int) -> frozenset[str]:
    if session is None:
        return frozenset()
    cutoff = datetime.now(UTC) - timedelta(days=days)
    rows = session.execute(
        select(column)
        .join(Source, Source.id == Document.source_id)
        .where(Source.kind == kind, Document.fetched_at >= cutoff, column.is_not(None))
    )
    return frozenset(str(value) for value in rows.scalars().all() if value)


def last_fetch_times(session: Session | None, kind: str) -> dict[str, datetime]:
    """source name -> time of its last SUCCESSFUL ingest (`sources.config.last_fetch_at`,
    written by the ingestion service inside the source's savepoint, so a failed pass does
    not advance it)."""
    if session is None:
        return {}
    out: dict[str, datetime] = {}
    rows = session.execute(select(Source.name, Source.config).where(Source.kind == kind))
    for name, config in rows.all():
        stamp = (config or {}).get("last_fetch_at")
        try:
            parsed = datetime.fromisoformat(str(stamp)) if stamp else None
        except ValueError:
            parsed = None
        if parsed is not None:
            out[str(name)] = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return out
