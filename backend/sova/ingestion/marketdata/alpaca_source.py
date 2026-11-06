"""Alpaca Market Data v2 adapter: US equities/ETFs on the IEX feed (free Basic
plan) and crypto via v1beta3 (US location). Primary US-equity source per
docs/research/phase1-source-list.md; uses the same keys as the paper broker.

Docs verified 2026-09: GET {data_url}/v2/stocks/{symbol}/bars and
GET {data_url}/v1beta3/crypto/us/bars?symbols=BTC/USD, both paginated with
`next_page_token`; auth via APCA-API-KEY-ID / APCA-API-SECRET-KEY headers.
Basic plan limit: 200 requests/min."""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import TYPE_CHECKING, Any

import httpx

from sova.ingestion.marketdata._http import (
    get_json,
    make_bar,
    make_client,
    parse_ts,
    rfc3339,
    run_check,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

if TYPE_CHECKING:
    from sova.config import Settings

log = logging.getLogger(__name__)

_TIMEFRAMES = {
    "1m": "1Min",
    "5m": "5Min",
    "15m": "15Min",
    "1h": "1Hour",
    "1d": "1Day",
    "1wk": "1Week",
}
_PAGE_LIMIT = 10_000  # Alpaca's maximum per page for both stocks and crypto
_CRYPTO_QUOTES = {"USD", "USDT", "USDC", "BTC", "ETH", "EUR"}
_CRYPTO_RE = re.compile(r"^([A-Z0-9]{2,10})-([A-Z]{3,4})$")


def to_crypto_pair(symbol: str) -> str | None:
    """Sova 'BTC-USD' -> Alpaca 'BTC/USD'; None for equities (incl. 'BRK-B')."""
    match = _CRYPTO_RE.match(symbol.strip().upper())
    if match and match.group(2) in _CRYPTO_QUOTES:
        return f"{match.group(1)}/{match.group(2)}"
    return None


def to_stock_symbol(symbol: str) -> str:
    """Yahoo-style share classes ('BRK-B') use a dot at Alpaca ('BRK.B')."""
    return symbol.strip().upper().replace("-", ".")


class AlpacaSource(MarketDataSource):
    name = "alpaca"
    asset_classes = frozenset({"equity", "etf", "crypto"})

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        data_url: str = "https://data.alpaca.markets",
        feed: str = "iex",
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
    ):
        self._key = api_key.strip()
        self._secret = api_secret.strip()
        self.data_url = data_url.rstrip("/")
        self._feed = feed
        self._client = make_client(client)
        self._budget = budget or RateBudget("alpaca", per_minute=200)

    def is_configured(self) -> bool:
        return bool(self._key and self._secret)

    def _headers(self) -> dict[str, str]:
        return {"APCA-API-KEY-ID": self._key, "APCA-API-SECRET-KEY": self._secret}

    def get_bars(
        self, symbol: str, timeframe: str, start: datetime, end: datetime
    ) -> list[BarData]:
        if not self.is_configured():
            raise SourceUnavailable("alpaca: API key/secret not set")
        tf = _TIMEFRAMES.get(timeframe)
        if tf is None:
            raise SourceUnavailable(f"alpaca: unsupported timeframe {timeframe!r}")
        params: dict[str, Any] = {
            "timeframe": tf,
            "start": rfc3339(start),
            "end": rfc3339(end),
            "limit": _PAGE_LIMIT,
            "sort": "asc",
        }
        pair = to_crypto_pair(symbol)
        if pair:
            url = f"{self.data_url}/v1beta3/crypto/us/bars"
            params["symbols"] = pair
        else:
            url = f"{self.data_url}/v2/stocks/{to_stock_symbol(symbol)}/bars"
            # "split": prices divided / volumes multiplied through corporate splits, so a
            # 3-for-1 does not print as a -67% day (SOXX, ITA 2026-11-05; KLAC, CRWD earlier;
            # lessons/0020). Dividends stay unadjusted: closes are what the tape showed.
            params.update(feed=self._feed, adjustment="split")

        bars: list[BarData] = []
        page_token: str | None = None
        while True:
            page = {**params, "page_token": page_token} if page_token else params
            payload = get_json(
                self.name, self._client, self._budget, url, params=page, headers=self._headers()
            )
            if not isinstance(payload, dict):
                break
            raw_bars = payload.get("bars") or []
            if pair:  # crypto responses are keyed by pair
                raw_bars = raw_bars.get(pair, []) if isinstance(raw_bars, dict) else []
            for raw in raw_bars:
                if raw.get("t") is None:
                    continue
                bar = make_bar(
                    parse_ts(raw["t"]),
                    raw.get("o"),
                    raw.get("h"),
                    raw.get("l"),
                    raw.get("c"),
                    raw.get("v"),
                )
                if bar is not None:
                    bars.append(bar)
            page_token = payload.get("next_page_token")
            if not page_token:
                break
        return bars

    def check(self) -> SourceCheck:
        def probe() -> str:
            payload = get_json(
                self.name,
                self._client,
                self._budget,
                f"{self.data_url}/v2/stocks/SPY/bars/latest",
                params={"feed": self._feed},
                headers=self._headers(),
            )
            bar = (payload or {}).get("bar") or {}
            return f"SPY latest {self._feed} bar close={bar.get('c')} at {bar.get('t')}"

        return run_check(self.name, self.is_configured(), probe)


def build(settings: Settings) -> AlpacaSource:
    return AlpacaSource(
        settings.alpaca_api_key, settings.alpaca_api_secret, data_url=settings.alpaca_data_url
    )
