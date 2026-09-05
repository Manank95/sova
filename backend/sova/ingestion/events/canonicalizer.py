"""Document -> Event canonicalization (v1, rule-based).

Each new document becomes a claim on an event. Near-duplicate coverage of the
same happening collapses onto one event via a dedup key built from the
normalized title (first N content words) and the publication day. Event type
comes from a keyword taxonomy; P2's triage/research agents refine types,
importance, and links with LLM judgment, using the same tables."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.ingestion.entities.linker import LinkResult
from sova.models import Claim, Document, Event, EventEntity

STOPWORDS = {
    "the",
    "a",
    "an",
    "of",
    "to",
    "in",
    "on",
    "for",
    "and",
    "or",
    "as",
    "at",
    "by",
    "with",
    "from",
    "is",
    "are",
    "was",
    "were",
    "be",
    "after",
    "amid",
    "over",
    "into",
    "its",
    "it",
    "that",
    "this",
    "what",
    "how",
    "why",
    "says",
    "said",
    "report",
    "reports",
    "live",
    "update",
    "updates",
    "news",
    "breaking",
    "exclusive",
    "analysis",
    "opinion",
    "here",
    "who",
}

TAXONOMY: list[tuple[str, tuple[str, ...]]] = [
    (
        "geopolitics.conflict",
        (
            "war",
            "missile strike",
            "air strike",
            "airstrike",
            "drone strike",
            "missile",
            "attack",
            "troops",
            "ceasefire",
            "invasion",
            "military",
        ),
    ),
    ("geopolitics.sanctions", ("sanction", "embargo", "tariff", "export control", "blacklist")),
    ("geopolitics.trade", ("trade deal", "trade talks", "trade agreement", "wto")),
    (
        "energy.supply",
        (
            "opec",
            "output cut",
            "production cut",
            "pipeline",
            "refinery",
            "tanker",
            "hormuz",
            "inventories",
        ),
    ),
    (
        "macro.rates",
        (
            "fed",
            "fomc",
            "rate hike",
            "rate cut",
            "interest rate",
            "rbi",
            "ecb",
            "boj",
            "central bank",
        ),
    ),
    ("macro.inflation", ("inflation", "cpi", "pce", "prices rose", "prices fell")),
    ("macro.employment", ("jobs report", "payrolls", "unemployment", "jobless")),
    ("macro.growth", ("gdp", "recession", "pmi", "industrial output")),
    (
        "corporate.earnings",
        ("earnings", "quarterly results", "revenue", "profit", "guidance", "eps"),
    ),
    ("corporate.mna", ("acquire", "acquisition", "merger", "takeover", "buyout")),
    (
        "corporate.governance",
        (
            "ceo",
            "resigns",
            "appointed",
            "board of directors",
            "boardroom",
            "lawsuit",
            "probe",
            "investigation",
        ),
    ),
    ("filing.insider", ("form 4", "insider", "10b5-1")),
    ("filing.institutional", ("13f", "stake in", "hedge fund", "activist investor")),
    (
        "policy.politics",
        ("election", "congress", "senate", "parliament", "legislation", "regulation", "budget"),
    ),
    ("markets.crypto", ("bitcoin", "ethereum", "crypto", "stablecoin", "etf approval")),
    (
        "markets.move",
        (
            "stocks",
            "shares",
            "rally",
            "plunge",
            "surge",
            "sell-off",
            "record high",
            "nifty",
            "sensex",
            "s&p",
        ),
    ),
    ("tech.ai", ("ai ", "chip", "semiconductor", "nvidia", "data center", "gpu")),
]


def normalize_title(title: str, n_words: int = 8) -> str:
    words = re.findall(r"[a-z0-9]+", title.lower())
    content = [w for w in words if w not in STOPWORDS and len(w) > 1]
    return " ".join(content[:n_words])


def dedup_key(title: str, published_at: datetime | None) -> str:
    day = (published_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y%m%d")
    norm = normalize_title(title)
    return hashlib.sha1(f"{day}|{norm}".encode()).hexdigest()[:40]


_TAXONOMY_RE: list[tuple[str, re.Pattern[str]]] = [
    (
        etype,
        re.compile(r"\b(?:" + "|".join(re.escape(k.strip()) for k in kws) + r")(?:s|es|ed|ing)?\b"),
    )
    for etype, kws in TAXONOMY
]


def classify(text: str) -> tuple[str, list[str]]:
    """Word-boundary keyword taxonomy ('award' must not match 'war')."""
    lowered = text.lower()
    hits = [etype for etype, pattern in _TAXONOMY_RE if pattern.search(lowered)]
    return (hits[0] if hits else "general.news"), hits


def upsert_event_from_document(
    session: Session, doc: Document, link: LinkResult, created_by_id: str
) -> tuple[Event, bool]:
    """Attach a document to its canonical event, creating the event if new.
    Returns (event, created)."""
    title = doc.title or (doc.text_excerpt or "")[:120] or "untitled"
    key = dedup_key(title, doc.published_at)
    event = session.execute(select(Event).where(Event.dedup_key == key)).scalar_one_or_none()
    created = False
    # Structured sources (GDELT CAMEO codes, filings) pass a type hint that beats
    # keyword classification; free-text sources rely on the taxonomy.
    hint = (doc.raw or {}).get("event_type_hint")
    if event is None:
        event_type, all_types = classify(f"{title} {doc.text_excerpt or ''}")
        if hint:
            event_type, all_types = hint, [hint, *all_types]
        tags = sorted(
            set(all_types)
            | {f"country:{c}" for c in link.countries}
            | {f"commodity:{c.lower().replace(' ', '_')}" for c in link.commodities}
        )
        event = Event(
            title=title[:500],
            summary=(doc.text_excerpt or "")[:2000] or None,
            event_type=event_type,
            occurred_at=doc.published_at,
            geo={"country": link.countries[0]} if link.countries else {},
            importance=None,
            tags=tags,
            dedup_key=key,
            created_by_kind="system",
            created_by_id=created_by_id,
            attrs={"source_count": 1},
        )
        session.add(event)
        session.flush()
        created = True
        for entity_id in link.entity_ids:
            session.add(EventEntity(event_id=event.id, entity_id=entity_id, role="mentioned"))
    else:
        # Later coverage enriches the event: merge tags, entities, geo.
        attrs = dict(event.attrs)
        attrs["source_count"] = attrs.get("source_count", 1) + 1
        event.attrs = attrs
        _, all_types = classify(f"{title} {doc.text_excerpt or ''}")
        if hint:
            all_types = [hint, *all_types]
        new_tags = (
            set(all_types)
            | {f"country:{c}" for c in link.countries}
            | {f"commodity:{c.lower().replace(' ', '_')}" for c in link.commodities}
        )
        event.tags = sorted(set(event.tags) | new_tags)
        if not event.geo and link.countries:
            event.geo = {"country": link.countries[0]}
        existing = {
            row.entity_id
            for row in session.execute(
                select(EventEntity).where(EventEntity.event_id == event.id)
            ).scalars()
        }
        for entity_id in link.entity_ids:
            if entity_id not in existing:
                session.add(EventEntity(event_id=event.id, entity_id=entity_id, role="mentioned"))

    session.add(
        Claim(
            event_id=event.id,
            document_id=doc.id,
            text=title[:2000],
            claim_time=doc.published_at,
            confidence=Decimal("0.50"),
            extracted_by=created_by_id,
        )
    )
    return event, created
