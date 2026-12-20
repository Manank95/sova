"""News: the triaged event stream, one event in full, the ticker and the sources
(P5 plan §6.4).

Every annotation on a row is something a job already wrote; nothing is scored here:

- importance, market relevance, horizon, affected symbols and entities, the one-line
  reason, the pre-score and the injection flag are `events.attrs.triage` /
  `attrs.injection_flag` as `triage.triage_pending` wrote them;
- what the research queue did with the event is read off its `event.triaged` message on
  the bus (`worker.jobs.consume_swarms`, `agents.expire_messages`,
  `themes.boost_watch_hits`), and when there is no message, off the rule triage applies
  (`SWARM_THRESHOLD`, `Settings.swarm_min_relevance`);
- distinct outlets are `triage.outlet_counts`; folded duplicates are the events whose
  `attrs.duplicate_of` points here (`embeddings.collapse_near_duplicates`).

Events are the shared engine's: the `news` section decides. Under a plan delay
(`access.visible_before`) an event discovered later is absent and one triaged later
reads as not yet triaged: importance, relevance, symbols, the type triage assigned and
its `horizon:` tag are withheld (`seen_type`, `seen_tags`).

The injection flag is the one annotation that follows neither triage state nor the
delay: `needs_human_review` is set wherever a flagged event's text is returned, for a
folded duplicate copy and for a delayed viewer alike (`flagged`). A warning that arrives
late is not a warning.

EVERYTHING textual here is fetched content or a model's summary of it: titles,
summaries, claims, document titles and URLs are returned as plain strings, are never
interpreted, and a URL is never fetched (lessons/0002). `needs_human_review` carries the
triage model's injection flag to the screen.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, case, func, literal_column, or_, select, tuple_
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, defer

from sova.api.v1 import calls as call_views
from sova.api.v1.access import Principal, visible_before
from sova.api.v1.rows import clamp, decode_cursor, encode_cursor
from sova.api.v1.schemas import (
    ChainClaim,
    EventDetail,
    EventDocument,
    EventEntityOut,
    EventFacets,
    EventPage,
    EventRow,
    Facet,
    SourceRow,
    SourcesOut,
    SourceStats,
    SwarmNote,
    ThemeRef,
    TickerItem,
    TickerOut,
    WatchHitRef,
)
from sova.config import Settings
from sova.models import (
    AgentMessage,
    Claim,
    Document,
    Edge,
    Entity,
    Event,
    EventEntity,
    Prediction,
    PredictionEvidence,
    Source,
    Theme,
    ThemeEvent,
)
from sova.models.themes import ThemeWatchHit

# The importance at which triage queues a research swarm: the default of
# `triage.triage_pending(open_swarm_threshold=...)`, which the worker never overrides.
# A test pins the two together.
SWARM_THRESHOLD = 0.6
QUEUE_TOPIC = "event.triaged"
INGEST_PREFIX = "ingest."  # events.created_by_id = "ingest.<source name>"
TICKER_DEFAULT = 20
TICKER_MAX = 50
MIN_QUERY = 3  # a trigram index cannot serve a shorter substring
DETAIL_CAP = 100
SOURCE_WINDOW = timedelta(days=30)

# Written out, not `Event.attrs["triage"]["affected_symbols"]`: SQLAlchemy renders that as
# a subscript (`attrs['triage'][...]`), which Postgres does not match to the expression
# the index `ix_events_triage_symbols` was built on.
_TRIAGE_SYMBOLS = literal_column("((events.attrs -> 'triage') -> 'affected_symbols')", JSONB)

# A home directory at the start of a path, not "/home/" inside a URL.
_HOME = re.compile(r"(?<![\w.:/-])(?:/local)?/home/[^/\s]+")
# What `safe_message` takes out of a stored error, in this order.
_URL = re.compile(r"https?://[^\s'\"<>]+")
_URL_USERINFO = re.compile(r"^(https?://)[^/@\s]+@")
_URL_QUERY = re.compile(r"[?#].*$")
_PATH_TOKEN = re.compile(r"(?<=/)[A-Za-z0-9_-]{24,}(?=/|$)")
_AUTH_HEADER = re.compile(
    r"(?i)\b((?:proxy-)?authorization)\b\s*[:=]\s*['\"]?(?:[a-z]+\s+)?[^\s'\",}]+"
)
_BEARER = re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{8,}")
_KEY_HEADER = re.compile(
    r"(?i)\b(x-[a-z0-9-]*(?:key|token|secret|auth|signature)[a-z0-9-]*)\b['\"]?\s*[:=]\s*"
    r"['\"]?[^\s'\",}]+"
)
_SECRET = re.compile(
    r"(?i)(?<![a-z0-9])((?:api|access|auth|refresh|client)?[_-]?"
    r"(?:key|token|secret|password|passwd|pwd|apikey|signature))['\"]?\s*[:=]\s*"
    r"['\"]?[^\s'\"&,;})]+"
)


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _ts(value: Any) -> datetime | None:
    try:
        ts = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
    return ts if ts is None or ts.tzinfo else ts.replace(tzinfo=UTC)


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def _strings(value: Any, cap: int = 20) -> list[str]:
    return [str(x) for x in value if x][:cap] if isinstance(value, list) else []


def _source_of(event: Event) -> str | None:
    who = event.created_by_id or ""
    return who[len(INGEST_PREFIX) :] if who.startswith(INGEST_PREFIX) else None


def _is_triaged(event: Event, cutoff: datetime | None) -> bool:
    if event.triaged_at is None or (event.attrs or {}).get("duplicate_of"):
        return False
    return cutoff is None or event.triaged_at <= cutoff


def flagged(attrs: Any) -> bool:
    """Triage flagged this event's text as a possible prompt injection. Unconditional:
    it does not depend on whether the caller may see the triage (a folded copy has none
    of its own, a delayed plan has not reached it yet) - the text is shown either way."""
    return bool((attrs or {}).get("injection_flag"))


def _triage_hidden(triaged_at: datetime | None, cutoff: datetime | None) -> bool:
    return cutoff is not None and triaged_at is not None and triaged_at > cutoff


def seen_type(event: Any, cutoff: datetime | None) -> str:
    """The event type this caller may read. Triage re-types an event and keeps the
    ingest rule's type in `attrs.rule_event_type`; a triage newer than the caller's
    delay is not theirs to see, so they get the rule's."""
    if _triage_hidden(event.triaged_at, cutoff):
        return str((event.attrs or {}).get("rule_event_type") or event.event_type)
    return event.event_type


def seen_tags(event: Any, cutoff: datetime | None) -> list[str]:
    """Tags without triage's `horizon:` tag when the triage is newer than the delay."""
    tags = list(event.tags or [])
    if _triage_hidden(event.triaged_at, cutoff):
        tags = [t for t in tags if not str(t).startswith("horizon:")]
    return tags


def seen_importance(event: Any, cutoff: datetime | None) -> float | None:
    return None if _triage_hidden(event.triaged_at, cutoff) else _f(event.importance)


# --------------------------------------------------------- page-level annotations
def swarm_note(
    event: Event,
    triaged: bool,
    message: AgentMessage | None,
    settings: Settings,
    cutoff: datetime | None = None,
) -> SwarmNote:
    """What the research queue did with this event (see the module docstring). Under a
    plan delay the queue is read as it stood at `cutoff`: a claim, an expiry or a skip
    that came later still reads `queued`."""
    if not triaged:
        return SwarmNote(state="none", reason="not triaged yet")
    if message is not None and cutoff is not None:
        if message.created_at > cutoff:
            message = None
        elif message.processed_at is not None and message.processed_at > cutoff:
            return SwarmNote(
                state="queued",
                reason="waiting for a research slot (highest priority first)",
                at=message.created_at,
                priority=_f((message.body or {}).get("priority")),
            )
    triage = (event.attrs or {}).get("triage") or {}
    if message is None:
        importance = _f(event.importance)
        relevance = _f(triage.get("market_relevance"))
        floor = float(settings.swarm_min_relevance)
        if importance is None:
            return SwarmNote(state="not_queued", reason="triage wrote no importance")
        if importance < SWARM_THRESHOLD:
            return SwarmNote(
                state="not_queued",
                reason=f"importance {importance:.2f} is below the swarm bar {SWARM_THRESHOLD:.2f}",
            )
        if relevance is not None and relevance < floor:
            return SwarmNote(
                state="not_queued",
                reason=f"market relevance {relevance:.2f} is below {floor:.2f}: no tradable path",
            )
        return SwarmNote(state="not_queued", reason="no queue message was found for it")
    body = message.body or {}
    common = {
        "priority": _f(body.get("priority")),
        "watch_boosted": bool(body.get("watch_boost")),
    }
    if message.processed_at is None:
        return SwarmNote(
            state="queued",
            reason="waiting for a research slot (highest priority first)",
            at=message.created_at,
            **common,
        )
    if body.get("expired_at"):
        return SwarmNote(
            state="skipped",
            reason=f"expired in the queue after {float(settings.swarm_max_age_h):g} h "
            "without a slot",
            at=_ts(body.get("expired_at")) or message.processed_at,
            **common,
        )
    if body.get("skipped_storyline"):
        return SwarmNote(
            state="skipped",
            reason="same storyline as an event researched in the last "
            f"{float(settings.swarm_storyline_window_h):g} h",
            at=message.processed_at,
            same_story_as=str(body.get("skipped_storyline")),
            **common,
        )
    return SwarmNote(
        state="opened", reason="a research swarm claimed it", at=message.processed_at, **common
    )


def _messages(session: Session, ids: list[uuid.UUID]) -> dict[str, AgentMessage]:
    """event id -> its newest `event.triaged` message."""
    if not ids:
        return {}
    wanted = [str(i) for i in ids]
    out: dict[str, AgentMessage] = {}
    for msg in session.execute(
        select(AgentMessage)
        .where(
            AgentMessage.topic == QUEUE_TOPIC,
            AgentMessage.body["event_id"].astext.in_(wanted),
        )
        .order_by(AgentMessage.created_at)
    ).scalars():
        out[str((msg.body or {}).get("event_id"))] = msg
    return out


def _themes_of(
    session: Session, ids: list[uuid.UUID], cutoff: datetime | None
) -> dict[uuid.UUID, list[ThemeRef]]:
    """event id -> the themes it belongs to as one of their own events, active first."""
    if not ids:
        return {}
    stmt = (
        select(ThemeEvent.event_id, Theme.id, Theme.title, Theme.last_analysed_at)
        .join(Theme, Theme.id == ThemeEvent.theme_id)
        .where(ThemeEvent.event_id.in_(ids), ThemeEvent.role == "current")
        .order_by(Theme.status, Theme.last_event_at.desc())
    )
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff, ThemeEvent.created_at <= cutoff)
    found = session.execute(stmt).all()
    titles = call_views.theme_titles(session, {(r[1], r[2], r[3]) for r in found}, cutoff)
    out: dict[uuid.UUID, list[ThemeRef]] = {}
    for event_id, theme_id, _, _ in found:
        out.setdefault(event_id, []).append(
            ThemeRef(id=str(theme_id), ref=f"T-{str(theme_id)[:8]}", title=titles[theme_id])
        )
    return out


def _watch_hits(
    session: Session, ids: list[uuid.UUID], cutoff: datetime | None
) -> dict[uuid.UUID, tuple[uuid.UUID, uuid.UUID, float]]:
    """event id -> (theme id, watch item id, similarity) of its best watch-list match."""
    if not ids:
        return {}
    stmt = (
        select(
            ThemeWatchHit.event_id,
            ThemeWatchHit.theme_id,
            ThemeWatchHit.watch_item_id,
            ThemeWatchHit.similarity,
        )
        .where(ThemeWatchHit.event_id.in_(ids))
        .order_by(ThemeWatchHit.similarity)
    )
    if cutoff is not None:
        stmt = stmt.where(ThemeWatchHit.matched_at <= cutoff)
    return {
        event_id: (theme_id, item_id, float(similarity))
        for event_id, theme_id, item_id, similarity in session.execute(stmt)
    }


def _duplicates(session: Session, ids: list[uuid.UUID]) -> dict[str, int]:
    """event id -> near-identical events folded into it (index `ix_events_duplicate_of`)."""
    if not ids:
        return {}
    folded = Event.attrs["duplicate_of"].astext
    return {
        str(canon): int(n)
        for canon, n in session.execute(
            select(folded, func.count())
            .where(Event.attrs.has_key("duplicate_of"), folded.in_([str(i) for i in ids]))
            .group_by(folded)
        )
    }


def _feeds(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    """event id -> names of the feeds behind its documents."""
    if not ids:
        return {}
    out: dict[uuid.UUID, list[str]] = {}
    for event_id, name in session.execute(
        select(Claim.event_id, Source.name)
        .join(Document, Document.id == Claim.document_id)
        .join(Source, Source.id == Document.source_id)
        .where(Claim.event_id.in_(ids))
        .distinct()
        .order_by(Claim.event_id, Source.name)
    ):
        out.setdefault(event_id, []).append(name)
    return out


def event_rows(
    session: Session,
    p: Principal,
    events: list[Event],
    settings: Settings,
    cutoff: datetime | None = None,
) -> list[EventRow]:
    """Events as stream rows, in the order given: one query per annotation for the whole
    page, never one per event."""
    from sova.intelligence.triage import outlet_counts

    ids = [e.id for e in events]
    outlets = outlet_counts(session, ids)
    feeds = _feeds(session, ids)
    messages = _messages(session, ids)
    folded = _duplicates(session, ids)
    see_themes = p.can_see("themes")
    themes = _themes_of(session, ids, cutoff) if see_themes else {}
    hits = _watch_hits(session, ids, cutoff) if see_themes else {}
    hit_themes = call_views.theme_refs(session, [h[0] for h in hits.values()], cutoff)
    out = []
    for e in events:
        attrs = e.attrs or {}
        triaged = _is_triaged(e, cutoff)
        triage = (attrs.get("triage") or {}) if triaged else {}
        hit = hits.get(e.id)
        own = feeds.get(e.id) or ([_source_of(e)] if _source_of(e) else [])
        out.append(
            EventRow(
                id=str(e.id),
                title=e.title,
                summary=e.summary,
                occurred_at=e.occurred_at,
                discovered_at=e.discovered_at,
                triaged=triaged,
                triaged_at=e.triaged_at if triaged else None,
                importance=_f(e.importance) if triaged else None,
                market_relevance=_f(triage.get("market_relevance")),
                prescore=_f(triage.get("prescore")),
                event_type=seen_type(e, cutoff),
                horizon=str(triage.get("horizon")) if triage.get("horizon") else None,
                tags=seen_tags(e, cutoff),
                country=str((e.geo or {}).get("country") or "") or None,
                symbols=_strings(triage.get("affected_symbols")),
                affected_entities=_strings(triage.get("affected_entities")),
                why=str(triage.get("why") or ""),
                source=_source_of(e),
                source_count=int(attrs.get("source_count") or 1),
                outlets=outlets.get(str(e.id), 1),
                sources=own,
                theme=(themes.get(e.id) or [None])[0],
                swarm=swarm_note(e, triaged, messages.get(str(e.id)), settings, cutoff),
                watch_hit=WatchHitRef(
                    theme=hit_themes.get(str(hit[0])),
                    watch_item_id=str(hit[1]),
                    similarity=hit[2],
                )
                if hit
                else None,
                needs_human_review=flagged(attrs),
                duplicates=folded.get(str(e.id), 0),
            )
        )
    return out


# ------------------------------------------------------------------------- stream
def _base(cutoff: datetime | None) -> list:
    """The news stream: ingested events (not Sova's own packs and briefs), near-duplicate
    copies folded away, inside the caller's delay."""
    clauses = [Event.created_by_kind == "system", ~Event.attrs.has_key("duplicate_of")]
    if cutoff is not None:
        clauses.append(Event.discovered_at <= cutoff)
    return clauses


def _like(q: str) -> str:
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def events_page(
    session: Session,
    p: Principal,
    settings: Settings,
    *,
    since: datetime | None = None,
    until: datetime | None = None,
    min_importance: float | None = None,
    theme: str | None = None,
    symbol: str | None = None,
    country: str | None = None,
    source: str | None = None,
    event_type: str | None = None,
    triaged: bool | None = True,
    q: str | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    now: datetime | None = None,
) -> EventPage:
    """The stream, newest discovered first; keyset paging on (discovered_at, id) because a
    feed poll stamps its events alike. `triaged` defaults to true (the triaged stream);
    false gives what is still waiting, None both. `since` / `until` bound `discovered_at`.
    Raises rows.BadCursor."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    n = clamp(limit)
    since, until = _aware(since), _aware(until)
    where = _base(cutoff)
    if triaged is True:
        where.append(Event.triaged_at.is_not(None))
        if cutoff is not None:
            where.append(Event.triaged_at <= cutoff)
    elif triaged is False:
        where.append(
            Event.triaged_at.is_(None)
            if cutoff is None
            else or_(Event.triaged_at.is_(None), Event.triaged_at > cutoff)
        )
    if since is not None:
        where.append(Event.discovered_at >= since)
    if until is not None:
        where.append(Event.discovered_at <= until)
    if min_importance is not None:
        # Importance is written by triage: under a delay only a triage the caller may
        # see counts.
        # A Decimal, like the column: a float parameter makes Postgres compare as double
        # precision and `ix_events_importance_discovered_at` is then not usable.
        where.append(Event.importance >= Decimal(str(min_importance)))
        if cutoff is not None:
            where.append(Event.triaged_at <= cutoff)
    if theme:
        try:
            theme_id = uuid.UUID(theme)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="theme must be a theme id") from exc
        if not p.can_see("themes"):
            raise HTTPException(status_code=403, detail="section 'themes' is not granted")
        member = select(ThemeEvent.event_id).where(ThemeEvent.theme_id == theme_id)
        if cutoff is not None:
            member = member.where(ThemeEvent.created_at <= cutoff)
        where.append(Event.id.in_(member))
    if symbol:
        # Triage's affected symbols, as a jsonb containment served by the GIN index
        # `ix_events_triage_symbols` (migration 0012). Materialised first, like the title
        # match below: for a symbol nothing names, the planner would otherwise walk the
        # whole stream backwards looking for a first row.
        tagged = (
            select(Event.id)
            .where(_TRIAGE_SYMBOLS.contains([symbol.strip().upper()[:32]]))
            .cte("tagged")
            .prefix_with("MATERIALIZED")
        )
        where.append(Event.id.in_(select(tagged.c.id)))
        if cutoff is not None:
            where.append(Event.triaged_at <= cutoff)
    if country:
        where.append(Event.geo["country"].astext == country.strip().upper()[:3])
    if source:
        where.append(Event.created_by_id == f"{INGEST_PREFIX}{source.strip()[:90]}")
    if event_type:
        kind = event_type.strip()[:100]
        column = _type_column(cutoff)  # the type as the caller may read it
        where.append(or_(column == kind, column.like(_like(kind) + ".%", escape="\\")))
    at = decode_cursor(cursor)
    if at is not None:
        where.append(tuple_(Event.discovered_at, Event.id) < tuple_(*at))
    needle = " ".join((q or "").split())[:80]
    if needle and len(needle) < MIN_QUERY:
        raise HTTPException(status_code=422, detail=f"q needs at least {MIN_QUERY} characters")
    order = (Event.discovered_at.desc(), Event.id.desc())
    found = select(Event.id, Event.discovered_at).where(and_(*where))
    if needle:
        # Every title match that passes the other filters is found through the trigram
        # index first (materialised, carrying id and time only) and the newest are taken
        # from that set. Left to itself the planner walks `discovered_at` backwards
        # looking for a match: past the whole table for a rare word.
        matched = (
            found.where(Event.title.ilike(f"%{_like(needle)}%", escape="\\"))
            .cte("matched")
            .prefix_with("MATERIALIZED")
        )
        found = select(matched.c.id, matched.c.discovered_at)
        order_by = (matched.c.discovered_at.desc(), matched.c.id.desc())
    else:
        order_by = order
    ids = [row.id for row in session.execute(found.order_by(*order_by).limit(n + 1))]
    more = len(ids) > n
    ids = ids[:n]
    events: list[Event] = []
    if ids:
        events = list(
            session.execute(
                select(Event)
                .where(Event.id.in_(ids))
                .options(defer(Event.embedding))
                .order_by(*order)
            ).scalars()
        )
    nxt = encode_cursor(events[-1].discovered_at, events[-1].id) if more and events else None
    return EventPage(
        items=event_rows(session, p, events, settings, cutoff),
        next_cursor=nxt,
        delayed_until=cutoff,
    )


def event_detail(
    session: Session, p: Principal, settings: Settings, raw_id: str, now: datetime | None = None
) -> EventDetail:
    from sova.api.v1.strategies import prediction_rows

    cutoff = visible_before(p, now)
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="id must be a UUID") from exc
    stmt = select(Event).where(Event.id == ident).options(defer(Event.embedding))
    if cutoff is not None:
        stmt = stmt.where(Event.discovered_at <= cutoff)
    event = session.execute(stmt).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=404, detail="no such event")
    row = event_rows(session, p, [event], settings, cutoff)[0]
    notes: list[str] = []
    claims = list(
        session.execute(
            select(Claim).where(Claim.event_id == event.id).order_by(Claim.id).limit(DETAIL_CAP)
        ).scalars()
    )
    documents: list[EventDocument] = []
    doc_ids = {c.document_id for c in claims if c.document_id}
    if doc_ids:
        for doc, name in session.execute(
            select(Document, Source.name)
            .join(Source, Source.id == Document.source_id)
            .where(Document.id.in_(doc_ids))
            .options(defer(Document.raw), defer(Document.text_excerpt))
            .order_by(Document.published_at.nulls_last(), Document.fetched_at)
        ).all():
            documents.append(
                EventDocument(
                    id=str(doc.id),
                    source=name,
                    url=doc.url,
                    title=doc.title,
                    published_at=doc.published_at,
                    fetched_at=doc.fetched_at,
                )
            )
    if len(claims) == DETAIL_CAP:
        notes.append(f"the first {DETAIL_CAP} claims are shown")
    entities = [
        EventEntityOut(id=str(entity_id), name=name, kind=kind, role=role)
        for entity_id, name, kind, role in session.execute(
            select(Entity.id, Entity.name, Entity.kind, EventEntity.role)
            .join(EventEntity, EventEntity.entity_id == Entity.id)
            .where(EventEntity.event_id == event.id)
            .order_by(EventEntity.role, Entity.name)
            .limit(DETAIL_CAP)
        )
    ]
    predictions = None
    if p.can_see("calls"):
        found = list(
            session.execute(
                select(Prediction)
                .join(PredictionEvidence, PredictionEvidence.prediction_id == Prediction.id)
                .where(PredictionEvidence.event_id == event.id, *call_views.visible(cutoff))
                .order_by(Prediction.registered_at.desc())
                .limit(DETAIL_CAP)
            ).scalars()
        )
        predictions = prediction_rows(session, found, cutoff)
    themes = None
    if p.can_see("themes"):
        themes = _themes_of(session, [event.id], cutoff).get(event.id, [])
    edges = session.execute(
        select(func.count())
        .select_from(Edge)
        .where(
            or_(
                and_(Edge.src_type == "event", Edge.src_id == event.id),
                and_(Edge.dst_type == "event", Edge.dst_id == event.id),
            )
        )
    ).scalar_one()
    return EventDetail(
        **row.model_dump(),
        duplicate_of=str((event.attrs or {}).get("duplicate_of") or "") or None,
        documents=documents,
        claims=[
            ChainClaim(
                id=str(c.id),
                event_id=str(c.event_id),
                document_id=str(c.document_id) if c.document_id else None,
                text=c.text,
                confidence=_f(c.confidence),
            )
            for c in claims
        ],
        entities=entities,
        predictions=predictions,
        themes=themes,
        edges=int(edges),
        notes=notes,
    )


def _type_column(cutoff: datetime | None):
    """`events.event_type` as the caller may read it (`seen_type`, in SQL)."""
    if cutoff is None:
        return Event.event_type
    return case(
        (
            Event.triaged_at > cutoff,
            func.coalesce(Event.attrs["rule_event_type"].astext, Event.event_type),
        ),
        else_=Event.event_type,
    )


def facets(session: Session, p: Principal, now: datetime | None = None) -> EventFacets:
    """What the stream's filters can take, counted over the last 30 days of the stream:
    the feed that first carried each event, the top-level family of its type and its
    country. One pass over the window (GROUPING SETS), read through
    `ix_events_discovered_at_id`; about 60k rows today."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    clock = cutoff or now
    family = func.split_part(_type_column(cutoff), ".", 1)
    country = Event.geo["country"].astext
    rows = session.execute(
        select(Event.created_by_id, family, country, func.count())
        .where(
            *_base(cutoff),
            Event.discovered_at >= clock - SOURCE_WINDOW,
            Event.discovered_at <= clock,
        )
        .group_by(func.grouping_sets(tuple_(Event.created_by_id), tuple_(family), tuple_(country)))
    ).all()
    sources_, types, countries = [], [], []
    for who, kind, where, n in rows:
        if who is not None and who.startswith(INGEST_PREFIX):
            name = who[len(INGEST_PREFIX) :]
            sources_.append(Facet(key=name, label=name, n=int(n)))
        elif kind:
            types.append(Facet(key=kind, label=kind, n=int(n)))
        elif where:
            countries.append(Facet(key=where, label=where, n=int(n)))

    def ranked(items: list[Facet]) -> list[Facet]:
        return sorted(items, key=lambda f: (-f.n, f.key))

    return EventFacets(
        window_days=SOURCE_WINDOW.days,
        sources=ranked(sources_),
        types=ranked(types),
        countries=ranked(countries),
        delayed_until=cutoff,
    )


# ------------------------------------------------------------------------- ticker
def ticker(
    session: Session,
    p: Principal,
    settings: Settings,
    limit: int = TICKER_DEFAULT,
    now: datetime | None = None,
) -> TickerOut:
    """The last `limit` triaged events at or above the ticker floor, newest triage first:
    a short walk back along `ix_events_triaged_at` and one theme lookup."""
    cutoff = visible_before(p, now)
    floor = float(settings.news_ticker_min_importance)
    n = max(1, min(int(limit or TICKER_DEFAULT), TICKER_MAX))
    where = [
        *_base(cutoff),
        Event.triaged_at.is_not(None),
        Event.importance >= Decimal(str(floor)),  # a Decimal: see `events_page`
    ]
    if cutoff is not None:
        where.append(Event.triaged_at <= cutoff)
    rows = session.execute(
        select(Event.id, Event.title, Event.importance, Event.triaged_at, Event.attrs)
        .where(*where)
        .order_by(Event.triaged_at.desc(), Event.id.desc())
        .limit(n)
    ).all()
    themes = {}
    if p.can_see("themes"):
        themes = _themes_of(session, [r.id for r in rows], cutoff)
    return TickerOut(
        floor=floor,
        items=[
            TickerItem(
                id=str(r.id),
                title=r.title,
                importance=float(r.importance),
                triaged_at=r.triaged_at,
                theme=(themes.get(r.id) or [None])[0],
                symbols=_strings(((r.attrs or {}).get("triage") or {}).get("affected_symbols")),
                needs_human_review=flagged(r.attrs),
            )
            for r in rows
        ],
        delayed_until=cutoff,
    )


# ------------------------------------------------------------------------ sources
def _safe_url(match: re.Match) -> str:
    """A URL without what can carry a credential: `user:password@`, the query string and
    fragment, and any path segment that is one long opaque token."""
    url = _URL_USERINFO.sub(r"\1", match.group(0))
    url = _URL_QUERY.sub("", url)
    head, sep, path = url.partition("://")
    host, slash, rest = path.partition("/")
    return f"{head}{sep}{host}{slash}{_PATH_TOKEN.sub('…', '/' + rest)[1:] if slash else ''}"


def safe_message(text: Any, limit: int = 240) -> str | None:
    """A feed's stored error or skip reason, safe to show. An HTTP client quotes the
    request it made, API key included, so: the first line only (the rest is a SQL
    statement or a traceback); in URLs the userinfo, the query string and long opaque
    path segments go; `Authorization` / `Bearer` values, `X-...-Key` style headers and
    `token=`, `api_key:`, `'password': '...'` pairs in any quoting are blanked; host
    paths are made relative or dropped."""
    from sova.api.v1.strategies import _REPO

    if not text:
        return None
    line = str(text).strip().splitlines()[0] if str(text).strip() else ""
    line = _URL.sub(_safe_url, line)
    line = _AUTH_HEADER.sub(r"\1: …", line)
    line = _KEY_HEADER.sub(r"\1: …", line)
    line = _BEARER.sub(r"\1 …", line)
    line = _SECRET.sub(r"\1=…", line)
    line = line.replace(_REPO + "/", "").replace(_REPO, ".")
    line = _HOME.sub("~", line)
    line = " ".join(line.split())
    if not line:
        return None
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _stats(raw: Any) -> SourceStats | None:
    if not isinstance(raw, dict):
        return None

    def number(key: str) -> int | None:
        value = raw.get(key)
        return int(value) if isinstance(value, int | float) else None

    errors = raw.get("errors")
    return SourceStats(
        fetched=number("fetched"),
        new_events=number("new_events"),
        new_documents=number("new_documents"),
        duplicates=number("duplicates"),
        linked_instruments=number("linked_instruments"),
        errors=len(errors) if isinstance(errors, list) else None,
    )


def sources(session: Session, p: Principal, now: datetime | None = None) -> SourcesOut:
    """Every feed with what its last poll did and what it has contributed: events first
    carried by it in the last 24 hours, 7 and 30 days, and of those triaged in 30 days
    the share at or above the swarm bar (the keep-or-drop figure for a feed, ledger B63).
    Near-duplicate copies are counted for the feed that carried them.

    Under a plan delay the counts and the last poll's figures stop at the cutoff. The
    feed's health (`last_error`, `last_skip` and their times) is operational, says
    nothing about what the engine concluded, and is shown as it is now."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    clock = cutoff or now
    triaged = and_(Event.triaged_at.is_not(None), ~Event.attrs.has_key("duplicate_of"))
    if cutoff is not None:
        triaged = and_(triaged, Event.triaged_at <= cutoff)
    counts = {
        who: (int(d1), int(d7), int(d30), int(tri), int(high))
        for who, d1, d7, d30, tri, high in session.execute(
            select(
                Event.created_by_id,
                func.count().filter(Event.discovered_at >= clock - timedelta(hours=24)),
                func.count().filter(Event.discovered_at >= clock - timedelta(days=7)),
                func.count(),
                func.count().filter(triaged),
                func.count().filter(
                    and_(triaged, Event.importance >= Decimal(str(SWARM_THRESHOLD)))
                ),
            )
            .where(
                Event.discovered_at >= clock - SOURCE_WINDOW,
                Event.discovered_at <= clock,
                Event.created_by_kind == "system",
            )
            .group_by(Event.created_by_id)
        )
    }
    items = []
    for s in session.execute(select(Source).order_by(Source.name)).scalars():
        cfg = s.config or {}
        d1, d7, d30, tri, high = counts.get(f"{INGEST_PREFIX}{s.name}", (0, 0, 0, 0, 0))
        fetched_at = _ts(cfg.get("last_fetch_at"))
        hidden = cutoff is not None and fetched_at is not None and fetched_at > cutoff
        items.append(
            SourceRow(
                name=s.name,
                kind=s.kind,
                active=bool(s.is_active),
                reliability=float(s.reliability),
                tags=_strings(cfg.get("tags")),
                last_fetch_at=None if hidden else fetched_at,
                last_stats=None if hidden else _stats(cfg.get("last_stats")),
                last_skip=safe_message(cfg.get("last_skip")),
                last_skip_at=_ts(cfg.get("last_skip_at")),
                last_error=safe_message(cfg.get("last_error")),
                last_error_at=_ts(cfg.get("last_error_at")),
                events_24h=d1,
                events_7d=d7,
                events_30d=d30,
                triaged_30d=tri,
                high_30d=high,
                high_share_30d=round(high / tri, 4) if tri else None,
            )
        )
    return SourcesOut(
        as_of=now,
        high_importance=SWARM_THRESHOLD,
        items=items,
        delayed_until=cutoff,
        notes=[
            "request budgets are kept in the worker's memory and are not stored, so "
            "`rate_budget` is empty",
            "an event counts for the feed that first carried it",
        ],
    )
