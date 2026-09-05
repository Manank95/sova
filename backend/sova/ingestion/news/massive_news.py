"""Massive (formerly Polygon.io) reference-news adapter (key: SOVA_MASSIVE_API_KEY).

Base URL verified 2026-09-05 from the Massive docs: the sample `next_url` on
https://massive.com/docs/rest/stocks/news is
https://api.massive.com:443/v2/reference/news, so the default base is
https://api.massive.com with the Polygon-compatible path /v2/reference/news
and params (limit<=1000, order, sort, published_utc.gte). The docs say news is
"included in all Stocks plans, updated hourly"; the Basic (free) plan is
"5 API Calls / Minute" shared with market data, hence a 4/min budget — share
one RateBudget with the Massive market-data adapter when it lands. The key is
sent as `Authorization: Bearer <key>` (Polygon convention; `?apiKey=` is the
query-string alternative) so it stays out of URL logs. `insights[]` carries
per-ticker sentiment (positive/neutral/negative + reasoning), kept in raw.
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
    parse_utc,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.massive.com"
NEWS_PATH = "/v2/reference/news"


class MassiveNewsSource(NewsSource):
    name = "massive.news"
    kind = "api"

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        base_url: str = DEFAULT_BASE_URL,
        ticker: str | None = None,
    ):
        self._api_key = (api_key or "").strip()
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=4)
        self._url = base_url.rstrip("/") + NEWS_PATH
        self._ticker = ticker.strip().upper() if ticker else None

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _query(self, since: datetime | None, limit: int) -> list[dict]:
        if not self.is_configured():
            raise SourceUnavailable(f"{self.name}: no API key configured")
        params: dict[str, object] = {
            "limit": max(1, min(limit, 1000)),
            "order": "asc",  # oldest-after-`since` first so a truncated page never skips
            "sort": "published_utc",
        }
        if since is not None:
            params["published_utc.gte"] = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        if self._ticker:
            params["ticker"] = self._ticker
        payload = get_json(
            self._client,
            self._url,
            name=self.name,
            budget=self._budget,
            params=params,
            headers={"Authorization": f"Bearer {self._api_key}"},
        )
        if not isinstance(payload, dict):
            raise SourceUnavailable(f"{self.name}: unexpected response shape")
        status = payload.get("status")
        if status not in (None, "OK"):
            detail = clean_text(payload.get("error") or payload.get("message"), 200)
            raise SourceUnavailable(f"{self.name}: {status}: {detail or 'no detail'}")
        results = payload.get("results")
        if not isinstance(results, list):
            raise SourceUnavailable(f"{self.name}: response has no results list")
        return [row for row in results if isinstance(row, dict)]

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        items: list[NewsItem] = []
        for row in self._query(since, limit):
            published = parse_utc(row.get("published_utc"))
            if not is_newer(published, since):
                continue
            tickers = row.get("tickers") if isinstance(row.get("tickers"), list) else []
            insights = row.get("insights") if isinstance(row.get("insights"), list) else []
            keywords = row.get("keywords") if isinstance(row.get("keywords"), list) else []
            publisher = row.get("publisher") if isinstance(row.get("publisher"), dict) else {}
            items.append(
                NewsItem(
                    title=clean_title(row.get("title")),
                    url=clean_url(row.get("article_url")),
                    published_at=published,
                    text=clean_text(row.get("description")),
                    external_id=clean_text(row.get("id"), 100),
                    symbols=sorted(
                        {t.upper() for t in tickers if isinstance(t, str) and t.strip()}
                    ),
                    raw={
                        "publisher": clean_text(publisher.get("name"), 100),
                        "author": clean_text(row.get("author"), 100),
                        "keywords": [clean_text(k, 50) for k in keywords[:20]],
                        "insights": [
                            {
                                "ticker": clean_text(i.get("ticker"), 20),
                                "sentiment": clean_text(i.get("sentiment"), 20),
                                "reasoning": clean_text(i.get("sentiment_reasoning"), 300),
                            }
                            for i in insights[:20]
                            if isinstance(i, dict)
                        ],
                    },
                )
            )
        return items[:limit]

    def check(self) -> SourceCheck:
        if not self.is_configured():
            return SourceCheck(self.name, False, "no API key configured", configured=False)
        try:
            rows = self._query(None, 1)
            return SourceCheck(self.name, True, f"{len(rows)} item(s) returned")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def build_all(settings, session=None) -> list[NewsSource]:
    return [MassiveNewsSource(settings.massive_api_key)]
