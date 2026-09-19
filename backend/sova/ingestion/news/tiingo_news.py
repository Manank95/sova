"""Tiingo News adapter (key: SOVA_TIINGO_API_KEY) — the finance-news backbone.

GET https://api.tiingo.com/tiingo/news. The key is sent as
`Authorization: Token <key>` (Tiingo's documented alternative to `?token=`) so
it never lands in URL logs. `startDate` is date-granular on Tiingo's side, so
`since` is applied again client-side on `publishedDate`. Tickers come back
lowercase and are uppercased into `symbols`.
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

TIINGO_NEWS_URL = "https://api.tiingo.com/tiingo/news"


class TiingoNewsSource(NewsSource):
    name = "tiingo.news"
    kind = "api"

    def __init__(
        self,
        api_key: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        tickers: list[str] | None = None,
        enabled: bool = True,
    ):
        self._api_key = (api_key or "").strip()
        self._enabled = bool(enabled)
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_day=1000)
        self._tickers = [t.strip().lower() for t in (tickers or []) if t.strip()]

    def is_configured(self) -> bool:
        # A key alone is not enough: News is a separate Tiingo entitlement that the
        # free plan lacks (lessons/0006), so it stays off unless explicitly enabled.
        return bool(self._api_key) and self._enabled

    def _query(self, since: datetime | None, limit: int) -> list[dict]:
        if not self.is_configured():
            raise SourceUnavailable(f"{self.name}: no API key configured")
        params: dict[str, object] = {"limit": max(1, min(limit, 1000)), "sortBy": "publishedDate"}
        if since is not None:
            params["startDate"] = since.astimezone(UTC).date().isoformat()
        if self._tickers:
            params["tickers"] = ",".join(self._tickers)
        payload = get_json(
            self._client,
            TIINGO_NEWS_URL,
            name=self.name,
            budget=self._budget,
            params=params,
            headers={"Authorization": f"Token {self._api_key}"},
        )
        if isinstance(payload, dict):  # errors arrive as {"detail": "..."}
            detail = clean_text(payload.get("detail"), 200) or "unexpected object response"
            raise SourceUnavailable(f"{self.name}: {detail}")
        if not isinstance(payload, list):
            raise SourceUnavailable(f"{self.name}: unexpected response shape")
        return [row for row in payload if isinstance(row, dict)]

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        items: list[NewsItem] = []
        for row in self._query(since, limit):
            published = parse_utc(row.get("publishedDate"))
            if not is_newer(published, since):
                continue
            tickers = row.get("tickers") if isinstance(row.get("tickers"), list) else []
            tags = row.get("tags") if isinstance(row.get("tags"), list) else []
            items.append(
                NewsItem(
                    title=clean_title(row.get("title")),
                    url=clean_url(row.get("url")),
                    published_at=published,
                    text=clean_text(row.get("description")),
                    external_id=str(row["id"]) if row.get("id") is not None else None,
                    symbols=sorted(
                        {t.upper() for t in tickers if isinstance(t, str) and t.strip()}
                    ),
                    raw={
                        "source": clean_text(row.get("source"), 100),
                        "tags": [clean_text(t, 50) for t in tags[:20]],
                        "crawl_date": clean_text(row.get("crawlDate"), 40),
                    },
                )
            )
        return items[:limit]

    def check(self) -> SourceCheck:
        if not self._api_key:
            return SourceCheck(self.name, False, "no API key configured", configured=False)
        if not self._enabled:
            return SourceCheck(
                self.name,
                False,
                "disabled: Tiingo News is not in the free plan; set "
                "SOVA_TIINGO_NEWS_ENABLED=1 only if your plan includes the News API",
                configured=False,
            )
        try:
            rows = self._query(None, 1)
            return SourceCheck(self.name, True, f"{len(rows)} item(s) returned")
        except Exception as exc:
            if "403" in str(exc):
                # Valid token but no News entitlement: Tiingo grants the News API
                # per account on request (lessons/0006). Not a failure of ours.
                return SourceCheck(
                    self.name,
                    False,
                    "HTTP 403: Tiingo News API needs per-account approval — request it in "
                    "the Tiingo dashboard (token itself is valid)",
                    configured=False,
                )
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def build_all(settings, session=None) -> list[NewsSource]:
    enabled = bool(getattr(settings, "tiingo_news_enabled", False))
    return [TiingoNewsSource(settings.tiingo_api_key, enabled=enabled)]
