"""Twelve Data adapter: forex and crypto (primary per phase1-source-list).
Free tier: 8 credits/min, 800/day; one time_series call = 1 credit per symbol.

Docs verified 2026-09: GET https://api.twelvedata.com/time_series with symbol
'EUR/USD' | 'BTC/USD', interval 1min|5min|15min|1h|1day|1week, start_date /
end_date, order, timezone; auth via `Authorization: apikey <key>` (the header
form the docs recommend over ?apikey=). OHLCV values are strings; forex rows
carry no volume. Errors often arrive as HTTP 200 with
{"status": "error", "code": 429, "message": ...}, so the JSON status is
checked as well as the HTTP status."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from sova.ingestion.marketdata._http import (
    get_json,
    make_bar,
    make_client,
    parse_ts,
    run_check,
    to_utc,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

log = logging.getLogger(__name__)

BASE_URL = "https://api.twelvedata.com"
_INTERVALS = {"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1h", "1d": "1day", "1wk": "1week"}
_OUTPUT_MAX = 5000  # vendor cap per call; longer intraday ranges are truncated
_NO_DATA_HINTS = ("no data", "not found")


def to_twelvedata_symbol(symbol: str) -> str:
    """'EURUSD=X' -> 'EUR/USD', 'BTC-USD' -> 'BTC/USD'; 'EUR/USD' passes through."""
    s = symbol.strip().upper()
    if s.endswith("=X"):
        pair = s[:-2]
        return f"{pair[:3]}/{pair[3:]}" if len(pair) == 6 else pair
    if "-" in s:
        base, quote = s.split("-", 1)
        return f"{base}/{quote}"
    return s


class TwelveDataSource(MarketDataSource):
    name = "twelvedata"
    asset_classes = frozenset({"forex", "crypto"})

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
        self._budget = budget or RateBudget("twelvedata", per_minute=8, per_day=800)

    def is_configured(self) -> bool:
        return bool(self._key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"apikey {self._key}"}

    def _time_series(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        payload = get_json(
            self.name,
            self._client,
            self._budget,
            f"{self._base}/time_series",
            params=params,
            headers=self._headers(),
        )
        if not isinstance(payload, dict):
            return []
        if payload.get("status") == "error":
            code = payload.get("code")
            message = str(payload.get("message", ""))
            if code == 404 or (code == 400 and any(h in message.lower() for h in _NO_DATA_HINTS)):
                return []  # unknown symbol / empty range: not a vendor outage
            raise SourceUnavailable(f"twelvedata: {code}: {message}")
        return payload.get("values") or []

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("twelvedata: API key not set")
        interval = _INTERVALS.get(timeframe)
        if interval is None:
            raise SourceUnavailable(f"twelvedata: unsupported timeframe {timeframe!r}")
        values = self._time_series(
            {
                "symbol": to_twelvedata_symbol(symbol),
                "interval": interval,
                "start_date": _stamp(start),
                "end_date": _stamp(end),
                "timezone": "UTC",
                "order": "asc",
                "outputsize": _OUTPUT_MAX,
                "format": "JSON",
            }
        )
        bars: list[BarData] = []
        for raw in values:
            when = raw.get("datetime")
            if not when:
                continue
            bar = make_bar(
                parse_ts(when),
                raw.get("open"),
                raw.get("high"),
                raw.get("low"),
                raw.get("close"),
                raw.get("volume"),
            )
            if bar is not None:
                bars.append(bar)
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            values = self._time_series({"symbol": "EUR/USD", "interval": "1day", "outputsize": 1})
            if not values:
                return "EUR/USD: no values returned"
            return f"EUR/USD close={values[0].get('close')} on {values[0].get('datetime')}"

        return run_check(self.name, self.is_configured(), probe)


def _stamp(dt: datetime) -> str:
    return to_utc(dt).strftime("%Y-%m-%dT%H:%M:%S")


def build(settings: Settings) -> TwelveDataSource:
    return TwelveDataSource(settings.twelvedata_api_key)
