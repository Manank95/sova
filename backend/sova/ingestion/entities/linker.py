"""Rule-based entity linking (v1) with word-boundary gazetteers.

Matches instruments (cashtags, known symbols), companies/orgs (name + aliases
from `entities.canonical.aliases`), countries, and commodities. Every term is
matched on word boundaries so "Goldman" never links Gold and "Indiana" never
links India. The gazetteer is loaded once per ingest run, not per document.
An LLM-assisted linker slots in at P2 behind the same `link()` signature.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Entity, Instrument

_CS = 0  # case-sensitive (short acronyms)
_CI = re.IGNORECASE


def _pattern(term: str, flags: int = _CI, exclude_after: str | None = None) -> re.Pattern[str]:
    tail = rf"(?!\s+{exclude_after}\b)" if exclude_after else ""
    return re.compile(rf"(?<![\w$]){re.escape(term)}{tail}(?![\w])", flags)


COUNTRY_TERMS: dict[str, list[tuple[str, int]]] = {
    "US": [("United States", _CI), ("U.S.", _CS), ("US", _CS), ("Washington", _CI)],
    "IN": [("India", _CI), ("Indian", _CI), ("New Delhi", _CI)],
    "CN": [("China", _CI), ("Chinese", _CI), ("Beijing", _CI)],
    "RU": [("Russia", _CI), ("Russian", _CI), ("Moscow", _CI), ("Kremlin", _CI)],
    "IR": [("Iran", _CI), ("Iranian", _CI), ("Tehran", _CI)],
    "IL": [("Israel", _CI), ("Israeli", _CI)],
    "SA": [("Saudi Arabia", _CI), ("Saudi", _CI), ("Riyadh", _CI)],
    "JP": [("Japan", _CI), ("Japanese", _CI), ("Tokyo", _CI)],
    "GB": [("United Kingdom", _CI), ("UK", _CS), ("Britain", _CI), ("British", _CI)],
    "DE": [("Germany", _CI), ("German", _CI), ("Berlin", _CI)],
    "FR": [("France", _CI), ("French", _CI)],
    "EU": [("European Union", _CI), ("EU", _CS), ("Eurozone", _CI), ("Brussels", _CI)],
    "UA": [("Ukraine", _CI), ("Ukrainian", _CI), ("Kyiv", _CI)],
    "TW": [("Taiwan", _CI), ("Taipei", _CI)],
    "BR": [("Brazil", _CI)],
    "MX": [("Mexico", _CI)],
    "CA": [("Canada", _CI), ("Canadian", _CI)],
    "AU": [("Australia", _CI)],
    "KR": [("South Korea", _CI), ("Seoul", _CI)],
    "VE": [("Venezuela", _CI)],
    "IQ": [("Iraq", _CI)],
    "QA": [("Qatar", _CI)],
    "AE": [("United Arab Emirates", _CI), ("UAE", _CS)],
    "TR": [("Türkiye", _CI), ("Turkish", _CI), ("Ankara", _CI)],  # not "Turkey": poultry
}

COMMODITY_TERMS: dict[str, list[tuple[str, str | None]]] = {
    "Crude Oil": [
        ("crude", None),
        ("crude oil", None),
        ("Brent", None),
        ("WTI", None),
        ("OPEC", None),
        ("OPEC+", None),
        ("oil", None),
    ],
    "Natural Gas": [("natural gas", None), ("LNG", None), ("natgas", None), ("Henry Hub", None)],
    "Gold": [("gold", None), ("bullion", None)],
    "Silver": [("silver", "Lake")],  # "Silver Lake" is a PE firm
    "Copper": [("copper", None)],
    "Wheat": [("wheat", None)],
    "Lithium": [("lithium", None)],
    "Uranium": [("uranium", None)],
}

_COUNTRY_PATTERNS = [
    (_pattern(term, flags), iso2) for iso2, terms in COUNTRY_TERMS.items() for term, flags in terms
]
_COMMODITY_PATTERNS = [
    (_pattern(term, _CI, exclude_after), name)
    for name, terms in COMMODITY_TERMS.items()
    for term, exclude_after in terms
]

CASHTAG = re.compile(r"\$([A-Z]{1,6})\b")
UPPER_TOKEN = re.compile(r"\b([A-Z]{2,6})\b")
COMMON_UPPER = {
    "CEO",
    "CFO",
    "IPO",
    "ETF",
    "GDP",
    "CPI",
    "FED",
    "FOMC",
    "SEC",
    "USD",
    "INR",
    "EU",
    "UK",
    "US",
    "AI",
    "EV",
    "Q1",
    "Q2",
    "Q3",
    "Q4",
    "YOY",
    "EPS",
    "NYSE",
    "NASDAQ",
    "NSE",
    "BSE",
    "RBI",
    "SEBI",
    "OPEC",
    "IMF",
    "WTI",
    "LNG",
    "PM",
    "AM",
    "UN",
    "NATO",
    "GOP",
    "DOJ",
    "FBI",
    "TV",
    "HQ",
    "COO",
    "CTO",
    "PMI",
    "PCE",
    "ISM",
    "ECB",
    "BOJ",
    "BOE",
    "OK",
    "ARCA",
    "UAE",
}


@dataclass
class Gazetteer:
    """Everything link() needs, loaded once per ingest run."""

    instruments: dict[str, Instrument] = field(default_factory=dict)
    named_entities: list[tuple[re.Pattern[str], Entity]] = field(default_factory=list)
    countries: dict[str, Entity] = field(default_factory=dict)
    commodities: dict[str, Entity] = field(default_factory=dict)

    @classmethod
    def load(cls, session: Session) -> Gazetteer:
        gaz = cls()
        for inst in session.execute(
            select(Instrument).where(Instrument.is_active.is_(True))
        ).scalars():
            gaz.instruments[inst.symbol] = inst
        for ent in session.execute(select(Entity)).scalars():
            if ent.kind == "country" and ent.canonical.get("iso2"):
                gaz.countries[ent.canonical["iso2"]] = ent
            elif ent.kind == "commodity":
                gaz.commodities[ent.name] = ent
            elif ent.kind in ("company", "org"):
                names = [ent.name, *ent.canonical.get("aliases", [])]
                for name in names:
                    if len(name) < 3:
                        continue
                    flags = _CI if len(name) >= 5 else _CS
                    gaz.named_entities.append((_pattern(name, flags), ent))
        return gaz


@dataclass
class LinkResult:
    instrument_ids: list
    entity_ids: list
    countries: list[str]
    commodities: list[str]


def link(
    session: Session,
    text: str,
    explicit_symbols: list[str] | None = None,
    gazetteer: Gazetteer | None = None,
) -> LinkResult:
    gaz = gazetteer or Gazetteer.load(session)

    countries = sorted({iso2 for pat, iso2 in _COUNTRY_PATTERNS if pat.search(text)})
    commodities = sorted({name for pat, name in _COMMODITY_PATTERNS if pat.search(text)})

    candidates = set(explicit_symbols or [])
    candidates.update(CASHTAG.findall(text))
    for token in UPPER_TOKEN.findall(text):
        if token in gaz.instruments and token not in COMMON_UPPER:
            candidates.add(token)
    instruments = [gaz.instruments[s] for s in candidates if s in gaz.instruments]

    entity_ids: list = []
    seen: set = set()

    def add(entity: Entity | None) -> None:
        if entity is not None and entity.id not in seen:
            seen.add(entity.id)
            entity_ids.append(entity.id)

    for iso2 in countries:
        add(gaz.countries.get(iso2))
    for name in commodities:
        add(gaz.commodities.get(name))
    for pat, ent in gaz.named_entities:
        if pat.search(text):
            add(ent)
    for inst in instruments:
        if inst.entity_id and inst.entity_id not in seen:
            seen.add(inst.entity_id)
            entity_ids.append(inst.entity_id)

    return LinkResult(
        instrument_ids=[i.id for i in instruments],
        entity_ids=entity_ids,
        countries=countries,
        commodities=commodities,
    )
