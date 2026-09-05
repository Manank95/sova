"""FRED (St. Louis Fed) adapter: macro/commodity reference series exposed as
daily bars (open=high=low=close=value, volume None) so strategies can treat
e.g. WTI spot (DCOILWTICO) or the 10y yield like any other instrument.

Sova symbol convention: 'FRED:<series_id>' (e.g. 'FRED:DCOILWTICO'); anything
else raises SourceUnavailable so the chain skips this source. Only '1d' is
served: FRED series are daily/weekly/monthly point observations. Missing
observations arrive as value '.' and are skipped.

Docs: GET https://api.stlouisfed.org/fred/series/observations?series_id
&api_key&file_type=json&observation_start&observation_end&sort_order. The key
must be a query parameter (FRED has no header auth). Errors are
{"error_code": 400, "error_message": ...} with a matching HTTP status.
Limit: 120 requests/min."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from sova.ingestion.marketdata._http import (
    dec,
    get_json,
    iso_date,
    make_client,
    parse_ts,
    run_check,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

log = logging.getLogger(__name__)

BASE_URL = "https://api.stlouisfed.org/fred"
PREFIX = "FRED:"


def series_id(symbol: str) -> str | None:
    """'FRED:DCOILWTICO' -> 'DCOILWTICO'; None when the symbol is not FRED's."""
    s = symbol.strip()
    if not s.upper().startswith(PREFIX) or len(s) <= len(PREFIX):
        return None
    return s[len(PREFIX) :].upper()


class FREDSource(MarketDataSource):
    name = "fred"
    asset_classes = frozenset({"index"})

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
        self._budget = budget or RateBudget("fred", per_minute=120)

    def is_configured(self) -> bool:
        return bool(self._key)

    def _observations(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        payload = get_json(
            self.name,
            self._client,
            self._budget,
            f"{self._base}/series/observations",
            params={**params, "api_key": self._key, "file_type": "json"},
        )
        if not isinstance(payload, dict):
            return []
        if payload.get("error_message"):
            raise SourceUnavailable(f"fred: {payload['error_message']}")
        return payload.get("observations") or []

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("fred: API key not set")
        sid = series_id(symbol)
        if sid is None:
            raise SourceUnavailable(f"fred: not a FRED symbol: {symbol!r}")
        if timeframe != "1d":
            raise SourceUnavailable(f"fred: only 1d bars are served (asked {timeframe!r})")
        observations = self._observations(
            {
                "series_id": sid,
                "observation_start": iso_date(start),
                "observation_end": iso_date(end),
                "sort_order": "asc",
            }
        )
        bars: list[BarData] = []
        for row in observations:
            value = dec(row.get("value"))  # '.' (no observation) -> None
            when = row.get("date")
            if value is None or not when:
                continue
            bars.append(BarData(ts=parse_ts(when), open=value, high=value, low=value, close=value))
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            rows = self._observations({"series_id": "DCOILWTICO", "sort_order": "desc", "limit": 1})
            row = rows[0] if rows else {}
            return f"DCOILWTICO={row.get('value')} on {row.get('date')}"

        return run_check(self.name, self.is_configured(), probe)


def build(settings: Settings) -> FREDSource:
    return FREDSource(settings.fred_api_key)
