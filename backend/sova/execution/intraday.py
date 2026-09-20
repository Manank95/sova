"""...

Pure functions over datetimes and bar-like objects (anything with `ts`, `open`,
`high`, `low`, `close`), so strategies can unit-test their intraday logic without
a database. Nothing here imports the engine.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sova.knowledge import calendar as mcal

TIMEFRAME_SPAN: dict[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "1wk": timedelta(days=7),
}
INTRADAY_TIMEFRAMES = ("1m", "5m", "15m", "1h")

# Local zone per calendar key, for session-relative times ("15:45" means 15:45 ET on US).
MARKET_TZ: dict[str, ZoneInfo] = {
    "US": ZoneInfo("America/New_York"),
    "NSE": ZoneInfo("Asia/Kolkata"),
    "BSE": ZoneInfo("Asia/Kolkata"),
    "MCX": ZoneInfo("Asia/Kolkata"),
    "CME_ENERGY": ZoneInfo("America/Chicago"),
    "FX": ZoneInfo("America/New_York"),
    "CRYPTO": UTC,
}

# Minutes before the session close by which a leveraged product must be flat when a
# strategy declares no earlier `flat_by` (design §4: 15:45 ET for a 16:00 ET close).
DEFAULT_CLOSE_BUFFER_MINUTES = 15


def timeframe_span(timeframe: str) -> timedelta:
    """'5m' -> 5 minutes, '1h' -> 1 hour ... ; unknown suffixes raise ValueError."""
    tf = (timeframe or "").lower()
    if tf in TIMEFRAME_SPAN:
        return TIMEFRAME_SPAN[tf]
    if tf.endswith("m") and tf[:-1].isdigit():
        return timedelta(minutes=int(tf[:-1]))
    if tf.endswith("h") and tf[:-1].isdigit():
        return timedelta(hours=int(tf[:-1]))
    raise ValueError(f"unknown timeframe {timeframe!r}")


def is_intraday(timeframe: str) -> bool:
    return (timeframe or "").lower() not in ("1d", "1wk")


def known_at(bar_ts: datetime, market: str, timeframe: str) -> datetime:
    """When a bar's close became public: ts + span for intraday bars (vendors stamp
    them at the bar START), the session close for 1d bars (B11 semantics)."""
    if not is_intraday(timeframe):
        return mcal.bar_close_time(market, bar_ts)
    return bar_ts + timeframe_span(timeframe)


def market_tz(market: str) -> ZoneInfo:
    return MARKET_TZ.get(market, UTC)


def parse_hhmm(value: str) -> time:
    hh, mm = str(value).split(":")
    return time(int(hh), int(mm))


@dataclass(frozen=True)
class SessionWindow:
    """One trading session: local date plus open/close instants (UTC)."""

    market: str
    day: date
    open: datetime
    close: datetime

    def contains(self, ts: datetime) -> bool:
        return self.open <= ts < self.close

    def local(self, hhmm: str) -> datetime:
        """The instant `hhmm` (market-local wall time) falls on this session's day."""
        tz = market_tz(self.market)
        return datetime.combine(self.day, parse_hhmm(hhmm), tzinfo=tz).astimezone(UTC)


def _aware(ts: datetime) -> datetime:
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)


def session_for_day(market: str, day: date) -> SessionWindow | None:
    """The session on local `day`, or None when the market is closed that day."""
    if not mcal.sessions_between(market, day, day):
        return None
    tz = market_tz(market)
    midnight = datetime.combine(day, time(0), tzinfo=tz).astimezone(UTC)
    open_ = mcal.next_open(market, midnight - timedelta(minutes=1))
    if open_.astimezone(tz).date() != day:  # calendar gap; be safe
        return None
    close = mcal.next_close(market, open_)
    return SessionWindow(market, day, open_, close)


def current_session(market: str, now: datetime) -> SessionWindow | None:
    """The session on `now`'s local calendar day (whether or not it has opened yet);
    None on weekends/holidays."""
    now = _aware(now)
    return session_for_day(market, now.astimezone(market_tz(market)).date())


def last_session(market: str, now: datetime) -> SessionWindow:
    """The most recent session whose open is at or before `now` (today's once it has
    opened, else the previous one)."""
    now = _aware(now)
    day = now.astimezone(market_tz(market)).date()
    for _ in range(15):
        win = session_for_day(market, day)
        if win is not None and win.open <= now:
            return win
        day -= timedelta(days=1)
    raise RuntimeError(f"no {market} session found in the 15 days before {now}")


def next_session(market: str, now: datetime) -> SessionWindow:
    """The first session whose close is after `now`: today's while it is still
    trading (or has not opened), else the next trading day's."""
    now = _aware(now)
    day = now.astimezone(market_tz(market)).date()
    for _ in range(15):
        win = session_for_day(market, day)
        if win is not None and win.close > now:
            return win
        day += timedelta(days=1)
    raise RuntimeError(f"no {market} session found in the 15 days after {now}")


def flatten_deadline(
    session: SessionWindow,
    flat_by: str | None,
    close_buffer_minutes: int = DEFAULT_CLOSE_BUFFER_MINUTES,
) -> datetime:
    """When positions must be flat: the strategy's `flat_by` (session-local "HH:MM")
    but never later than `close_buffer_minutes` before the close, so an early-close
    day (13:00 ET) still flattens in time."""
    structural = session.close - timedelta(minutes=close_buffer_minutes)
    if not flat_by:
        return structural
    return min(session.local(flat_by), structural)


@dataclass(frozen=True)
class OpeningRange:
    high: Decimal
    low: Decimal
    start: datetime  # session open
    end: datetime  # start + minutes (range complete once a bar closes at/after this)
    bars: int

    @property
    def width(self) -> Decimal:
        return self.high - self.low


def stop_hit(rng: OpeningRange, bar: Any, direction: str) -> bool:
    """...
..."""
    if direction == "long":
        return Decimal(bar.low) <= rng.low
    if direction == "short":
        return Decimal(bar.high) >= rng.high
    return False


def in_window(ts: datetime, start: datetime | None, end: datetime | None) -> bool:
    ts = _aware(ts)
    if start is not None and ts < start:
        return False
    return not (end is not None and ts > end)


def session_bars(bars: list[Any], session: SessionWindow) -> list[Any]:
    """Bars stamped inside one session (by start timestamp)."""
    return [b for b in bars if session.open <= _aware(b.ts) < session.close]


def sessions_held(market: str, opened_at: datetime, now: datetime) -> int:
    """Completed sessions since the day a lot was opened (open Fri, now Mon -> 1)."""
    start = _aware(opened_at).astimezone(market_tz(market)).date() + timedelta(days=1)
    end = _aware(now).astimezone(market_tz(market)).date()
    if start > end:
        return 0
    return len(mcal.sessions_between(market, start, end))
