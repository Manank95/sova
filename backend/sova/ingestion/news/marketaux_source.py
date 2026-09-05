"""Marketaux news adapter (key: SOVA_MARKETAUX_API_KEY) — quota supplement.

Free tier (verified 2026-08, docs/research/phase1-source-list.md): 100
requests/day and at most 3 articles per request. The per-day budget is 90, so
the scheduler should call this at most ~4x/hour (every 15-20 minutes) and
always pass `since`; polling faster only burns the quota. Entities carry a
per-symbol sentiment_score which is kept in raw. Quota / token errors come
back as HTTP 200 + {"error": {"code": "usage_limit_reached", ...}} (also
"rate_limit_reached", "invalid_api_token") and become SourceUnavailable.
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
    to_float,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

MARKETAUX_URL = "https://api.marketaux.com/v1/news/all"


class MarketauxSource(NewsSource):
    name = "marketaux"
    kind = "api"

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        page_size: int = 3,
        language: str = "en",
    ):
        self._api_key = (api_key or "").strip()
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_day=90)
        self._page_size = max(1, page_size)
        self._language = language

    def is_configured(self) -> bool:
        return bool(self._api_key)

    def _query(self, since: datetime | None, limit: int) -> list[dict]:
        if not self.is_configured():
            raise SourceUnavailable(f"{self.name}: no API key configured")
        params: dict[str, object] = {
            "api_token": self._api_key,
            "language": self._language,
            "filter_entities": "true",
            "limit": max(1, min(limit, self._page_size)),
        }
        if since is not None:
            params["published_after"] = since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")
        payload = get_json(
            self._client, MARKETAUX_URL, name=self.name, budget=self._budget, params=params
        )
        if not isinstance(payload, dict):
            raise SourceUnavailable(f"{self.name}: unexpected response shape")
        error = payload.get("error")
        if error:
            code = error.get("code") if isinstance(error, dict) else error
            raise SourceUnavailable(f"{self.name}: {clean_text(code, 100) or 'error'}")
        data = payload.get("data")
        if not isinstance(data, list):
            raise SourceUnavailable(f"{self.name}: response has no data list")
        return [row for row in data if isinstance(row, dict)]

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        items: list[NewsItem] = []
        for row in self._query(since, limit):
            published = parse_utc(row.get("published_at"))
            if not is_newer(published, since):
                continue
            entities = row.get("entities") if isinstance(row.get("entities"), list) else []
            symbols: list[str] = []
            summary: list[dict] = []
            for entity in entities:
                if not isinstance(entity, dict):
                    continue
                symbol = entity.get("symbol")
                if not isinstance(symbol, str) or not symbol.strip():
                    continue
                symbol = symbol.strip().upper()
                if symbol not in symbols:
                    symbols.append(symbol)
                summary.append(
                    {
                        "symbol": symbol,
                        "name": clean_text(entity.get("name"), 100),
                        "type": clean_text(entity.get("type"), 30),
                        "sentiment_score": to_float(entity.get("sentiment_score")),
                        "match_score": to_float(entity.get("match_score")),
                    }
                )
            scores = [e["sentiment_score"] for e in summary if e["sentiment_score"] is not None]
            items.append(
                NewsItem(
                    title=clean_title(row.get("title")),
                    url=clean_url(row.get("url")),
                    published_at=published,
                    text=clean_text(row.get("description") or row.get("snippet")),
                    external_id=clean_text(row.get("uuid"), 100),
                    symbols=symbols,
                    raw={
                        "source": clean_text(row.get("source"), 100),
                        "entities": summary[:20],
                        "sentiment": round(sum(scores) / len(scores), 4) if scores else None,
                        "relevance_score": to_float(row.get("relevance_score")),
                    },
                )
            )
        return items[:limit]

    def check(self) -> SourceCheck:
        if not self.is_configured():
            return SourceCheck(self.name, False, "no API key configured", configured=False)
        try:
            rows = self._query(None, 1)
            left = self._budget.remaining_today()
            return SourceCheck(self.name, True, f"{len(rows)} item(s); {left} calls left today")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def build_all(settings, session=None) -> list[NewsSource]:
    return [MarketauxSource(settings.marketaux_api_key)]
