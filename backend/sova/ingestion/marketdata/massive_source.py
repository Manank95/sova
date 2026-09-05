"""Massive (formerly Polygon.io, rebranded 2025) adapter: US equities/ETFs
aggregates on the Polygon-compatible REST API. Free plan: 5 calls/min, EOD
recency, 2y history.

Base URL verified 2026-09 against https://massive.com/docs (custom-bars page):
the sample `next_url` values point at https://api.massive.com and the path and
params are unchanged from Polygon:
GET /v2/aggs/ticker/{ticker}/range/{mult}/{span}/{from}/{to}?adjusted=true
&sort=asc&limit=50000 (from/to accept YYYY-MM-DD or epoch ms). api.polygon.io
still answers the same routes, so `base_url` is a constructor arg in case the
alias is ever preferred. Auth: `Authorization: Bearer <key>` (equivalent to
?apiKey=, kept out of URLs). Success status is "OK" or "DELAYED"; errors are
{"status": "ERROR", "error": ...} with a matching HTTP code."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from sova.ingestion.marketdata._http import (
    epoch_ms,
    from_epoch_ms,
    get_json,
    make_bar,
    make_client,
    run_check,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.massive.com"
_SPANS = {
    "1m": (1, "minute"),
    "5m": (5, "minute"),
    "15m": (15, "minute"),
    "1h": (1, "hour"),
    "1d": (1, "day"),
    "1wk": (1, "week"),
}
_PAGE_LIMIT = 50_000


class MassiveSource(MarketDataSource):
    name = "massive"
    asset_classes = frozenset({"equity", "etf"})

    def __init__(
        self,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
    ):
        self._key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self._client = make_client(client)
        self._budget = budget or RateBudget("massive", per_minute=5)

    def is_configured(self) -> bool:
        return bool(self._key)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._key}"}

    def _get(self, url: str, params: dict[str, Any] | None) -> dict[str, Any]:
        payload = get_json(
            self.name, self._client, self._budget, url, params=params, headers=self._headers()
        )
        if payload is None:
            return {}
        if not isinstance(payload, dict):
            raise SourceUnavailable("massive: unexpected payload shape")
        if payload.get("status") == "ERROR":
            raise SourceUnavailable(f"massive: {payload.get('error') or payload.get('message')}")
        return payload

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("massive: API key not set")
        span = _SPANS.get(timeframe)
        if span is None:
            raise SourceUnavailable(f"massive: unsupported timeframe {timeframe!r}")
        mult, unit = span
        ticker = symbol.strip().upper().replace("-", ".")  # 'BRK-B' -> 'BRK.B'
        url: str | None = (
            f"{self.base_url}/v2/aggs/ticker/{ticker}/range/{mult}/{unit}"
            f"/{epoch_ms(start)}/{epoch_ms(end)}"
        )
        params: dict[str, Any] | None = {"adjusted": "true", "sort": "asc", "limit": _PAGE_LIMIT}
        bars: list[BarData] = []
        while url:
            payload = self._get(url, params)
            for raw in payload.get("results") or []:
                t = raw.get("t")
                if t is None:
                    continue
                bar = make_bar(
                    from_epoch_ms(int(t)),
                    raw.get("o"),
                    raw.get("h"),
                    raw.get("l"),
                    raw.get("c"),
                    raw.get("v"),
                )
                if bar is not None:
                    bars.append(bar)
            url = payload.get("next_url")
            params = None  # next_url already carries the cursor and options
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            payload = self._get(f"{self.base_url}/v2/aggs/ticker/SPY/prev", {"adjusted": "true"})
            results = payload.get("results") or []
            if not results:
                return f"SPY prev-day: status={payload.get('status')} with no results"
            return f"SPY prev close={results[0].get('c')} ({payload.get('status')})"

        return run_check(self.name, self.is_configured(), probe)


def build(settings: Settings) -> MassiveSource:
    return MassiveSource(settings.massive_api_key)
