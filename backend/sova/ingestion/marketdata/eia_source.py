"""EIA Open Data API v2 adapter: petroleum daily/weekly series as 1d bars
(open=high=low=close=value, volume None), the energy backup for crude per
phase1-source-list.

Request shape verified 2026-09 at https://www.eia.gov/opendata/documentation.php:
GET https://api.eia.gov/v2/seriesid/{legacy_series_id}?api_key=...&data[0]=value
&start=YYYY-MM-DD&end=YYYY-MM-DD&sort[0][column]=period&sort[0][direction]=asc
&length=5000&offset=N. The /v2/seriesid/ route translates APIv1 series ids
(e.g. PET.RWTC.D) onto the v2 route + facets. The key must be a URL parameter
("it will not be detected in the HTTP headers"). Response:
{"response": {"total": "N", "data": [{"period": "2024-01-02", "value": "70.38",
...}]}}; values are strings; errors are {"error": "...", "code": 4xx} with a
matching HTTP status (v2.1.10+); unknown series ids are 404 (v2.1.9+) -> [].
JSON responses cap at 5000 rows, hence the offset loop. EIA publishes no
numeric v2 rate limit (keys auto-suspend when abused), so the default budget
is a conservative 60/min.

Sova symbol convention: 'EIA:<code>' where <code> is a short alias (RWTC = WTI
Cushing spot, RBRTE = Brent spot, WCESTUS1 = weekly US crude stocks ex-SPR) or
a full legacy series id ('EIA:PET.RWTC.D'). Weekly series yield one 1d bar per
period date."""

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

BASE_URL = "https://api.eia.gov/v2"
PREFIX = "EIA:"
SERIES_ALIASES = {"RWTC": "PET.RWTC.D", "RBRTE": "PET.RBRTE.D", "WCESTUS1": "PET.WCESTUS1.W"}
_PAGE = 5000


def series_id(symbol: str) -> str | None:
    """'EIA:RWTC' -> 'PET.RWTC.D'; 'EIA:PET.RBRTE.D' passes through; None if not EIA's."""
    s = symbol.strip()
    if not s.upper().startswith(PREFIX) or len(s) <= len(PREFIX):
        return None
    code = s[len(PREFIX) :].upper()
    return SERIES_ALIASES.get(code, code)


def period_to_ts(period: str) -> datetime:
    """EIA periods: '2024' | '2024-01' | '2024-01-05' (| '2024-01-05T13' hourly)."""
    p = period.strip()
    if len(p) == 4:
        p += "-01-01"
    elif len(p) == 7:
        p += "-01"
    return parse_ts(p)


class EIASource(MarketDataSource):
    name = "eia"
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
        self._budget = budget or RateBudget("eia", per_minute=60)

    def is_configured(self) -> bool:
        return bool(self._key)

    def _rows(self, sid: str, params: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        payload = get_json(
            self.name,
            self._client,
            self._budget,
            f"{self._base}/seriesid/{sid}",
            params={"api_key": self._key, "data[0]": "value", **params},
        )
        if not isinstance(payload, dict):
            return [], 0
        if payload.get("error"):
            raise SourceUnavailable(f"eia: {payload['error']}")
        response = payload.get("response") or {}
        rows = response.get("data") or []
        return rows, int(response.get("total") or len(rows))

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("eia: API key not set")
        sid = series_id(symbol)
        if sid is None:
            raise SourceUnavailable(f"eia: not an EIA symbol: {symbol!r}")
        if timeframe != "1d":
            raise SourceUnavailable(f"eia: only 1d bars are served (asked {timeframe!r})")
        base = {
            "start": iso_date(start),
            "end": iso_date(end),
            "sort[0][column]": "period",
            "sort[0][direction]": "asc",
            "length": _PAGE,
        }
        bars: list[BarData] = []
        offset = 0
        while True:
            rows, total = self._rows(sid, {**base, "offset": offset})
            for row in rows:
                value = dec(row.get("value"))
                period = row.get("period")
                if value is None or not period:
                    continue
                ts = period_to_ts(str(period))
                bars.append(BarData(ts=ts, open=value, high=value, low=value, close=value))
            offset += len(rows)
            if not rows or offset >= total:
                break
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            rows, _ = self._rows(
                SERIES_ALIASES["RWTC"],
                {"sort[0][column]": "period", "sort[0][direction]": "desc", "length": 1},
            )
            row = rows[0] if rows else {}
            return f"WTI (PET.RWTC.D)={row.get('value')} on {row.get('period')}"

        return run_check(self.name, self.is_configured(), probe)


def build(settings: Settings) -> EIASource:
    return EIASource(settings.eia_api_key)
