"""Market calendar service — sessions and holidays that update year over year.

Backed by `exchange_calendars` (rule-based + maintained holiday data; new
releases carry new-year holidays), so Sova never hardcodes a holiday list.
The seed skill `02-market-calendars` stays the human-readable narrative; the
December refresh job regenerates its holiday appendix from this service and
the owner reviews the diff (see `holidays()`).

Coverage notes:
- NSE: exchange_calendars has no XNSE code; XBOM (BSE) is used as a proxy —
  the two exchanges share the SEBI-aligned holiday list almost entirely.
- MCX: not covered by the library; modelled as XBOM trading days with the
  MCX 09:00–23:30 IST session (approximate; MCX publishes its own list).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import exchange_calendars as xc
import pandas as pd

IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class MarketSpec:
    key: str
    calendar_code: str
    label: str
    note: str | None = None
    # Custom session override (local tz) for markets the library doesn't model.
    custom_open: time | None = None
    custom_close: time | None = None
    custom_tz: ZoneInfo | None = None


MARKETS: dict[str, MarketSpec] = {
    "US": MarketSpec("US", "XNYS", "NYSE/NASDAQ regular session"),
    "NSE": MarketSpec("NSE", "XBOM", "NSE India", note="XBOM (BSE) holiday calendar used as proxy"),
    "BSE": MarketSpec("BSE", "XBOM", "BSE India"),
    "MCX": MarketSpec(
        "MCX",
        "XBOM",
        "MCX commodities",
        note="approximate: BSE trading days with MCX 09:00–23:30 IST session",
        custom_open=time(9, 0),
        custom_close=time(23, 30),
        custom_tz=IST,
    ),
    "CME_ENERGY": MarketSpec("CME_ENERGY", "CMES", "CME/NYMEX Globex (energy, index futures)"),
    "FX": MarketSpec("FX", "24/5", "Forex (24x5)"),
    "CRYPTO": MarketSpec("CRYPTO", "24/7", "Crypto (24x7)"),
}

_cache: dict[str, xc.ExchangeCalendar] = {}


def coverage_end(code: str) -> date | None:
    """Last date a precomputed calendar (e.g. XBOM) covers; None for rule-based ones.
    The December refresh job must fail loudly when next year is not covered."""
    cls = xc.calendar_utils._default_calendar_factories.get(code)
    bound = getattr(cls, "bound_max", None)
    if bound is None:
        return None
    try:
        ts = bound()
    except TypeError:
        return None
    return ts.date() if ts is not None else None


def _cal(code: str, start: str = "2015-01-01", end: str | None = None) -> xc.ExchangeCalendar:
    if end:
        cov = coverage_end(code)
        if cov is not None and pd.Timestamp(end).date() > cov:
            end = cov.isoformat()  # clamp instead of raising inside the library
    key = f"{code}:{start}:{end or ''}"
    if key not in _cache:
        kwargs = {"start": pd.Timestamp(start)}
        if end:
            kwargs["end"] = pd.Timestamp(end)
        _cache[key] = xc.get_calendar(code, **kwargs)
    return _cache[key]


def _utc(ts: datetime) -> pd.Timestamp:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return pd.Timestamp(ts.astimezone(UTC)).floor("min")


def is_open(market: str, ts: datetime) -> bool:
    spec = MARKETS[market]
    cal = _cal(spec.calendar_code)
    t = _utc(ts)
    if spec.custom_open is not None:
        local = ts.astimezone(spec.custom_tz)
        session = pd.Timestamp(local.date())
        if not cal.is_session(session):
            return False
        return spec.custom_open <= local.time() <= spec.custom_close
    return bool(cal.is_open_on_minute(t))


def next_open(market: str, ts: datetime) -> datetime:
    spec = MARKETS[market]
    cal = _cal(spec.calendar_code)
    if spec.custom_open is not None:
        local = ts.astimezone(spec.custom_tz)
        day = local.date()
        for _ in range(15):
            candidate = datetime.combine(day, spec.custom_open, tzinfo=spec.custom_tz)
            if cal.is_session(pd.Timestamp(day)) and candidate > local:
                return candidate.astimezone(UTC)
            day += timedelta(days=1)
        raise RuntimeError("no session found within 15 days")
    return cal.next_open(_utc(ts)).to_pydatetime().astimezone(UTC)


def next_close(market: str, ts: datetime) -> datetime:
    spec = MARKETS[market]
    cal = _cal(spec.calendar_code)
    if spec.custom_open is not None:
        local = ts.astimezone(spec.custom_tz)
        day = local.date()
        for _ in range(15):
            candidate = datetime.combine(day, spec.custom_close, tzinfo=spec.custom_tz)
            if cal.is_session(pd.Timestamp(day)) and candidate > local:
                return candidate.astimezone(UTC)
            day += timedelta(days=1)
        raise RuntimeError("no session found within 15 days")
    return cal.next_close(_utc(ts)).to_pydatetime().astimezone(UTC)


def sessions_between(market: str, start: date, end: date) -> list[date]:
    cal = _cal(MARKETS[market].calendar_code)
    idx = cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))
    return [d.date() for d in idx]


def holidays(market: str, year: int) -> list[date]:
    """Weekday non-sessions in `year` — the list to review each December."""
    code = MARKETS[market].calendar_code
    cov = coverage_end(code)
    if cov is not None and cov < date(year, 1, 1):
        raise ValueError(f"{code} holidays are only recorded through {cov}; {year} is not covered")
    end_day = min(cov, date(year, 12, 31)) if cov is not None else date(year, 12, 31)
    cal = _cal(code, end=(end_day + timedelta(days=5)).isoformat())
    days = pd.bdate_range(f"{year}-01-01", end_day.isoformat())
    sessions = set(cal.sessions_in_range(days[0], days[-1]))
    return [d.date() for d in days if d not in sessions]


def status_now(now: datetime | None = None) -> list[dict]:
    """One row per market for the dashboard session ribbon."""
    now = now or datetime.now(UTC)
    rows = []
    for key, spec in MARKETS.items():
        try:
            open_ = is_open(key, now)
            rows.append(
                {
                    "market": key,
                    "label": spec.label,
                    "open": open_,
                    "next_open": None if open_ else next_open(key, now).isoformat(),
                    "next_close": next_close(key, now).isoformat() if open_ else None,
                    "note": spec.note,
                }
            )
        except Exception as exc:  # a broken calendar must not break the ribbon
            rows.append({"market": key, "label": spec.label, "open": None, "error": str(exc)})
    return rows


def market_for(symbol: str, asset_class: str, exchange: str = "") -> str:
    """MARKETS key an instrument trades on (used by the swarm clock and the scorer)."""
    sym, exch = (symbol or "").upper(), (exchange or "").upper()
    if asset_class == "crypto":
        return "CRYPTO"
    if asset_class == "forex" or sym.startswith("DX-Y"):
        return "FX"
    if asset_class == "future":
        return "CME_ENERGY"
    if exch in ("NSE", "BSE", "MCX"):
        return exch
    if sym == "^NSEI":
        return "NSE"
    if sym == "^BSESN":
        return "BSE"
    return "US"


def bar_close_time(market: str, ts: datetime) -> datetime:
    """When a 1d bar stamped `ts` actually became known. Vendors stamp daily bars at
    the session START (yfinance: 04:00 UTC for US, i.e. midnight ET), so a bar with
    ts inside the horizon may describe a close that happened after it (B11). 24/7
    markets: end of the UTC day. Falls back to ts + 24h when the calendar cannot say."""
    if market == "CRYPTO":
        return ts + timedelta(hours=24)
    try:
        close = next_close(market, ts)
    except Exception:
        return ts + timedelta(hours=24)
    if close - ts > timedelta(hours=30):  # stamp sat in a gap (holiday/weekend); be safe
        return ts + timedelta(hours=24)
    return close
