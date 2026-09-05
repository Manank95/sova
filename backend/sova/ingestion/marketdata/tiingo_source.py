"""Tiingo adapter: US equities/ETFs daily EOD (30y history), the US backup per
phase1-source-list. Free tier: 50 req/hr, 1000 req/day (RateBudget models the
daily cap; the hourly cap surfaces as a 429 -> SourceUnavailable).

Docs: GET https://api.tiingo.com/tiingo/daily/{ticker}/prices?startDate&endDate
returns a list of {"date": "2024-01-02T00:00:00.000Z", "open", "high", "low",
"close", "volume", "adjClose", ...}; auth via `Authorization: Token <key>`
(equivalent to ?token=, kept out of URLs). Unknown tickers are 404
({"detail": "Not found."}) -> []. Intraday (IEX) is a separate product, so
non-1d requests raise SourceUnavailable and the chain moves on."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from sova.ingestion.marketdata._http import (
    get_json,
    iso_date,
    make_bar,
    make_client,
    parse_ts,
    run_check,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

log = logging.getLogger(__name__)

BASE_URL = "https://api.tiingo.com"


class TiingoSource(MarketDataSource):
    name = "tiingo"
    asset_classes = frozenset({"equity", "etf"})

    def __init__(
        self,
        api_key: str,
        base_url: str = BASE_URL,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
    ):
        self._key = api_key.strip()
        self._base = base_url.rstrip("/")
        self._client = make_client(client)
        self._budget = budget or RateBudget("tiingo", per_day=1000)

    def is_configured(self) -> bool:
        return bool(self._key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Token {self._key}", "Content-Type": "application/json"}

    def _prices(self, ticker: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        payload = get_json(
            self.name,
            self._client,
            self._budget,
            f"{self._base}/tiingo/daily/{ticker}/prices",
            params=params,
            headers=self._headers(),
        )
        if payload is None:  # 404: ticker unknown to Tiingo
            return []
        if isinstance(payload, dict):  # {"detail": "..."} on a 200 is still an error
            raise SourceUnavailable(f"tiingo: {payload.get('detail') or payload}")
        return payload if isinstance(payload, list) else []

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("tiingo: API key not set")
        if timeframe != "1d":
            raise SourceUnavailable(f"tiingo: only 1d EOD bars are served (asked {timeframe!r})")
        rows = self._prices(
            symbol.strip().upper(),
            {"startDate": iso_date(start), "endDate": iso_date(end), "format": "json"},
        )
        bars: list[BarData] = []
        for row in rows:
            when = row.get("date")
            if not when:
                continue
            bar = make_bar(
                parse_ts(when),
                row.get("open"),
                row.get("high"),
                row.get("low"),
                row.get("close"),
                row.get("volume"),
            )
            if bar is not None:
                bars.append(bar)
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            rows = self._prices("SPY")  # no dates -> latest EOD row only
            row = rows[0] if rows else {}
            return f"SPY close={row.get('close')} on {row.get('date')}"

        return run_check(self.name, self.is_configured(), probe)


def build(settings: Settings) -> TiingoSource:
    return TiingoSource(settings.tiingo_api_key)
