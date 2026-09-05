"""Rule-based entity linking (v1). Finds instruments, companies, countries and
commodities mentioned in text using the DB's instruments/entities tables plus
a small built-in gazetteer. An LLM-assisted linker slots in at P2 behind the
same `link()` signature."""

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Entity, Instrument

COUNTRIES = {
    "united states": "US",
    "u.s.": "US",
    "us ": "US",
    "america": "US",
    "india": "IN",
    "china": "CN",
    "russia": "RU",
    "iran": "IR",
    "israel": "IL",
    "saudi arabia": "SA",
    "japan": "JP",
    "united kingdom": "GB",
    "uk ": "GB",
    "germany": "DE",
    "france": "FR",
    "european union": "EU",
    "eurozone": "EU",
    "ukraine": "UA",
    "taiwan": "TW",
    "brazil": "BR",
    "mexico": "MX",
    "canada": "CA",
    "australia": "AU",
    "south korea": "KR",
    "venezuela": "VE",
    "iraq": "IQ",
    "qatar": "QA",
    "uae": "AE",
    "turkey": "TR",
}

COMMODITIES = {
    "crude": "Crude Oil",
    "oil": "Crude Oil",
    "brent": "Crude Oil",
    "wti": "Crude Oil",
    "opec": "Crude Oil",
    "natural gas": "Natural Gas",
    "lng": "Natural Gas",
    "gold": "Gold",
    "silver": "Silver",
    "copper": "Copper",
    "wheat": "Wheat",
    "lithium": "Lithium",
    "uranium": "Uranium",
}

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
}


@dataclass
class LinkResult:
    instrument_ids: list
    entity_ids: list
    countries: list[str]
    commodities: list[str]


def link(session: Session, text: str, explicit_symbols: list[str] | None = None) -> LinkResult:
    lowered = f" {text.lower()} "
    countries = sorted({code for name, code in COUNTRIES.items() if name in lowered})
    commodities = sorted({c for kw, c in COMMODITIES.items() if f" {kw}" in lowered})

    candidates = set(explicit_symbols or [])
    candidates.update(CASHTAG.findall(text))
    known = {
        row.symbol: row
        for row in session.execute(
            select(Instrument).where(Instrument.is_active.is_(True))
        ).scalars()
    }
    for token in UPPER_TOKEN.findall(text):
        if token in known and token not in COMMON_UPPER:
            candidates.add(token)
    instruments = [known[s] for s in candidates if s in known]

    entity_rows = session.execute(select(Entity)).scalars().all()
    entity_ids = []
    for ent in entity_rows:
        if ent.kind == "country" and ent.canonical.get("iso2") in countries:
            entity_ids.append(ent.id)
        elif ent.kind == "commodity" and ent.name in commodities:
            entity_ids.append(ent.id)
        elif ent.kind == "company" and len(ent.name) > 3 and f" {ent.name.lower()} " in lowered:
            entity_ids.append(ent.id)
    for inst in instruments:
        if inst.entity_id and inst.entity_id not in entity_ids:
            entity_ids.append(inst.entity_id)

    return LinkResult(
        instrument_ids=[i.id for i in instruments],
        entity_ids=entity_ids,
        countries=countries,
        commodities=commodities,
    )
