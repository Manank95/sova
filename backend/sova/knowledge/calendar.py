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
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from functools import lru_cache
from pathlib import Path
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
HOLIDAYS_FILE = Path(__file__).parent / "seed" / "holidays.yaml"


@lru_cache(maxsize=1)
def _seed_holidays() -> dict[str, dict[int, dict]]:
    """`seed/holidays.yaml`: {calendar code: {year: {"complete": bool, "source": str,
    "days": {date: name}}}}. A missing or unreadable file is an empty answer, never an error:
    the calendar must keep working (weekday fallback)."""
    import yaml

    try:
        raw = yaml.safe_load(HOLIDAYS_FILE.read_text()) or {}
    except (OSError, yaml.YAMLError):
        return {}
    out: dict[str, dict[int, dict]] = {}
    for code, years in raw.items():
        for year, spec in (years or {}).items():
            days = {
                (d if isinstance(d, date) else date.fromisoformat(str(d))): str(name)
                for d, name in ((spec or {}).get("days") or {}).items()
            }
            out.setdefault(str(code), {})[int(year)] = {
                "complete": bool((spec or {}).get("complete")),
                "source": str((spec or {}).get("source") or ""),
                "days": days,
            }
    return out


def listed_holidays(code: str, year: int) -> dict | None:
    """The seed file's entry for a calendar code and year, or None."""
    return _seed_holidays().get(code, {}).get(year)


def _listed_holiday(code: str, day: date) -> bool:
    spec = listed_holidays(code, day.year)
    return spec is not None and day in spec["days"]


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


def _is_session(code: str, cal: xc.ExchangeCalendar, day: date) -> bool:
    """`cal.is_session`, except past a precomputed calendar's last covered date (XBOM ends
    2026-12-31 in exchange-calendars 4.13.x): there the library raises DateOutOfBounds, so
    every weekday counts as a session except the days listed in `seed/holidays.yaml`. A year
    that file does not mark complete still has unknown holidays - `sova doctor` warns
    (lessons/0024)."""
    cov = coverage_end(code)
    if cov is not None and day > cov:
        return day.weekday() < 5 and not _listed_holiday(code, day)
    return bool(cal.is_session(pd.Timestamp(day)))


def _past_coverage(code: str, cal: xc.ExchangeCalendar, ts: datetime) -> bool:
    """True when `ts` is at or after the last session's open of a precomputed calendar:
    from there the library cannot answer next_open / next_close / is_open_on_minute."""
    if coverage_end(code) is None:
        return False
    return _utc(ts) >= cal.session_open(cal.last_session)


def _weekday_window(cal: xc.ExchangeCalendar, day: date) -> tuple[datetime, datetime]:
    """Open and close of `day` at the exchange's usual hours (those of the last covered
    session), in UTC. Only used past the calendar's coverage."""
    last = cal.last_session
    o = cal.session_open(last).to_pydatetime().astimezone(UTC)
    c = cal.session_close(last).to_pydatetime().astimezone(UTC)
    start = datetime.combine(day, o.time(), tzinfo=UTC)
    return start, start + (c - o)


def _next_weekday_edge(code: str, cal: xc.ExchangeCalendar, ts: datetime, edge: int) -> datetime:
    """First open (edge 0) or close (edge 1) after `ts`, past the calendar's coverage:
    covered sessions as recorded, then every weekday."""
    t = ts if ts.tzinfo else ts.replace(tzinfo=UTC)
    day = t.astimezone(UTC).date() - timedelta(days=1)
    for _ in range(16):
        if _is_session(code, cal, day):
            when = _weekday_window(cal, day)[edge]
            if when > t:
                return when
        day += timedelta(days=1)
    raise RuntimeError("no session found within 15 days")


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
        if not _is_session(spec.calendar_code, cal, local.date()):
            return False
        return spec.custom_open <= local.time() <= spec.custom_close
    if _past_coverage(spec.calendar_code, cal, ts):
        day = t.to_pydatetime().date()
        if not _is_session(spec.calendar_code, cal, day):
            return False
        open_, close = _weekday_window(cal, day)
        return open_ <= t.to_pydatetime() <= close
    return bool(cal.is_open_on_minute(t))


def next_open(market: str, ts: datetime) -> datetime:
    spec = MARKETS[market]
    cal = _cal(spec.calendar_code)
    if spec.custom_open is not None:
        local = ts.astimezone(spec.custom_tz)
        day = local.date()
        for _ in range(15):
            candidate = datetime.combine(day, spec.custom_open, tzinfo=spec.custom_tz)
            if _is_session(spec.calendar_code, cal, day) and candidate > local:
                return candidate.astimezone(UTC)
            day += timedelta(days=1)
        raise RuntimeError("no session found within 15 days")
    if _past_coverage(spec.calendar_code, cal, ts):
        return _next_weekday_edge(spec.calendar_code, cal, ts, 0)
    return cal.next_open(_utc(ts)).to_pydatetime().astimezone(UTC)


def next_close(market: str, ts: datetime) -> datetime:
    spec = MARKETS[market]
    cal = _cal(spec.calendar_code)
    if spec.custom_open is not None:
        local = ts.astimezone(spec.custom_tz)
        day = local.date()
        for _ in range(15):
            candidate = datetime.combine(day, spec.custom_close, tzinfo=spec.custom_tz)
            if _is_session(spec.calendar_code, cal, day) and candidate > local:
                return candidate.astimezone(UTC)
            day += timedelta(days=1)
        raise RuntimeError("no session found within 15 days")
    if _past_coverage(spec.calendar_code, cal, ts):
        return _next_weekday_edge(spec.calendar_code, cal, ts, 1)
    return cal.next_close(_utc(ts)).to_pydatetime().astimezone(UTC)


def sessions_between(market: str, start: date, end: date) -> list[date]:
    code = MARKETS[market].calendar_code
    cal = _cal(code)
    cov = coverage_end(code)
    if cov is None or end <= cov:
        idx = cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(end))
        return [d.date() for d in idx]
    # the range runs past the calendar's coverage: known sessions up to it, weekdays after
    out: list[date] = []
    if start <= cov:
        out = [d.date() for d in cal.sessions_in_range(pd.Timestamp(start), pd.Timestamp(cov))]
    day = max(start, cov + timedelta(days=1))
    while day <= end:
        if _is_session(code, cal, day):
            out.append(day)
        day += timedelta(days=1)
    return out


def holidays(market: str, year: int) -> list[date]:
    """Weekday non-sessions in `year` — the list to review each December."""
    code = MARKETS[market].calendar_code
    cov = coverage_end(code)
    if cov is not None and cov < date(year, 1, 1):
        spec = listed_holidays(code, year)
        if spec is None:
            raise ValueError(
                f"{code} holidays are only recorded through {cov}; {year} is not covered"
            )
        return sorted(d for d in spec["days"] if d.weekday() < 5)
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


def timezone_of(market: str) -> str | None:
    """IANA timezone a market keeps its session in ("America/New_York" for US, "Asia/Kolkata"
    for NSE / BSE / MCX, "America/Chicago" for CME_ENERGY), for showing a fill in exchange
    time. None for the round-the-clock markets (FX, CRYPTO), which have no session
    timezone, and for a market this module does not know."""
    spec = MARKETS.get(market)
    if spec is None or spec.calendar_code in ("24/5", "24/7"):
        return None
    if spec.custom_tz is not None:
        return spec.custom_tz.key
    try:
        return str(_cal(spec.calendar_code).tz)
    except Exception:
        return None


def zone_of(market: str) -> tzinfo:
    """The zone a market's session day is read in; UTC for one with no session."""
    name = timezone_of(market)
    return ZoneInfo(name) if name else UTC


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
