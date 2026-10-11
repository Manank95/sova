"""Alpha Vantage NEWS_SENTIMENT adapter (key: SOVA_ALPHAVANTAGE_API_KEY).

Free tier is 25 requests/day and 5/minute across ALL Alpha Vantage endpoints; the
budget here mirrors that (RateBudget 25/day, 5/min) and the worker calls it 12x/day
(news ingest every 2 h), always with `since`. The owner's decision (2026-10-11) is
to keep the source ON and fall back when it is unavailable: {"Information": "..."}
(premium-only endpoint or the daily quota) and {"Note": "..."} (per-minute throttle)
come back as HTTP 200 and raise SourceNotEntitled, which ingestion records as a
SOFT skip (never FAIL); {"Error Message": "..."} (bad request / bad key) stays a
SourceUnavailable failure. `apikey` must be a query parameter (the only method AV
documents). Ticker namespaces: plain US equities, "CRYPTO:BTC", "FOREX:USD" —
crypto maps to Sova's "BTC-USD", forex singles are dropped, and only tickers
with relevance_score >= min_relevance are linked (all are kept in raw).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import httpx

from sova.ingestion.news._common import (
    clean_text,
    clean_title,
    clean_url,
    get_json,
    is_newer,
    parse_compact_utc,
    to_float,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import (
    NewsItem,
    NewsSource,
    SourceCheck,
    SourceNotEntitled,
    SourceUnavailable,
)

log = logging.getLogger(__name__)

ALPHAVANTAGE_URL = "https://www.alphavantage.co/query"
NOT_ENTITLED_KEYS = ("Information", "Note")  # premium upsell, daily quota, minute throttle
ERROR_KEYS = ("Error Message",)
SOFT_LIMIT_KEYS = NOT_ENTITLED_KEYS + ERROR_KEYS
FREE_TIER_PER_DAY = 25
FREE_TIER_PER_MINUTE = 5


class AlphaVantageNewsSource(NewsSource):
    name = "alphavantage.news"
    kind = "api"

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        min_relevance: float = 0.15,
        tickers: list[str] | None = None,
        topics: list[str] | None = None,
        enabled: bool = True,
    ):
        self._api_key = (api_key or "").strip()
        self._enabled = bool(enabled)
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(
            self.name, per_day=FREE_TIER_PER_DAY, per_minute=FREE_TIER_PER_MINUTE
        )
        self._min_relevance = min_relevance
        self._tickers = [t.strip().upper() for t in (tickers or []) if t.strip()]
        self._topics = [t.strip() for t in (topics or []) if t.strip()]

    def is_configured(self) -> bool:
        # On by default with a key (owner decision 2026-10-11); a premium-only reply is a
        # soft skip, not a failure. SOVA_ALPHAVANTAGE_NEWS_ENABLED=0 switches it off.
        return bool(self._api_key) and self._enabled

    def _query(self, since: datetime | None, limit: int) -> list[dict]:
        if not self.is_configured():
            raise SourceUnavailable(f"{self.name}: no API key configured")
        params: dict[str, object] = {
            "function": "NEWS_SENTIMENT",
            "apikey": self._api_key,
            "limit": max(1, min(limit, 1000)),
            "sort": "LATEST",
        }
        if since is not None:
            params["time_from"] = since.astimezone(UTC).strftime("%Y%m%dT%H%M")
        if self._tickers:
            params["tickers"] = ",".join(self._tickers)
        if self._topics:
            params["topics"] = ",".join(self._topics)
        payload = get_json(
            self._client, ALPHAVANTAGE_URL, name=self.name, budget=self._budget, params=params
        )
        if not isinstance(payload, dict):
            raise SourceUnavailable(f"{self.name}: unexpected response shape")
        for key in NOT_ENTITLED_KEYS:
            if key in payload:
                raise SourceNotEntitled(f"{self.name}: {key}: {clean_text(payload[key], 200)}")
        for key in ERROR_KEYS:
            if key in payload:
                raise SourceUnavailable(f"{self.name}: {key}: {clean_text(payload[key], 200)}")
        feed = payload.get("feed")
        if not isinstance(feed, list):
            raise SourceUnavailable(f"{self.name}: response has no feed list")
        return [row for row in feed if isinstance(row, dict)]

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        items: list[NewsItem] = []
        for row in self._query(since, limit):
            published = parse_compact_utc(row.get("time_published"), "%Y%m%dT%H%M%S")
            if not is_newer(published, since):
                continue
            symbols: list[str] = []
            sentiments: list[dict] = []
            raw_ts = row.get("ticker_sentiment")
            for entry in raw_ts if isinstance(raw_ts, list) else []:
                if not isinstance(entry, dict):
                    continue
                symbol = canonical_symbol(entry.get("ticker"))
                relevance = to_float(entry.get("relevance_score"))
                sentiments.append(
                    {
                        "ticker": clean_text(entry.get("ticker"), 30),
                        "symbol": symbol,
                        "relevance": relevance,
                        "sentiment": to_float(entry.get("ticker_sentiment_score")),
                        "label": clean_text(entry.get("ticker_sentiment_label"), 30),
                    }
                )
                if symbol and relevance is not None and relevance >= self._min_relevance:
                    if symbol not in symbols:
                        symbols.append(symbol)
            topics = row.get("topics") if isinstance(row.get("topics"), list) else []
            url = clean_url(row.get("url"))
            items.append(
                NewsItem(
                    title=clean_title(row.get("title")),
                    url=url,
                    published_at=published,
                    text=clean_text(row.get("summary")),
                    external_id=url,
                    symbols=symbols,
                    raw={
                        "source": clean_text(row.get("source"), 100),
                        "overall_sentiment_score": to_float(row.get("overall_sentiment_score")),
                        "overall_sentiment_label": clean_text(
                            row.get("overall_sentiment_label"), 30
                        ),
                        "ticker_sentiment": sentiments[:20],
                        "topics": [
                            {
                                "topic": clean_text(t.get("topic"), 60),
                                "relevance": to_float(t.get("relevance_score")),
                            }
                            for t in topics[:10]
                            if isinstance(t, dict)
                        ],
                    },
                )
            )
        return items[:limit]

    def check(self) -> SourceCheck:
        if self._api_key and not self._enabled:
            return SourceCheck(
                self.name,
                False,
                "disabled by SOVA_ALPHAVANTAGE_NEWS_ENABLED=0 (default is on; premium-only "
                "replies are a soft skip)",
                configured=False,
            )
        if not self.is_configured():
            return SourceCheck(self.name, False, "no API key configured", configured=False)
        try:
            rows = self._query(None, 1)
            left = self._budget.remaining_today()
            return SourceCheck(self.name, True, f"{len(rows)} item(s); {left} calls left today")
        except SourceNotEntitled as exc:
            # Reported as SKIP, not FAIL: the plan simply does not include the endpoint
            # today (or the free quota is spent); ingestion falls back to other sources.
            return SourceCheck(self.name, False, f"not entitled: {exc}", configured=False)
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def canonical_symbol(ticker: object) -> str | None:
    """AV namespaces -> Sova canonical: 'CRYPTO:BTC' -> 'BTC-USD'; forex dropped."""
    if not isinstance(ticker, str):
        return None
    symbol = ticker.strip().upper()
    if symbol.startswith("CRYPTO:"):
        return f"{symbol[7:]}-USD" if symbol[7:] else None
    if symbol.startswith("FOREX:"):
        return None
    return symbol or None


def build_all(settings, session=None) -> list[NewsSource]:
    enabled = bool(getattr(settings, "alphavantage_news_enabled", True))
    return [AlphaVantageNewsSource(settings.alphavantage_api_key, enabled=enabled)]
