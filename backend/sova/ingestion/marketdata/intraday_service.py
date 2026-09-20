"""Fetch and store intraday bars ('5m' / '1m' / '1h') for a symbol list through the
market-data fallback chain, into the same `bars` table the daily bars use
(UNIQUE instrument/timeframe/ts; `timeframe` = '5m' etc.).

Window: by default the current session (from its open, or the last completed
session when the market is closed) up to `now`; the fetch starts a little before
the open so the first opening-range bar is never missed. Alpaca's IEX feed serves
1Min/5Min/1Hour for US equities/ETFs (free plan, IEX venue volume only); yfinance is
the universal fallback but keeps 5m history for ~60 days and 1m for ~7 days. Futures
(ES=F/NQ=F/RTY=F) come from yfinance only (Alpaca has no futures data).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from sova.execution import intraday
from sova.ingestion.marketdata.service import latest_bar_ts, resolve_instrument, upsert_bars
from sova.knowledge import calendar as mcal

log = logging.getLogger("sova.ingestion.intraday")

PRE_OPEN_PAD = timedelta(minutes=5)


@dataclass
class IntradayFetchReport:
    timeframe: str
    start: datetime
    end: datetime
    written: dict[str, int] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)
    latest: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "timeframe": self.timeframe,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "written": self.written,
            "sources": self.sources,
            "latest": self.latest,
            "errors": self.errors,
            "skipped": self.skipped,
        }


def fetch_window(
    market: str, now: datetime | None = None, sessions: int = 1
) -> tuple[datetime, datetime]:
    """[open of the session `sessions` back, now]: today's session once it has
    opened, else the last completed one. `sessions=2` also covers yesterday."""
    now = now or datetime.now(UTC)
    win = intraday.last_session(market, now)
    for _ in range(max(sessions - 1, 0)):
        win = intraday.last_session(market, win.open - timedelta(minutes=1))
    return win.open - PRE_OPEN_PAD, now


def fetch_intraday_bars(
    session: Session,
    chain,
    symbols: list[str],
    timeframe: str = "5m",
    start: datetime | None = None,
    end: datetime | None = None,
    now: datetime | None = None,
    sessions: int = 1,
    create_missing: bool = False,
    asset_class: str = "etf",
) -> IntradayFetchReport:
    """Fetch `timeframe` bars for each symbol via the chain and upsert them. Unknown
    symbols are skipped unless `create_missing` (then created as `asset_class`).
    One symbol's failure never stops the others; errors are reported per symbol."""
    now = now or datetime.now(UTC)
    if timeframe not in intraday.INTRADAY_TIMEFRAMES:
        raise ValueError(f"intraday timeframe expected, got {timeframe!r}")
    report: IntradayFetchReport | None = None
    for raw in symbols:
        sym = raw.strip().upper()
        if not sym:
            continue
        inst = resolve_instrument(session, sym, create=False)
        if inst is None:
            if not create_missing:
                if report is None:
                    s0, e0 = start or fetch_window("US", now, sessions)[0], end or now
                    report = IntradayFetchReport(timeframe, s0, e0)
                report.skipped.append(sym)
                continue
            inst = resolve_instrument(session, sym, create=True, asset_class=asset_class)
        market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange)
        try:
            s, e = (start, end or now) if start is not None else fetch_window(market, now, sessions)
        except Exception:  # calendar gap: fall back to a flat 2-day window
            s, e = now - timedelta(days=2), now
        if report is None:
            report = IntradayFetchReport(timeframe, s, e)
        try:
            bars = chain.get_bars(inst.symbol, timeframe, s, e, asset_class=inst.asset_class)
            written = upsert_bars(
                session, inst, timeframe, bars, getattr(chain, "last_source", None) or "?"
            )
            report.written[sym] = written
            report.sources[sym] = getattr(chain, "last_source", None) or "?"
            if bars:
                report.latest[sym] = max(b.ts for b in bars).isoformat()
        except Exception as exc:
            log.info("intraday bars failed for %s: %s", sym, exc)
            report.errors[sym] = f"{type(exc).__name__}: {exc}"[:300]
    if report is None:
        report = IntradayFetchReport(timeframe, start or now, end or now)
    session.flush()
    return report


def latest_intraday_ts(session: Session, symbol: str, timeframe: str = "5m") -> datetime | None:
    inst = resolve_instrument(session, symbol, create=False)
    return latest_bar_ts(session, inst, timeframe) if inst is not None else None
