"""Reference data for the EDGAR adapter: Form 8-K item codes, form labels, the SEC's
CIK -> ticker file and the set of tickers Sova tracks.

Item codes and titles were checked against the SEC's own Form 8-K (SEC 873 (02-25), OMB
3235-0060, https://www.sec.gov/files/form8-k.pdf, read 2026-11-22). The "latest filings"
Atom feed prints every item of an 8-K in the entry summary ("Item 5.02: Departure of ..."),
so the codes are read from the feed and no filing is fetched: 0 of 4,501 stored 8-K rows
lacked an item line.

Everything read from sec.gov is UNTRUSTED DATA (lessons/0002): tickers must match a strict
pattern, names are cleaned and capped, nothing is interpreted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from sova.ingestion.news._common import http_get
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import SourceUnavailable

log = logging.getLogger(__name__)

COMPANY_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
TICKERS_CACHE_FILENAME = "sec_company_tickers.json"
TICKERS_MAX_AGE_H = 24.0  # the SEC rebuilds the file about once a day
TICKERS_RETRY_S = 900.0  # after a failed refresh, serve the stale copy this long before retrying
MAX_TICKER_ROWS = 50_000  # the file holds ~10,400 rows; refuse something wildly larger

# code -> (short plain-language label for titles, the item's title on Form 8-K)
EIGHT_K_ITEMS: dict[str, tuple[str, str]] = {
    "1.01": ("material agreement", "Entry into a Material Definitive Agreement"),
    "1.02": ("agreement terminated", "Termination of a Material Definitive Agreement"),
    "1.03": ("bankruptcy", "Bankruptcy or Receivership"),
    "1.04": ("mine safety", "Mine Safety - Reporting of Shutdowns and Patterns of Violations"),
    "1.05": ("cyber incident", "Material Cybersecurity Incidents"),
    "2.01": (
        "acquisition/disposal completed",
        "Completion of Acquisition or Disposition of Assets",
    ),
    "2.02": ("results", "Results of Operations and Financial Condition"),
    "2.03": (
        "new debt obligation",
        "Creation of a Direct Financial Obligation or an Obligation under an Off-Balance Sheet "
        "Arrangement of a Registrant",
    ),
    "2.04": (
        "debt acceleration",
        "Triggering Events That Accelerate or Increase a Direct Financial Obligation or an "
        "Obligation under an Off-Balance Sheet Arrangement",
    ),
    "2.05": ("restructuring costs", "Costs Associated with Exit or Disposal Activities"),
    "2.06": ("impairment", "Material Impairments"),
    "3.01": (
        "delisting notice",
        "Notice of Delisting or Failure to Satisfy a Continued Listing Rule or Standard; "
        "Transfer of Listing",
    ),
    "3.02": ("unregistered share sale", "Unregistered Sales of Equity Securities"),
    "3.03": ("holder rights modified", "Material Modification to Rights of Security Holders"),
    "4.01": ("auditor change", "Changes in Registrant's Certifying Accountant"),
    "4.02": (
        "non-reliance on financials",
        "Non-Reliance on Previously Issued Financial Statements or a Related Audit Report or "
        "Completed Interim Review",
    ),
    "5.01": ("change in control", "Changes in Control of Registrant"),
    "5.02": (
        "officer/director change",
        "Departure of Directors or Certain Officers; Election of Directors; Appointment of "
        "Certain Officers; Compensatory Arrangements of Certain Officers",
    ),
    "5.03": (
        "bylaws/fiscal year",
        "Amendments to Articles of Incorporation or Bylaws; Change in Fiscal Year",
    ),
    "5.04": (
        "benefit-plan trading suspension",
        "Temporary Suspension of Trading Under Registrant's Employee Benefit Plans",
    ),
    "5.05": (
        "code of ethics",
        "Amendments to the Registrant's Code of Ethics, or Waiver of a Provision of the Code "
        "of Ethics",
    ),
    "5.06": ("shell status change", "Change in Shell Company Status"),
    "5.07": ("shareholder vote", "Submission of Matters to a Vote of Security Holders"),
    "5.08": ("director nominations", "Shareholder Director Nominations"),
    "6.01": ("ABS material", "ABS Informational and Computational Material"),
    "6.02": ("ABS servicer change", "Change of Servicer or Trustee"),
    "6.03": ("ABS credit support", "Change in Credit Enhancement or Other External Support"),
    "6.04": ("ABS missed distribution", "Failure to Make a Required Distribution"),
    "6.05": ("ABS update", "Securities Act Updating Disclosure"),
    "6.06": ("ABS static pool", "Static Pool"),
    "7.01": ("Reg FD disclosure", "Regulation FD Disclosure"),
    "8.01": ("other events", "Other Events"),
    "9.01": ("exhibits", "Financial Statements and Exhibits"),
}

# 8-K items kept for ANY company with a ticker (the default of
# `SOVA_EDGAR_ANY_COMPANY_8K_ITEMS`): distress, integrity and control events. The routine
# items (1.01, 2.02, 5.02, 7.01, 8.01 ...) are kept only for tracked companies: over eleven
# weeks they were on 86 % of all 8-Ks from listed companies (2.02 alone on 33 %), none of
# those rows was ever triaged above 0.45 and none maps to an instrument Sova trades.
CRITICAL_8K_ITEMS = ("1.03", "1.05", "2.04", "2.05", "2.06", "3.01", "4.01", "4.02", "5.01")

# Order in which item labels appear in a title: the rarest, most consequential first.
_TITLE_ORDER = (
    "4.02", "1.03", "1.05", "3.01", "2.06", "2.04", "5.01", "4.01", "2.05", "5.02", "2.02",
    "2.01", "1.02", "1.01", "3.02", "3.03", "2.03", "5.03", "5.07", "7.01", "8.01",
)  # fmt: skip
_TITLE_RANK = {code: rank for rank, code in enumerate(_TITLE_ORDER)}
MAX_TITLE_ITEMS = 3

FORM_LABELS = {
    "8-K": "current report",
    "4": "insider transaction",
    "10-K": "annual report",
    "10-Q": "quarterly report",
    "13F-HR": "institutional holdings report",
    "SCHEDULE 13D": "5%+ stake, activist",
    "SCHEDULE 13G": "5%+ stake, passive",
    "S-1": "securities registration",
}

# Sova event-taxonomy hint per form / leading 8-K item (consumed by the canonicalizer).
_FORM_HINTS = {
    "4": "filing.insider",
    "13F-HR": "filing.institutional",
    "SCHEDULE 13D": "filing.institutional",
    "SCHEDULE 13G": "filing.institutional",
}
_ITEM_HINTS = {
    "2.02": "corporate.earnings",
    "2.01": "corporate.mna",
    "5.01": "corporate.mna",
    "4.01": "corporate.governance",
    "4.02": "corporate.governance",
    "5.02": "corporate.governance",
}

_ITEM_RE = re.compile(r"\bItem\s+(\d\.\d\d)\b", re.IGNORECASE)
_ITEM_CODE_RE = re.compile(r"^\d\.\d\d$")
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def base_form(form: str) -> str:
    """'8-K/A' -> '8-K' (amendments carry the same items and labels)."""
    return form.split("/", 1)[0].strip()


def parse_8k_items(text: str | None) -> list[str]:
    """Item codes in the order the feed lists them, de-duplicated. Codes that are not on
    Form 8-K are kept (the form is amended from time to time); they just get no label."""
    seen: list[str] = []
    for code in _ITEM_RE.findall(text or ""):
        if code not in seen:
            seen.append(code)
    return seen


def parse_item_codes(value: str | Iterable[str] | None) -> frozenset[str]:
    """A settings value ('1.03, 4.02' or a list) -> a set of well-formed item codes."""
    if value is None:
        return frozenset()
    parts = value.split(",") if isinstance(value, str) else list(value)
    return frozenset(p.strip() for p in parts if _ITEM_CODE_RE.match(p.strip()))


def item_label(code: str) -> str:
    entry = EIGHT_K_ITEMS.get(code)
    return f"{code} {entry[0]}" if entry else code


def title_items(items: list[str]) -> str:
    """'4.02 non-reliance on financials; 5.02 officer/director change; +1 more'. Item 9.01
    (exhibits) accompanies almost every 8-K and is left out unless it is the only item."""
    shown = [c for c in items if c != "9.01"] or list(items)
    shown.sort(key=lambda c: (_TITLE_RANK.get(c, len(_TITLE_RANK)), c))
    labels = [item_label(c) for c in shown[:MAX_TITLE_ITEMS]]
    if len(shown) > MAX_TITLE_ITEMS:
        labels.append(f"+{len(shown) - MAX_TITLE_ITEMS} more")
    return "; ".join(labels)


def event_type_hint(form: str, items: list[str]) -> str | None:
    base = base_form(form)
    if base in _FORM_HINTS:
        return _FORM_HINTS[base]
    if base == "8-K":
        for code in sorted(items, key=lambda c: _TITLE_RANK.get(c, len(_TITLE_RANK))):
            if code in _ITEM_HINTS:
                return _ITEM_HINTS[code]
    return None


# ------------------------------------------------------------------ CIK -> ticker
@dataclass
class CompanyTickers:
    """The SEC's company_tickers.json as a CIK -> tickers map. One CIK can carry several
    tickers (share classes, warrants, preferreds: GOOGL and GOOG, BRK-B and BRK-A); the file
    lists the primary one first, and that order is kept."""

    by_cik: dict[int, list[str]] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> CompanyTickers:
        rows = payload.values() if isinstance(payload, dict) else payload
        if not isinstance(rows, Iterable):
            raise ValueError("company_tickers: unexpected shape")
        by_cik: dict[int, list[str]] = {}
        for count, row in enumerate(rows):
            if count >= MAX_TICKER_ROWS:
                break
            if not isinstance(row, dict):
                continue
            try:
                cik = int(row.get("cik_str"))
            except (TypeError, ValueError):
                continue
            ticker = str(row.get("ticker") or "").strip().upper()
            if cik <= 0 or not _TICKER_RE.match(ticker):
                continue
            bucket = by_cik.setdefault(cik, [])
            if ticker not in bucket:
                bucket.append(ticker)
        if not by_cik:
            raise ValueError("company_tickers: no usable rows")
        return cls(by_cik)

    def tickers(self, cik: str | int | None) -> list[str]:
        try:
            return list(self.by_cik.get(int(cik), [])) if cik not in (None, "") else []
        except (TypeError, ValueError):
            return []

    def ciks_for(self, symbols: Iterable[str]) -> list[int]:
        """CIKs with at least one ticker in `symbols` (upper-case), ascending."""
        wanted = set(symbols)
        return sorted(cik for cik, listed in self.by_cik.items() if wanted.intersection(listed))

    def __len__(self) -> int:
        return len(self.by_cik)


class TickerDirectory:
    """Lazy, cached access to company_tickers.json for every EDGAR form source of a run.

    * One instance is shared by all form sources (`edgar_source.build_all`), and the parsed
      map is also kept per process, so the worker reads the 800 KB file once a day, not once
      per form per cycle.
    * The file is cached under `<data dir>/cache/`; a copy younger than `max_age_h` is used
      without any request. A refresh is ONE budgeted GET through the shared `http_get`
      helper with the configured SEC User-Agent.
    * If the refresh fails, a stale copy is served (tickers change slowly) and the refresh
      is retried after `TICKERS_RETRY_S`. With no copy at all the adapter raises
      SourceUnavailable: under a "tracked companies" rule an empty map would silently drop
      every filing, and a failed source is visible in `sova doctor` where a quiet one is not.
    """

    _memo: dict[str, tuple[float, CompanyTickers]] = {}  # cache path -> (loaded at, map)
    _failed_at: dict[str, float] = {}

    def __init__(
        self,
        user_agent: str,
        cache_path: Path | None,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        max_age_h: float = TICKERS_MAX_AGE_H,
        url: str = COMPANY_TICKERS_URL,
        clock=time.time,
    ):
        self._headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self._cache_path = cache_path
        self._client = client
        self._budget = budget or RateBudget("edgar.tickers", per_minute=2)
        self._max_age_s = max_age_h * 3600
        self._url = url
        self._clock = clock
        self._key = str(cache_path) if cache_path else f"memory:{url}"

    def get(self) -> CompanyTickers:
        now = self._clock()
        memo = self._memo.get(self._key)
        if memo and now - memo[0] < self._max_age_s:
            return memo[1]
        cached, cached_at = self._read_cache()
        if cached is not None and now - cached_at < self._max_age_s:
            self._memo[self._key] = (cached_at, cached)
            return cached
        stale = memo[1] if memo else cached
        failed_at = self._failed_at.get(self._key)
        if stale is not None and failed_at is not None and now - failed_at < TICKERS_RETRY_S:
            return stale
        try:
            fresh = self._download()
        except Exception as exc:
            self._failed_at[self._key] = now
            if stale is not None:
                log.warning("edgar tickers: refresh failed (%s); serving the stale copy", exc)
                return stale
            raise SourceUnavailable(f"edgar: CIK -> ticker file unavailable: {exc}") from exc
        self._failed_at.pop(self._key, None)
        self._memo[self._key] = (now, fresh)
        return fresh

    def describe(self) -> str:
        """One line for `sova check-sources` / `sova doctor`: how old the ticker file is.
        Reads the cache file's timestamp only; no request."""
        path = self._cache_path
        if path is None or not path.is_file():
            return "ticker file not downloaded yet"
        age_h = (self._clock() - path.stat().st_mtime) / 3600
        if age_h * 3600 <= self._max_age_s:
            return f"ticker file {age_h:.0f} h old"
        return f"ticker file STALE ({age_h / 24:.1f} d old; refresh from sec.gov is failing)"

    def _read_cache(self) -> tuple[CompanyTickers | None, float]:
        path = self._cache_path
        if path is None or not path.is_file():
            return None, 0.0
        try:
            return CompanyTickers.from_payload(json.loads(path.read_text())), path.stat().st_mtime
        except (OSError, ValueError) as exc:
            log.warning("edgar tickers: unreadable cache %s (%s)", path, exc)
            return None, 0.0

    def _download(self) -> CompanyTickers:
        client = self._client or httpx.Client()
        response = http_get(
            client,
            self._url,
            name="edgar.tickers",
            budget=self._budget,
            headers=self._headers,
            timeout=60.0,
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SourceUnavailable("edgar.tickers: non-JSON response") from exc
        tickers = CompanyTickers.from_payload(payload)
        self._write_cache(response.content)
        return tickers

    def _write_cache(self, blob: bytes) -> None:
        path = self._cache_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
            with os.fdopen(fd, "wb") as handle:
                handle.write(blob)
            os.replace(tmp, path)
        except OSError as exc:  # a read-only data dir must not stop ingestion
            log.warning("edgar tickers: could not write cache %s (%s)", path, exc)


def tickers_cache_path(settings) -> Path:
    from sova.worker.heartbeat import data_dir

    return data_dir(settings) / "cache" / TICKERS_CACHE_FILENAME


# ------------------------------------------------------- per-company rotation
ROTATION_FILENAME = "sec_company_rotation.json"
REJECTED_MAX_AGE_S = 7 * 86400.0  # past the window in which a filing can still be emitted


def rotation_path(settings) -> Path:
    from sova.worker.heartbeat import data_dir

    return data_dir(settings) / "cache" / ROTATION_FILENAME


class CompanyRotation:
    """When each tracked company's EDGAR record was last read, so a pass that reads only
    some of them takes the ones waiting longest (B63), and which Form 4s of a record were
    found to be the company's own trade in another issuer, so their ownership document is
    read once and not on every turn. A small JSON file next to the ticker cache,
    `{"read_at": {"<cik>": <epoch seconds>}, "rejected": {"<accession>": <epoch seconds>}}`;
    with no path (tests) or an unreadable file the state lives in memory and every company
    counts as never read. Losing the file costs the order of one pass and a few repeated
    look-ups. Rejections older than `REJECTED_MAX_AGE_S` are dropped at each write."""

    def __init__(self, path: Path | None = None):
        self._path = path
        self._read_at: dict[int, float] = {}
        self._rejected: dict[str, float] = {}
        if path is not None and path.is_file():
            try:
                state = json.loads(path.read_text())
                self._read_at = {int(k): float(v) for k, v in state.get("read_at", {}).items()}
                self._rejected = {str(k): float(v) for k, v in state.get("rejected", {}).items()}
            except (OSError, ValueError, TypeError, AttributeError) as exc:
                self._read_at, self._rejected = {}, {}
                log.warning("edgar rotation: unreadable state %s (%s)", path, exc)

    def is_rejected(self, accession: str) -> bool:
        return accession in self._rejected

    def reject(self, accession: str, now: float) -> None:
        """Remember (in memory until the next `mark`) that this filing is not about the
        company whose record lists it."""
        self._rejected[accession] = now

    def due(self, ciks: Iterable[int], count: int) -> list[int]:
        """The `count` companies read longest ago (never read first), ties by CIK."""
        ordered = sorted(set(ciks), key=lambda cik: (self._read_at.get(cik, 0.0), cik))
        return ordered[: max(0, count)]

    def mark(self, ciks: Iterable[int], now: float, keep: Iterable[int] | None = None) -> None:
        """Record a read of `ciks`; with `keep`, forget companies no longer tracked."""
        for cik in ciks:
            self._read_at[cik] = now
        if keep is not None:
            wanted = set(keep)
            self._read_at = {c: t for c, t in self._read_at.items() if c in wanted}
        self._rejected = {a: t for a, t in self._rejected.items() if now - t < REJECTED_MAX_AGE_S}
        if self._path is None:
            return
        tmp: str | None = None
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                dir=str(self._path.parent), prefix=self._path.name, suffix=".tmp"
            )
            with os.fdopen(fd, "w") as handle:
                state = {
                    "read_at": {str(c): t for c, t in self._read_at.items()},
                    "rejected": self._rejected,
                }
                json.dump(state, handle)
            os.replace(tmp, self._path)
        except OSError as exc:  # a read-only data dir must not stop ingestion
            log.warning("edgar rotation: could not write %s (%s)", self._path, exc)
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass


# --------------------------------------------------------------- tracked tickers
def tracked_symbols(session=None, universes: Iterable[str] | None = None) -> frozenset[str]:
    """Tickers Sova tracks: every active instrument in the database plus the symbols of the
    seed universes (`knowledge/seed/universes.yaml`; all of them, or the named ones). With
    no session (tests, `sova doctor`) only the seed universes are used. Indian and crypto
    symbols are in the set too; they simply never match an SEC ticker."""
    symbols: set[str] = set(_universe_symbols(universes))
    if session is not None:
        from sqlalchemy import select

        from sova.models import Instrument

        rows = session.execute(select(Instrument.symbol).where(Instrument.is_active.is_(True)))
        symbols.update(str(s) for s in rows.scalars().all() if s)
    return frozenset(s.strip().upper() for s in symbols if s and s.strip())


def _universe_symbols(names: Iterable[str] | None) -> list[str]:
    import yaml

    from sova.knowledge.seed_loader import SEED_DIR

    path = SEED_DIR / "universes.yaml"
    if not path.is_file():
        return []
    universes = (yaml.safe_load(path.read_text()) or {}).get("universes", {}) or {}
    wanted = {n.strip() for n in names if n.strip()} if names else None
    out: list[str] = []
    for name, spec in universes.items():
        if wanted is not None and name not in wanted:
            continue
        out.extend(str(s) for s in (spec or {}).get("symbols", []) or [])
    return out
