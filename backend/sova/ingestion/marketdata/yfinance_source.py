"""yfinance adapter — the universal last-resort MarketDataSource for every
market during the paper phase (owner decision, docs/research/phase1-source-list.md).

Uses the official ranaroussi/yfinance package. Symbols are already in Yahoo
format in Sova's canonical scheme ('RELIANCE.NS', 'CL=F', 'BTC-USD', 'EURUSD=X').
Optional proxy rotation (SOVA_WEBSHARE_PROXIES) is applied only after a
throttle error, never by default — cache and back off first.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from decimal import Decimal

from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

_INTERVALS = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "60m", "1d": "1d", "1wk": "1wk"}


class YFinanceSource(MarketDataSource):
    name = "yfinance"
    asset_classes = frozenset()  # everything

    def __init__(self, proxies: list[str] | None = None, budget: RateBudget | None = None):
        self._proxies = [p for p in (proxies or []) if p]
        self._proxy_idx = -1
        self._budget = budget or RateBudget("yfinance", per_minute=60)

    def _rotate_proxy(self) -> None:
        if not self._proxies:
            return
        import yfinance as yf

        self._proxy_idx = (self._proxy_idx + 1) % len(self._proxies)
        proxy = self._proxies[self._proxy_idx]
        try:
            yf.set_config(proxy=proxy)
            log.warning(
                "yfinance throttled; rotated to proxy %d/%d",
                self._proxy_idx + 1,
                len(self._proxies),
            )
        except Exception as exc:  # pragma: no cover - depends on yfinance version
            log.warning("could not set yfinance proxy: %s", exc)

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        import yfinance as yf

        interval = _INTERVALS.get(timeframe)
        if interval is None:
            raise SourceUnavailable(f"yfinance: unsupported timeframe {timeframe!r}")
        self._budget.consume()
        try:
            df = yf.Ticker(symbol).history(
                start=start, end=end, interval=interval, auto_adjust=False, actions=False
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "rate" in msg or "429" in msg or "too many" in msg:
                self._rotate_proxy()
            raise SourceUnavailable(f"yfinance {symbol}: {exc}") from exc
        return frame_to_bars(df)

    def check(self) -> SourceCheck:
        try:
            import yfinance as yf

            info = yf.Ticker("SPY").fast_info
            price = info["lastPrice"]
            return SourceCheck(self.name, True, f"SPY last={price:.2f}")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def frame_to_bars(df) -> list[BarData]:
    """Convert a yfinance-style OHLCV DataFrame to BarData (UTC, Decimal)."""
    bars: list[BarData] = []
    if df is None or len(df) == 0:
        return bars
    has_volume = "Volume" in df.columns
    for ts, row in df.iterrows():
        if row[["Open", "High", "Low", "Close"]].isna().any():
            continue
        ts_py = ts.to_pydatetime()
        if ts_py.tzinfo is None:
            ts_py = ts_py.replace(tzinfo=UTC)
        bars.append(
            BarData(
                ts=ts_py.astimezone(UTC),
                open=Decimal(str(round(float(row["Open"]), 8))),
                high=Decimal(str(round(float(row["High"]), 8))),
                low=Decimal(str(round(float(row["Low"]), 8))),
                close=Decimal(str(round(float(row["Close"]), 8))),
                volume=Decimal(str(int(row["Volume"])))
                if has_volume and row["Volume"] == row["Volume"]
                else None,
            )
        )
    return bars
