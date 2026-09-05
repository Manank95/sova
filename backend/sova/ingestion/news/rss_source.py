"""RSS/Atom adapter (feedparser). Reference implementation for NewsSource.
One instance per feed URL; the seed pack defines the owner's trusted feeds
(Bloomberg, CNBC, Motley Fool, Yahoo Finance) plus geopolitics/tech feeds."""

from __future__ import annotations

import calendar
from datetime import UTC, datetime

from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

USER_AGENT = "Sova/0.1 (+personal research; contact via repo)"


class RSSSource(NewsSource):
    kind = "rss"

    def __init__(self, name: str, url: str):
        self.name = name
        self.url = url

    def _parse(self):
        import feedparser

        feed = feedparser.parse(self.url, agent=USER_AGENT)
        if getattr(feed, "bozo", 0) and not feed.entries:
            raise SourceUnavailable(
                f"{self.name}: {getattr(feed, 'bozo_exception', 'parse error')}"
            )
        return feed

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        feed = self._parse()
        items: list[NewsItem] = []
        for entry in feed.entries[:limit]:
            published = None
            for key in ("published_parsed", "updated_parsed"):
                struct = entry.get(key)
                if struct:
                    published = datetime.fromtimestamp(calendar.timegm(struct), tz=UTC)
                    break
            if since and published and published <= since:
                continue
            summary = entry.get("summary") or entry.get("description")
            items.append(
                NewsItem(
                    title=_strip_html(entry.get("title") or ""),
                    url=entry.get("link"),
                    published_at=published,
                    text=_strip_html(summary) if summary else None,
                    external_id=entry.get("id") or entry.get("link"),
                    raw={"feed": self.name},
                )
            )
        return items

    def check(self) -> SourceCheck:
        try:
            feed = self._parse()
            return SourceCheck(self.name, True, f"{len(feed.entries)} entries")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def _strip_html(text: str) -> str:
    """Drop tags and decode HTML entities (feeds often double-escape: '&amp;amp;')."""
    import html
    import re

    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(html.unescape(text))
    return re.sub(r"\s+", " ", text).strip()
