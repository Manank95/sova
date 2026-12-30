"""Company fundamentals from yfinance `Ticker.info`, normalised and cached per day.

What yfinance gives for NSE names (verified 2026-10-11 on RELIANCE.NS and
smaller names): marketCap, trailingPE, priceToBook, debtToEquity (PERCENT of total
shareholders' equity, i.e. debt / (equity + reserves)), revenueGrowth and
earningsGrowth (fractions, latest quarter YoY), heldPercentInsiders (promoter-stake
proxy), sector/industry, averageVolume, 52WeekChange, firstTradeDateMilliseconds,
margins, longBusinessSummary, companyOfficers. BSE-only names (`.BO`) frequently
return 404. NOT available anywhere in yfinance: authorised capital, promoter pledge,
R&D spend, auditor changes, face value - those stay `unknown` and are never assumed
to pass.

`fetch_fundamentals(symbols)` reads today's snapshot from `fundamentals_snapshots`
first, fetches the rest politely (60/min budget, waits instead of erroring), stores
every result (failures included, so a bad ticker is not re-fetched all day) and never
raises for a single symbol. `fetch_fn` / `sleep` are injectable so tests need no
network. `commit_every=N` commits the session after every N stored symbols (and at the
end): a 500-name screen then never holds one transaction open for ten minutes
(lessons/0013) and a later failure finds the cache already written.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.ingestion.fundamentals.models import FundamentalsSnapshot
from sova.ingestion.ratelimit import RateBudget

log = logging.getLogger(__name__)

SOURCE = "yfinance"
CRORE = 10_000_000  # 1 crore = 1e7

# Fields the screen's deterministic rules need; coverage is reported on these.
REQUIRED_FIELDS = (
    "price",
    "market_cap_crore",
    "sector",
    "industry",
    "trailing_pe",
    "price_to_book",
    "debt_to_equity",
    "revenue_growth_pct",
    "earnings_growth_pct",
    "promoter_pct",
    "adv_crore",
    "change_52w_pct",
    "first_trade_date",
)
# Owner-relevant checks that no yfinance field answers (reported as unknown, §7 / §9).
UNAVAILABLE_FIELDS = (
    "authorised_capital_crore",
    "promoter_pledge_pct",
    "rd_pct_revenue",
    "auditor_change",
    "face_value",
)


@dataclass
class FundamentalsRecord:
    symbol: str
    as_of: str  # ISO date
    source: str = SOURCE
    name: str | None = None
    currency: str | None = None
    exchange: str | None = None
    price: float | None = None
    market_cap_crore: float | None = None
    sector: str | None = None
    industry: str | None = None
    trailing_pe: float | None = None
    forward_pe: float | None = None
    trailing_eps: float | None = None
    price_to_book: float | None = None
    book_value_per_share: float | None = None
    debt_to_equity: float | None = None  # ratio: total debt / total shareholders' equity
    total_debt_crore: float | None = None
    revenue_growth_pct: float | None = None  # latest quarter YoY
    earnings_growth_pct: float | None = None  # latest quarter YoY
    operating_margin_pct: float | None = None
    profit_margin_pct: float | None = None
    roe_pct: float | None = None
    promoter_pct: float | None = None  # heldPercentInsiders proxy
    institutions_pct: float | None = None
    avg_volume: float | None = None
    adv_crore: float | None = None  # average volume x price / 1e7
    change_52w_pct: float | None = None
    high_52w: float | None = None
    low_52w: float | None = None
    first_trade_date: str | None = None  # ISO date
    listing_age_years: float | None = None
    shares_outstanding: float | None = None
    float_shares: float | None = None
    employees: int | None = None
    dividend_yield_pct: float | None = None
    revenue_crore: float | None = None
    net_income_crore: float | None = None
    operating_cashflow_crore: float | None = None
    free_cashflow_crore: float | None = None
    business_summary: str | None = None  # UNTRUSTED text
    officers: list[dict[str, Any]] = field(default_factory=list)  # UNTRUSTED text
    missing: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def get(self, name: str) -> Any:
        return getattr(self, name, None)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FundamentalsRecord:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


# ----------------------------------------------------------------- normalisation
def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def _pct(value: Any) -> float | None:
    f = _num(value)
    return round(f * 100, 4) if f is not None else None


def _crore(value: Any) -> float | None:
    f = _num(value)
    return round(f / CRORE, 4) if f is not None else None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split())
    return cleaned[:limit] or None


def _first_trade(info: dict[str, Any]) -> date | None:
    ms = _num(info.get("firstTradeDateMilliseconds"))
    if ms is not None and ms > 0:
        return datetime.fromtimestamp(ms / 1000, tz=UTC).date()
    s = _num(info.get("firstTradeDateEpochUtc"))
    if s is not None and s > 0:
        return datetime.fromtimestamp(s, tz=UTC).date()
    return None


def normalise_info(symbol: str, info: dict[str, Any] | None, as_of: date) -> FundamentalsRecord:
    """yfinance `Ticker.info` dict -> FundamentalsRecord (pure; no network)."""
    rec = FundamentalsRecord(symbol=symbol, as_of=as_of.isoformat())
    info = info if isinstance(info, dict) else {}
    price = _num(info.get("currentPrice")) or _num(info.get("regularMarketPrice"))
    if not info or (price is None and _num(info.get("marketCap")) is None):
        rec.error = "no quote data (empty info; delisted, wrong suffix or Yahoo 404)"
        rec.missing = list(REQUIRED_FIELDS)
        return rec
    rec.name = _text(info.get("longName") or info.get("shortName"), 120)
    rec.currency = _text(info.get("currency"), 10)
    rec.exchange = _text(info.get("exchange"), 20)
    rec.price = price
    rec.market_cap_crore = _crore(info.get("marketCap"))
    rec.sector = _text(info.get("sector"), 60)
    rec.industry = _text(info.get("industry"), 80)
    rec.trailing_pe = _num(info.get("trailingPE"))
    rec.forward_pe = _num(info.get("forwardPE"))
    rec.trailing_eps = _num(info.get("trailingEps"))
    rec.price_to_book = _num(info.get("priceToBook"))
    rec.book_value_per_share = _num(info.get("bookValue"))
    de = _num(info.get("debtToEquity"))
    rec.debt_to_equity = round(de / 100, 4) if de is not None else None
    rec.total_debt_crore = _crore(info.get("totalDebt"))
    rec.revenue_growth_pct = _pct(info.get("revenueGrowth"))
    rec.earnings_growth_pct = _pct(info.get("earningsGrowth"))
    rec.operating_margin_pct = _pct(info.get("operatingMargins"))
    rec.profit_margin_pct = _pct(info.get("profitMargins"))
    rec.roe_pct = _pct(info.get("returnOnEquity"))
    rec.promoter_pct = _pct(info.get("heldPercentInsiders"))
    rec.institutions_pct = _pct(info.get("heldPercentInstitutions"))
    rec.avg_volume = _num(info.get("averageVolume"))
    if rec.avg_volume is not None and price is not None:
        rec.adv_crore = round(rec.avg_volume * price / CRORE, 4)
    rec.change_52w_pct = _pct(info.get("52WeekChange"))
    rec.high_52w = _num(info.get("fiftyTwoWeekHigh"))
    rec.low_52w = _num(info.get("fiftyTwoWeekLow"))
    ft = _first_trade(info)
    if ft is not None:
        rec.first_trade_date = ft.isoformat()
        rec.listing_age_years = round((as_of - ft).days / 365.25, 2)
    rec.shares_outstanding = _num(info.get("sharesOutstanding"))
    rec.float_shares = _num(info.get("floatShares"))
    emp = _num(info.get("fullTimeEmployees"))
    rec.employees = int(emp) if emp is not None else None
    dy = _num(info.get("dividendYield"))
    # yfinance switched dividendYield from a fraction to a percent in 2025; treat < 1 as fraction
    rec.dividend_yield_pct = round(dy * 100, 4) if dy is not None and dy < 1 else dy
    rec.revenue_crore = _crore(info.get("totalRevenue"))
    rec.net_income_crore = _crore(info.get("netIncomeToCommon"))
    rec.operating_cashflow_crore = _crore(info.get("operatingCashflow"))
    rec.free_cashflow_crore = _crore(info.get("freeCashflow"))
    rec.business_summary = _text(info.get("longBusinessSummary"), 2500)
    officers = info.get("companyOfficers")
    if isinstance(officers, list):
        for o in officers[:8]:
            if isinstance(o, dict) and o.get("name"):
                rec.officers.append(
                    {"name": _text(o.get("name"), 80), "title": _text(o.get("title"), 80)}
                )
    rec.missing = [f for f in REQUIRED_FIELDS if rec.get(f) is None]
    return rec


# ------------------------------------------------------------------------ cache
def load_cached(
    session: Session, symbols: list[str], as_of: date, source: str = SOURCE
) -> dict[str, FundamentalsRecord]:
    if not symbols:
        return {}
    rows = (
        session.execute(
            select(FundamentalsSnapshot).where(
                FundamentalsSnapshot.symbol.in_(symbols),
                FundamentalsSnapshot.as_of == as_of,
                FundamentalsSnapshot.source == source,
            )
        )
        .scalars()
        .all()
    )
    out: dict[str, FundamentalsRecord] = {}
    for row in rows:
        rec = FundamentalsRecord.from_dict({**row.data, "symbol": row.symbol})
        rec.as_of, rec.source = row.as_of.isoformat(), row.source
        rec.missing, rec.error = list(row.missing or []), row.error
        out[row.symbol] = rec
    return out


def store(session: Session, rec: FundamentalsRecord) -> FundamentalsSnapshot:
    as_of = date.fromisoformat(rec.as_of)
    row = session.execute(
        select(FundamentalsSnapshot).where(
            FundamentalsSnapshot.symbol == rec.symbol,
            FundamentalsSnapshot.as_of == as_of,
            FundamentalsSnapshot.source == rec.source,
        )
    ).scalar_one_or_none()
    data = {k: v for k, v in rec.as_dict().items() if k not in ("missing", "error")}
    if row is None:
        row = FundamentalsSnapshot(symbol=rec.symbol, as_of=as_of, source=rec.source)
        session.add(row)
    row.data, row.missing, row.error = data, list(rec.missing), rec.error
    session.flush()
    return row


def latest_cached(session: Session, symbol: str, source: str = SOURCE) -> FundamentalsRecord | None:
    """Most recent snapshot for one symbol regardless of day (monitor fallback)."""
    row = session.execute(
        select(FundamentalsSnapshot)
        .where(FundamentalsSnapshot.symbol == symbol, FundamentalsSnapshot.source == source)
        .order_by(FundamentalsSnapshot.as_of.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None
    return load_cached(session, [symbol], row.as_of, source).get(symbol)


# ------------------------------------------------------------------------ fetch
def _yfinance_info(symbol: str) -> dict[str, Any]:
    import yfinance as yf

    return dict(yf.Ticker(symbol).info or {})


def _polite_budget() -> RateBudget:
    return RateBudget("yfinance.fundamentals", per_minute=60)


def fetch_fundamentals(
    symbols: list[str],
    *,
    session: Session | None = None,
    as_of: date | None = None,
    fetch_fn: Callable[[str], dict[str, Any]] | None = None,
    budget: RateBudget | None = None,
    sleep: Callable[[float], None] = time.sleep,
    pause_s: float = 0.2,
    force: bool = False,
    progress: Callable[[int, int, str], None] | None = None,
    commit_every: int | None = None,
) -> dict[str, FundamentalsRecord]:
    """symbol -> FundamentalsRecord for every symbol (failures included, with
    `error` set and all required fields listed in `missing`). Cached per day in
    `fundamentals_snapshots` when a session is given; with `commit_every` the session
    is committed after every that many newly stored symbols and once at the end."""
    as_of = as_of or datetime.now(UTC).date()
    fetch_fn = fetch_fn or _yfinance_info
    budget = budget or _polite_budget()
    symbols = list(dict.fromkeys(s for s in symbols if s))
    out: dict[str, FundamentalsRecord] = {}
    if session is not None and not force:
        out.update(load_cached(session, symbols, as_of))
    todo = [s for s in symbols if s not in out]
    uncommitted = 0
    for i, sym in enumerate(todo):
        while not budget.available():  # wait politely instead of raising
            sleep(1.0)
        budget.consume()
        try:
            rec = normalise_info(sym, fetch_fn(sym), as_of)
        except Exception as exc:  # one bad ticker never sinks the screen
            rec = FundamentalsRecord(
                symbol=sym,
                as_of=as_of.isoformat(),
                missing=list(REQUIRED_FIELDS),
                error=f"{type(exc).__name__}: {exc}"[:300],
            )
            log.info("fundamentals %s failed: %s", sym, rec.error)
        out[sym] = rec
        if session is not None:
            store(session, rec)
            uncommitted += 1
            if commit_every and uncommitted >= int(commit_every):
                session.commit()
                uncommitted = 0
        if progress is not None:
            progress(i + 1, len(todo), sym)
        if pause_s and i + 1 < len(todo):
            sleep(pause_s)
    if session is not None and commit_every and uncommitted:
        session.commit()
    return {s: out[s] for s in symbols if s in out}


def coverage_stats(records: dict[str, FundamentalsRecord]) -> dict[str, Any]:
    """How much of the universe has the fields the rules need."""
    total = len(records)
    ok = [r for r in records.values() if r.ok]
    fields = {f: sum(1 for r in ok if r.get(f) is not None) for f in REQUIRED_FIELDS}
    complete = sum(1 for r in ok if not r.missing)
    return {
        "universe": total,
        "fetched_ok": len(ok),
        "fetch_errors": total - len(ok),
        "complete_records": complete,
        "fields": fields,
        "unavailable_in_source": list(UNAVAILABLE_FIELDS),
    }
