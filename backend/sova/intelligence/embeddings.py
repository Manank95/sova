"""Event embeddings, near-duplicate collapse, and historical-link surfacing.

- embed_pending_events: fills events.embedding (title + summary) via LLMProvider.embed
- collapse_near_duplicates: same story from another outlet within ±window days
  -> mark as duplicate of the canonical event (attrs.duplicate_of + part_of edge),
  claims re-pointed so evidence is not lost
- similar_events / surface_historical_links: "an event stored months ago becomes
  relevant today" -> links_to edges with INFERRED provenance + bus message
- link_triaged_history: runs the linking for events whose importance is known. Importance
  is written by triage, which runs AFTER the embed step, so linking at embed time saw
  importance NULL and linked nothing (ledger B61); it now runs at the end of each triage
  pass and again from the embed step, once per event (attrs.history_linked)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from sova.intelligence.agents import ORCHESTRATOR_KEY, ensure_agent, publish
from sova.models import Claim, Edge, Event
from sova.providers.base import LLMProvider

log = logging.getLogger(__name__)


def event_text(event: Event) -> str:
    return f"{event.title}\n{(event.summary or '')[:1500]}"


@dataclass
class EmbedReport:
    embedded: int = 0
    duplicates_collapsed: int = 0
    historical_links: int = 0
    errors: list[str] = field(default_factory=list)


def embed_pending_events(
    session: Session,
    llm: LLMProvider,
    limit: int = 100,
    batch: int = 16,
    errors: list[str] | None = None,
    commit_each: bool = False,
) -> int:
    """Fill events.embedding for pending events. A provider error on one batch is
    retried item-by-item; items that still fail are skipped and reported in `errors`
    (they stay pending for the next run). Progress is flushed per batch so a later
    failure never discards earlier work."""
    pending = (
        session.execute(
            select(Event)
            .where(Event.embedding.is_(None))
            .order_by(Event.discovered_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    done = 0
    for i in range(0, len(pending), batch):
        chunk = pending[i : i + batch]
        try:
            vectors = llm.embed([event_text(e) for e in chunk])
            pairs = list(zip(chunk, vectors, strict=True))
        except Exception as exc:
            log.warning("embed batch %d failed (%s); retrying item by item", i // batch, exc)
            pairs = []
            for ev in chunk:
                try:
                    pairs.append((ev, llm.embed([event_text(ev)])[0]))
                except Exception as exc_item:
                    msg = f"embed event {ev.id}: {type(exc_item).__name__}: {exc_item}"
                    log.warning(msg)
                    if errors is not None:
                        errors.append(msg[:300])
        for ev, vec in pairs:
            ev.embedding = vec
            done += 1
        session.flush()
        if commit_each and (i // batch) % 5 == 4:
            # 2,000 events take ~5 minutes: commit every 80 so row locks on `events` live
            # seconds, not the whole step (lessons/0013)
            session.commit()
        if (i // batch) % 10 == 9:
            log.info("embedded %d/%d events", done, len(pending))
    return done


def similar_events(
    session: Session,
    event: Event,
    k: int = 5,
    min_age_days: int = 0,
    max_age_days: int | None = None,
    max_distance: float = 0.35,
    exclude_duplicates: bool = True,
) -> list[tuple[Event, float]]:
    """Nearest events by cosine distance (pgvector `<=>`), optionally time-windowed."""
    if event.embedding is None:
        return []
    anchor = event.occurred_at or event.discovered_at
    dist = Event.embedding.cosine_distance(event.embedding).label("dist")
    stmt = select(Event, dist).where(Event.id != event.id, Event.embedding.is_not(None))
    if min_age_days:
        stmt = stmt.where(Event.occurred_at <= anchor - timedelta(days=min_age_days))
    if max_age_days is not None:
        stmt = stmt.where(Event.occurred_at >= anchor - timedelta(days=max_age_days))
    stmt = stmt.order_by(dist).limit(k * 3)
    out = []
    for ev, d in session.execute(stmt):
        if d is None or d > max_distance:
            continue
        if exclude_duplicates and ev.attrs.get("duplicate_of"):
            continue
        out.append((ev, float(d)))
        if len(out) >= k:
            break
    return out


def collapse_near_duplicates(
    session: Session, event: Event, window_days: int = 2, max_distance: float = 0.15
) -> Event | None:
    """If a near-identical event exists within the window, fold `event` into it.
    Returns the canonical event when a collapse happened."""
    if event.embedding is None or event.attrs.get("duplicate_of"):
        return None
    anchor = event.occurred_at or event.discovered_at
    dist = Event.embedding.cosine_distance(event.embedding).label("dist")
    rows = session.execute(
        select(Event, dist)
        .where(
            Event.id != event.id,
            Event.embedding.is_not(None),
            Event.occurred_at >= anchor - timedelta(days=window_days),
            Event.occurred_at <= anchor + timedelta(days=window_days),
        )
        .order_by(dist)
        .limit(3)
    ).all()
    for cand, d in rows:
        if d is None or d > max_distance or cand.attrs.get("duplicate_of"):
            continue
        # Older event is canonical; the newer one becomes the duplicate.
        canon, dup = (cand, event) if (cand.discovered_at <= event.discovered_at) else (event, cand)
        session.execute(update(Claim).where(Claim.event_id == dup.id).values(event_id=canon.id))
        attrs = dict(canon.attrs)
        attrs["source_count"] = attrs.get("source_count", 1) + dup.attrs.get("source_count", 1)
        canon.attrs = attrs
        canon.tags = sorted(set(canon.tags) | set(dup.tags))
        dup.attrs = {
            **dup.attrs,
            "duplicate_of": str(canon.id),
            "collapsed_distance": round(float(d), 4),
        }
        dup.triaged_at = dup.triaged_at or datetime.now(UTC)  # never occupies a triage batch
        session.add(
            Edge(
                src_type="event",
                src_id=dup.id,
                dst_type="event",
                dst_id=canon.id,
                relation="part_of",
                weight=Decimal(str(round(1 - float(d), 3))),
                rationale="near-duplicate coverage (embedding similarity)",
                evidence={"provenance": "INFERRED", "distance": round(float(d), 4)},
                created_by_kind="system",
                created_by_id="intelligence.embeddings",
            )
        )
        return canon
    return None


def surface_historical_links(
    session: Session, event: Event, k: int = 3, min_age_days: int = 30, max_distance: float = 0.30
) -> int:
    """Link a fresh event to semantically similar events older than `min_age_days`."""
    matches = similar_events(
        session, event, k=k, min_age_days=min_age_days, max_distance=max_distance
    )
    if not matches:
        return 0
    existing = {
        row.dst_id
        for row in session.execute(
            select(Edge).where(
                Edge.src_type == "event", Edge.src_id == event.id, Edge.relation == "links_to"
            )
        ).scalars()
    }
    added = 0
    for past, d in matches:
        if past.id in existing:
            continue
        session.add(
            Edge(
                src_type="event",
                src_id=event.id,
                dst_type="event",
                dst_id=past.id,
                relation="links_to",
                weight=Decimal(str(round(1 - d, 3))),
                rationale=f"historical analogue surfaced by similarity (distance {d:.3f})",
                evidence={"provenance": "INFERRED", "distance": round(d, 4)},
                created_by_kind="system",
                created_by_id="intelligence.embeddings",
            )
        )
        added += 1
    if added:
        orchestrator = ensure_agent(session, ORCHESTRATOR_KEY, "Orchestrator", "orchestrator")
        publish(
            session,
            orchestrator,
            "event.linked_history",
            {
                "event_id": str(event.id),
                "linked": [str(p.id) for p, _ in matches],
            },
        )
    return added


HISTORY_LINKED_ATTR = "history_linked"


def link_triaged_history(
    session: Session,
    *,
    min_importance: float = 0.5,
    lookback_days: float = 7.0,
    limit: int = 100,
    now: datetime | None = None,
) -> int:
    """Historical links for events that have an importance >= `min_importance`, an
    embedding and no `attrs.history_linked` mark yet, triaged within `lookback_days`
    (most important first, at most `limit` a call). Returns the edges added.

    Every event looked at is marked `attrs.history_linked = {"at", "links"}` whether or
    not an analogue was found, so the search runs once per event however often this is
    called; `surface_historical_links` also skips a (src, dst) edge that exists, so a
    lost mark cannot duplicate a link. An event without an embedding is left unmarked
    and picked up once it has one. No model call: pgvector nearest-neighbour only."""
    now = now or datetime.now(UTC)
    events = (
        session.execute(
            select(Event)
            .where(
                Event.importance >= Decimal(str(min_importance)),
                Event.embedding.is_not(None),
                Event.triaged_at >= now - timedelta(days=float(lookback_days)),
                ~Event.attrs.has_key("duplicate_of"),
                ~Event.attrs.has_key(HISTORY_LINKED_ATTR),
            )
            .order_by(Event.importance.desc(), Event.triaged_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    added = 0
    for ev in events:
        n = surface_historical_links(session, ev)
        ev.attrs = {
            **ev.attrs,
            HISTORY_LINKED_ATTR: {"at": now.isoformat(timespec="seconds"), "links": n},
        }
        added += n
    session.flush()
    return added


def process_new_events(
    session: Session,
    llm: LLMProvider,
    limit: int = 100,
    since: datetime | None = None,
    link_min_importance: float = 0.5,
    commit_each: bool = False,
) -> EmbedReport:
    """Embed, collapse duplicates, and surface history for recently embedded events."""
    report = EmbedReport()
    report.embedded = embed_pending_events(
        session, llm, limit=limit, errors=report.errors, commit_each=commit_each
    )
    if commit_each:
        session.commit()
    since = since or (datetime.now(UTC) - timedelta(days=2))
    recent = (
        session.execute(
            select(Event)
            .where(Event.embedding.is_not(None), Event.discovered_at >= since)
            .order_by(Event.discovered_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    for n, ev in enumerate(recent, start=1):
        if commit_each and n % 200 == 0:
            session.commit()
        if ev.attrs.get("duplicate_of"):
            continue
        canon = collapse_near_duplicates(session, ev)

        if canon is not None:
            report.duplicates_collapsed += 1

            if canon.id != ev.id:
                continue  # ev was folded away; the canonical event gets links on its own pass
    session.flush()
    # Importance does not exist yet for the events embedded above (triage runs after this
    # step): link the ones triaged since - by the last pass, the CLI, or a pass that died
    # before its own linking. Triage links its own batch at the end of the pass.
    report.historical_links += link_triaged_history(session, min_importance=link_min_importance)
    session.flush()
    return report
