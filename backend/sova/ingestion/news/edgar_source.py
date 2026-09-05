"""SEC EDGAR "latest filings" Atom adapter (no key).

One instance per form type (name 'edgar.8-K', 'edgar.4', ...) so budgets and
schedules are per form. SEC etiquette (feed verified live 2026-09-05):
* a descriptive User-Agent with contact info is mandatory (403 without it) —
  taken from settings.edgar_user_agent;
* the fair-access limit is 10 requests/second across ALL of sec.gov, so keep
  per-form budgets small and never fan out in parallel;
* the feed is a rolling window of the newest <=100 filings for that type, so
  poll 8-K/4 every few minutes during US hours or you miss filings;
* `type=` is a prefix match on EDGAR's side (type=4 also returns 424B*
  prospectuses), so we filter exactly (form or form/A) here.
CIK -> ticker mapping (company_tickers.json) is Phase 2; `symbols` stays empty
and `raw.cik` is kept for that join.
"""

from __future__ import annotations

import calendar
import logging
import re
from datetime import UTC, datetime

import httpx

from sova.ingestion.news._common import clean_text, clean_title, clean_url, http_get, is_newer
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

EDGAR_CURRENT_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
DEFAULT_FORMS = ("8-K", "4", "13F-HR", "10-K", "10-Q", "SC 13D", "S-1")

_CIK_TITLE_RE = re.compile(r"\((\d{10})\)")
_CIK_PATH_RE = re.compile(r"/edgar/data/(\d+)/")
_ACCESSION_RE = re.compile(r"accession-number=([\d-]+)")
_ROLE_RE = re.compile(r"\((Filer|Reporting|Issuer|Subject|Filed by)\)", re.IGNORECASE)


class EDGARFilingsSource(NewsSource):
    kind = "edgar"

    def __init__(
        self,
        form: str,
        user_agent: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        count: int = 100,
    ):
        self.form = form
        self.name = f"edgar.{form}"
        self._headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=5)
        self._count = max(1, min(count, 100))

    def _feed(self, count: int):
        import feedparser

        params = {"action": "getcurrent", "type": self.form, "count": count, "output": "atom"}
        response = http_get(
            self._client,
            EDGAR_CURRENT_URL,
            name=self.name,
            budget=self._budget,
            params=params,
            headers=self._headers,
        )
        feed = feedparser.parse(response.content)
        if getattr(feed, "bozo", 0) and not feed.entries:
            raise SourceUnavailable(f"{self.name}: unparseable Atom feed")
        return feed

    def _form_of(self, entry) -> str:
        term = next((t.get("term") for t in entry.get("tags", []) if t.get("term")), None)
        candidate = term or (entry.get("title") or "").split(" - ", 1)[0]
        return clean_text(candidate, 40) or ""

    def _matches(self, form: str) -> bool:
        return form == self.form or form.startswith(self.form + "/")

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        feed = self._feed(min(self._count, max(limit, 10)))
        items: list[NewsItem] = []
        for entry in feed.entries:
            form = self._form_of(entry)
            if not self._matches(form):
                continue
            published = _entry_time(entry)
            if not is_newer(published, since):
                continue
            title = clean_title(entry.get("title"))
            link = clean_url(entry.get("link"))
            entry_id = clean_text(entry.get("id"), 500) or link
            cik = _first(_CIK_TITLE_RE, title) or _first(_CIK_PATH_RE, link or "")
            items.append(
                NewsItem(
                    title=title,
                    url=link,
                    published_at=published,
                    text=clean_text(entry.get("summary")),
                    external_id=entry_id,
                    symbols=[],
                    raw={
                        "form": form,
                        "cik": cik,
                        "accession": _first(_ACCESSION_RE, entry_id or ""),
                        "role": _first(_ROLE_RE, title),
                    },
                )
            )
            if len(items) >= limit:
                break
        return items

    def check(self) -> SourceCheck:
        try:
            feed = self._feed(10)
            return SourceCheck(self.name, True, f"{len(feed.entries)} recent filings")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def _entry_time(entry) -> datetime | None:
    for key in ("updated_parsed", "published_parsed"):
        struct = entry.get(key)
        if struct:
            return datetime.fromtimestamp(calendar.timegm(struct), tz=UTC)
    return None


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text or "")
    return match.group(1) if match else None


def build_all(settings, session=None) -> list[NewsSource]:
    return [EDGARFilingsSource(form, settings.edgar_user_agent) for form in DEFAULT_FORMS]
