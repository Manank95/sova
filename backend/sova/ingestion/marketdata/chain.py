"""Fallback chain: per asset class, try primaries in order, then the universal
fallback (yfinance). Records which source served each request so bars carry
provenance (`bars.source`)."""

from __future__ import annotations

import logging
from datetime import datetime

from sova.ingestion.ratelimit import BudgetExhausted
from sova.providers.base import BarData, MarketDataSource, SourceUnavailable

log = logging.getLogger(__name__)


class FallbackMarketData(MarketDataSource):
    name = "chain"

    def __init__(self, sources: list[MarketDataSource], fallback: MarketDataSource):
        self._sources = sources
        self._fallback = fallback
        self.last_source: str | None = None

    def get_bars(
        self,
        symbol: str,
        timeframe: str,
        start: datetime,
        end: datetime,
        asset_class: str = "equity",
    ) -> list[BarData]:
        candidates = [s for s in self._sources if s.is_configured() and s.supports(asset_class)]
        candidates.append(self._fallback)
        errors: list[str] = []
        for source in candidates:
            try:
                bars = source.get_bars(symbol, timeframe, start, end)
            except (SourceUnavailable, BudgetExhausted, ValueError) as exc:
                errors.append(f"{source.name}: {exc}")
                log.info("market data source %s unavailable for %s: %s", source.name, symbol, exc)
                continue
            if not bars and source is not self._fallback:
                # Alpaca answers 200 + [] for symbols it does not carry (NSE names, futures),
                # which used to end the chain before yfinance was asked (P4 momentum-India).
                errors.append(f"{source.name}: no bars")
                log.info("market data source %s returned no bars for %s", source.name, symbol)
                continue
            self.last_source = source.name
            return bars
        raise SourceUnavailable(f"all sources failed for {symbol}: {errors}")

    def check(self):  # pragma: no cover - aggregation of individual checks
        return self._fallback.check()
