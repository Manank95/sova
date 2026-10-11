"""Index-constituent lists from niftyindices.com (NSE Indices), parsed as UNTRUSTED
input: every field is validated, only the EQ (mainboard, normal settlement) series is
kept, and nothing from the file is ever executed or used as an instruction.

A dated snapshot of an index is built with `parse_index_csv`; `fetch_index_csv` lets a strategy
diff it against the live lists without any scraping of NSE/BSE/screener pages.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass

import httpx

NIFTYINDICES_BASE = "https://niftyindices.com/IndexConstituent/"
INDEX_FILES = {
    "microcap250": "ind_niftymicrocap250_list.csv",
    "smallcap250": "ind_niftysmallcap250list.csv",
    "midcap150": "ind_niftymidcap150list.csv",
}
_SYMBOL = re.compile(r"^[A-Z0-9&-]{1,20}$")
_CLEAN = re.compile(r"[^A-Za-z0-9 &.()'/-]")
_MAX_ROWS = 2000


@dataclass(frozen=True)
class Constituent:
    symbol: str  # Sova canonical (Yahoo) form, e.g. 'RELIANCE.NS'
    name: str
    industry: str
    index: str


def parse_index_csv(text: str, index: str, suffix: str = ".NS") -> list[Constituent]:
    """Rows of a niftyindices constituent CSV -> validated constituents. Drops rows whose
    symbol is not plain upper-case alphanumerics, whose series is not EQ (BE =
    trade-for-trade, RR/SM/ST = other segments), or that repeat a symbol."""
    out: list[Constituent] = []
    seen: set[str] = set()
    reader = csv.DictReader(text.lstrip("﻿").splitlines())
    for i, row in enumerate(reader):
        if i >= _MAX_ROWS:
            break
        sym = (row.get("Symbol") or "").strip().upper()
        series = (row.get("Series") or "").strip().upper()
        # NSE lists carry DUMMY* placeholders for pending demergers/listings: not tradeable
        if not _SYMBOL.match(sym) or sym.startswith("DUMMY") or series != "EQ" or sym in seen:
            continue
        seen.add(sym)
        out.append(
            Constituent(
                symbol=f"{sym}{suffix}",
                name=_CLEAN.sub("", (row.get("Company Name") or "").strip())[:80],
                industry=_CLEAN.sub("", (row.get("Industry") or "").strip())[:60],
                index=index,
            )
        )
    return out


def fetch_index_csv(index: str, client: httpx.Client | None = None, timeout: float = 30.0) -> str:
    """Raw CSV text for one index (network). Caller parses with `parse_index_csv`."""
    name = INDEX_FILES[index]
    own = client is None
    client = client or httpx.Client(timeout=timeout, follow_redirects=True)
    try:
        resp = client.get(
            NIFTYINDICES_BASE + name, headers={"User-Agent": "sova-research (personal, paper)"}
        )
        resp.raise_for_status()
        return resp.text
    finally:
        if own:
            client.close()


def fetch_constituents(
    indices: list[str], client: httpx.Client | None = None
) -> tuple[list[Constituent], list[str]]:
    """Live constituents for several indices (first index wins on duplicates) plus a
    list of per-index errors (never fatal)."""
    out: dict[str, Constituent] = {}
    errors: list[str] = []
    for index in indices:
        try:
            text = fetch_index_csv(index, client=client)
        except Exception as exc:
            errors.append(f"{index}: {type(exc).__name__}: {exc}"[:200])
            continue
        for c in parse_index_csv(text, index):
            out.setdefault(c.symbol, c)
    return sorted(out.values(), key=lambda c: c.symbol), errors
