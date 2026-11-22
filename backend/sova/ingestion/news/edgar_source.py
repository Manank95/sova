"""SEC EDGAR "latest filings" Atom adapter (no key).

One instance per form type (name 'edgar.8-K', 'edgar.4', ...) so budgets and
schedules are per form. SEC etiquette (feed verified live 2026-09-05, again 2026-11-22):
* a descriptive User-Agent with contact info is mandatory (403 without it) —
  taken from settings.edgar_user_agent;
* the fair-access limit is 10 requests/second across ALL of sec.gov, so requests are
  sequential, pages are paced and per-form budgets stay small;
* the feed is a rolling window of the newest filings for that type, 100 per page
  (`start=` pages back about two business days). At peak a page of Form 4 entries covers
  fifteen minutes, so one page every two hours misses most of them: up to `max_pages`
  pages are walked, back to `WALK_OVERLAP_H` hours before this form's last successful
  ingest (`sources.config.last_fetch_at`, read when the sources are built) or to the
  job's `since`, whichever is later. A page that fails after the first one ends the walk
  and the pages already read are used (`last_stats['partial']`); the overlap lets the
  next pass read what that pass could not;
* `type=` is a prefix match on EDGAR's side (type=4 also returns 424B*
  prospectuses), so we filter exactly (form or form/A) here;
* Schedule 13D is filed as form type 'SCHEDULE 13D' (the old 'SC 13D' returns an empty
  feed: Sova stored no 13D between 2026-09-05 and 2026-11-21).

What is emitted (B58, 2026-11-22). One item per FILING, not per feed entry: a Form 4 has a
(Reporting) and an (Issuer) entry with the same accession number, a Schedule 13D a
(Filed by) and a (Subject) entry; the company the filing is about is the issuer / subject /
filer. Its CIK is mapped to tickers with the SEC's company_tickers.json
(`edgar_reference.TickerDirectory`), `symbols` is filled, 8-K item codes are read from the
entry summary, and the title says what the filing is:
"8-K (5.02 officer/director change) - NVIDIA CORP (NVDA)".

Which filings are kept (`SOVA_EDGAR_KEEP`):
* `tracked_plus_critical` (default) — every filing of a company whose ticker Sova tracks
  (active instruments + seed universes), plus 8-Ks of any company with a ticker that carry
  an item in `SOVA_EDGAR_ANY_COMPANY_8K_ITEMS` (bankruptcy, delisting notice, non-reliance
  on financials, ...);
* `tracked_only` — the first half only;
* `all` — every filing, as before 2026-11-22 (still labelled and ticker-mapped).
On the 18,378 rows stored 2026-09-05..2026-11-21 the default keeps 3.2 %; no dropped row
was ever triaged at 0.5 or above. Feed text is UNTRUSTED: cleaned, capped, never interpreted.

Identity. The service's document hash is URL + title, and the title here is composed, so a
filing is identified by its accession number instead: `build_all` reads the accession ids
stored in the last few days (`stored.stored_external_ids`) and a filing already stored —
under this title or the pre-B58 one — is not emitted again.
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx

from sova.ingestion.news._common import clean_text, clean_title, clean_url, http_get, is_newer
from sova.ingestion.news.edgar_reference import (
    CRITICAL_8K_ITEMS,
    EIGHT_K_ITEMS,
    FORM_LABELS,
    CompanyTickers,
    TickerDirectory,
    base_form,
    event_type_hint,
    parse_8k_items,
    parse_item_codes,
    tickers_cache_path,
    title_items,
    tracked_symbols,
)
from sova.ingestion.news.stored import last_fetch_times, stored_external_ids
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

EDGAR_CURRENT_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
DEFAULT_FORMS = ("8-K", "4", "13F-HR", "10-K", "10-Q", "SCHEDULE 13D", "S-1")
PAGE_SIZE = 100
DEFAULT_MAX_PAGES = 4  # inside the per-form budget of 5 requests a minute
PAGE_PAUSE_S = 0.25
# The walk goes back this far before the form's last successful ingest: three two-hour
# passes, so one partial or failed pass is re-read by the next ones.
WALK_OVERLAP_H = 6.0

KEEP_TRACKED_PLUS_CRITICAL = "tracked_plus_critical"
KEEP_TRACKED_ONLY = "tracked_only"
KEEP_ALL = "all"
KEEP_RULES = (KEEP_TRACKED_PLUS_CRITICAL, KEEP_TRACKED_ONLY, KEEP_ALL)

_CIK_TITLE_RE = re.compile(r"\((\d{10})\)")
_CIK_PATH_RE = re.compile(r"/edgar/data/(\d+)/")
_ACCESSION_RE = re.compile(r"accession-number=([\d-]+)")
_ROLE_RE = re.compile(r"\((Filer|Reporting|Issuer|Subject|Filed by)\)", re.IGNORECASE)
_NAME_TAIL_RE = re.compile(r"\s*\(\d{10}\)\s*(\([^)]*\))?\s*$")
_FILED_RE = re.compile(r"\bFiled:\s*(\d{4}-\d{2}-\d{2})")
# EDGAR appends the state of incorporation to some conformed names ("BANK OF AMERICA CORP
# /DE/", "/MD/", "/NEW/"). It is not part of the name, and the entity linker reads an
# upper-case "DE" or "MA" as a ticker (Deere, Mastercard): 199 stored rows linked that way.
_STATE_SUFFIX_RE = re.compile(r"\s*[/\\][A-Za-z]{2,4}[/\\]?\s*$")

# The entry that names the company a filing is ABOUT, by form; others name who filed it.
_SUBJECT_ROLE = {"4": "issuer", "SCHEDULE 13D": "subject"}
_REPORTER_NOTE = {"4": "reported by", "SCHEDULE 13D": "filed by"}


@dataclass
class _Entry:
    form: str
    company: str
    cik: str | None
    role: str | None
    accession: str | None
    link: str | None
    entry_id: str | None
    published: datetime | None
    summary: str | None


class EDGARFilingsSource(NewsSource):
    kind = "edgar"

    def __init__(
        self,
        form: str,
        user_agent: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        count: int = PAGE_SIZE,
        *,
        keep: str = KEEP_ALL,
        tracked: frozenset[str] | set[str] = frozenset(),
        any_company_items: frozenset[str] | set[str] = frozenset(CRITICAL_8K_ITEMS),
        tickers: TickerDirectory | CompanyTickers | None = None,
        max_pages: int = 1,
        pause_s: float = PAGE_PAUSE_S,
        sleep=time.sleep,
        known_ids: frozenset[str] | set[str] = frozenset(),
        resume_from: datetime | None = None,
    ):
        """Constructed directly, the source keeps everything (`keep='all'`) and reads one
        page; `build_all` wires the configured rule, the tracked tickers, the shared ticker
        file and the page walk."""
        if keep not in KEEP_RULES:
            raise ValueError(f"edgar keep rule must be one of {KEEP_RULES}, got {keep!r}")
        self.form = form
        self.name = f"edgar.{form}"
        self._headers = {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=5)
        self._count = max(1, min(count, PAGE_SIZE))
        self._keep = keep
        self._tracked = frozenset(s.upper() for s in tracked)
        self._any_items = frozenset(any_company_items)
        self._tickers = tickers
        self._max_pages = max(1, int(max_pages))
        self._pause_s = pause_s
        self._sleep = sleep
        self._known_ids = frozenset(known_ids)
        self._resume_from = resume_from
        # What the last fetch did, for the worker summary and `sova` dry runs.
        self.last_stats: dict[str, int] = {}
        self.last_dropped: list[str] = []

    # ------------------------------------------------------------------ feed
    def _feed(self, count: int, start: int = 0):
        import feedparser

        params = {"action": "getcurrent", "type": self.form, "count": count, "output": "atom"}
        if start:
            params["start"] = start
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

    def _parse(self, entry) -> _Entry | None:
        form = self._form_of(entry)
        if not self._matches(form):
            return None
        title = clean_title(entry.get("title"))
        link = clean_url(entry.get("link"))
        entry_id = clean_text(entry.get("id"), 500) or link
        name = title.split(" - ", 1)[1] if " - " in title else title
        role = _first(_ROLE_RE, title)
        return _Entry(
            form=form,
            company=_STATE_SUFFIX_RE.sub("", _NAME_TAIL_RE.sub("", name)).strip()[:200],
            cik=_first(_CIK_TITLE_RE, title) or _first(_CIK_PATH_RE, link or ""),
            role=role,
            accession=_first(_ACCESSION_RE, entry_id or ""),
            link=link,
            entry_id=entry_id,
            published=_entry_time(entry),
            summary=clean_text(entry.get("summary")),
        )

    def _walk(self, since: datetime | None) -> tuple[list[_Entry], int, bool]:
        """(entries, pages read, partial). Up to `max_pages` pages, newest first. The walk
        ends at a short page, at the `since` cut-off, at `resume_from` (the overlap before
        the last successful ingest), or when the per-form request budget has no call left.
        A page after the first that cannot be read (SEC read timeouts are common) also ends
        it: the pages already read are used and the walk is reported as partial. Only a
        failure of the FIRST page fails the source."""
        entries: list[_Entry] = []
        stops = [t for t in (since, self._resume_from) if t is not None]
        stop_at = max(stops) if stops else None
        pages = 0
        partial = False
        for page in range(self._max_pages):
            if page:
                if not self._budget.available():
                    log.info("%s: request budget spent after %d pages", self.name, pages)
                    partial = True
                    break
                self._sleep(self._pause_s)
            try:
                feed = self._feed(self._count, start=page * self._count)
            except SourceUnavailable as exc:
                if not page:
                    raise
                log.warning(
                    "%s: page %d failed (%s); using %d pages", self.name, page + 1, exc, pages
                )
                partial = True
                break
            pages += 1
            times = [t for t in (_entry_time(e) for e in feed.entries) if t is not None]
            entries.extend(e for e in (self._parse(raw) for raw in feed.entries) if e is not None)
            if len(feed.entries) < self._count or not times:
                break
            if stop_at is not None and min(times) <= stop_at:
                break
        return entries, pages, partial

    # ---------------------------------------------------------------- filings
    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        entries, pages, partial = self._walk(since)
        groups: dict[str, list[_Entry]] = {}
        for index, entry in enumerate(entries):
            groups.setdefault(entry.accession or f"entry-{index}", []).append(entry)
        tickers = self._ticker_map() if (self._tickers is not None and groups) else None

        items: list[NewsItem] = []
        dropped: list[str] = []
        already = 0
        for group in groups.values():
            if any(e.entry_id in self._known_ids for e in group if e.entry_id):
                already += 1  # stored on an earlier pass (possibly under its pre-B58 title)
                continue
            item, reason = self._filing(group, tickers)
            if not is_newer(item.published_at, since):
                continue
            if reason is None:
                dropped.append(item.title)
                continue
            item.raw["keep_reason"] = reason
            items.append(item)
        self.last_stats = {
            "pages": pages,
            "partial": int(partial),
            "entries": len(entries),
            "filings": len(groups),
            "already_stored": already,
            "kept": len(items),
            "dropped": len(dropped),
        }
        self.last_dropped = dropped
        log.info("%s: %s (rule %s)", self.name, self.last_stats, self._keep)
        return items[:limit]

    def _ticker_map(self) -> CompanyTickers | None:
        source = self._tickers
        if not isinstance(source, TickerDirectory):
            return source
        try:
            return source.get()
        except SourceUnavailable as exc:
            if self._keep != KEEP_ALL:
                raise  # the rule cannot be applied without tickers: fail visibly
            log.warning("%s: no ticker file (%s); filings kept without symbols", self.name, exc)
            return None

    def _subject(self, group: list[_Entry], base: str, tickers: CompanyTickers | None):
        """The entry naming the company the filing is about. Form 4 / Schedule 13D: the
        (Issuer) / (Subject) entry, never the reporting owner or the filer. Other forms: a
        filing can list co-registrants under one accession number (an unlisted subsidiary
        next to its listed parent), so among the (Filer) entries a tracked company wins,
        then one with a ticker, then the first."""
        role = _SUBJECT_ROLE.get(base)
        if role is not None:
            return next((e for e in group if (e.role or "").lower() == role), None)
        filers = [e for e in group if (e.role or "filer").lower() == "filer"] or group
        if tickers is not None and len(filers) > 1:
            listed = [(e, tickers.tickers(e.cik)) for e in filers]
            for entry, symbols in listed:
                if any(t in self._tracked for t in symbols):
                    return entry
            for entry, symbols in listed:
                if symbols:
                    return entry
        return filers[0]

    def _filing(
        self, group: list[_Entry], tickers: CompanyTickers | None
    ) -> tuple[NewsItem, str | None]:
        """One filing (all feed entries of an accession number) -> (item, keep reason).
        The reason is None when the configured rule drops the filing."""
        first = group[0]
        base = base_form(first.form)
        subject = self._subject(group, base, tickers)
        about = subject or first
        others = [e.company for e in group if e is not about and e.company != about.company]
        others = [name for name in others if name]
        symbols_all = tickers.tickers(about.cik) if (tickers and subject is not None) else []
        tracked_hits = [t for t in symbols_all if t in self._tracked]
        symbols = tracked_hits or symbols_all[:1]
        summaries = " ".join(e.summary for e in group if e.summary)
        items = parse_8k_items(summaries) if base == "8-K" else []

        label = title_items(items) if items else FORM_LABELS.get(base)
        title = f"Form {first.form}" if base == "4" else first.form
        if label:
            title += f" ({label})"
        title += f" - {about.company or 'unknown filer'}"
        if symbols:
            title += f" ({symbols[0]})"

        published = max((e.published for e in group if e.published), default=None)
        raw = {
            "form": first.form,
            "cik": about.cik,
            "accession": first.accession,
            "role": about.role,
            "company": about.company,
            "tickers": symbols_all,
            "tracked": bool(tracked_hits),
            "items": items,
            "item_labels": {c: EIGHT_K_ITEMS[c][1] for c in items if c in EIGHT_K_ITEMS},
        }
        if others and subject is not None:
            # co-registrants of an 8-K / 10-Q, reporting owners of a Form 4, filers of a 13D
            key = "reported_by" if base in _SUBJECT_ROLE else "co_registrants"
            raw[key] = list(dict.fromkeys(others))[:10]
        if hint := event_type_hint(first.form, items):
            raw["event_type_hint"] = hint
        item = NewsItem(
            title=clean_title(title),
            url=about.link,
            published_at=published,
            text=self._text(first.form, about, symbols, bool(tracked_hits), items, others),
            external_id=about.entry_id,
            symbols=symbols,
            raw=raw,
        )
        return item, self._keep_reason(base, symbols_all, tracked_hits, items)

    def _keep_reason(
        self, base: str, symbols_all: list[str], tracked_hits: list[str], items: list[str]
    ) -> str | None:
        if self._keep == KEEP_ALL:
            return "all"
        if tracked_hits:
            return "tracked"
        if (
            self._keep == KEEP_TRACKED_PLUS_CRITICAL
            and base == "8-K"
            and symbols_all
            and self._any_items.intersection(items)
        ):
            return "critical_8k"
        return None

    def _text(
        self,
        form: str,
        about: _Entry,
        symbols: list[str],
        tracked: bool,
        items: list[str],
        others: list[str],
    ) -> str:
        """Plain-language summary: triage reads the first 400 characters, the embedding the
        first 1,500, so the facts come before the accession number."""
        base = base_form(form)
        who = about.company or "Unknown filer"
        if symbols:
            who += f" ({symbols[0]}{', tracked by Sova' if tracked else ''})"
        filed = _first(_FILED_RE, about.summary or "")
        shown = f"Form {form}" if base == "4" else form
        parts = [f"{who}: SEC {shown} ({FORM_LABELS.get(base, 'filing')})"]
        if filed:
            parts[0] += f" filed {filed}"
        if items:
            listed = "; ".join(
                f"{c} {EIGHT_K_ITEMS[c][1]}" if c in EIGHT_K_ITEMS else c for c in items
            )
            parts.append(f"Items: {listed}")
        if others:
            note = _REPORTER_NOTE.get(base, "co-registrants")
            parts.append(f"{note}: {', '.join(list(dict.fromkeys(others))[:5])}")
        if base == "13F-HR":
            parts.append("the filer is the institution reporting its holdings, not a holding")
        if about.accession:
            parts.append(f"accession {about.accession}")
        return clean_text(". ".join(parts)) or ""

    def check(self) -> SourceCheck:
        try:
            feed = self._feed(10)
            detail = f"{len(feed.entries)} recent filings"
            if isinstance(self._tickers, TickerDirectory) and self._keep != KEEP_ALL:
                detail += f"; {self._tickers.describe()}"
            return SourceCheck(self.name, True, detail)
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


def configured_forms(settings) -> tuple[str, ...]:
    raw = getattr(settings, "edgar_forms", "") or ""
    forms = tuple(dict.fromkeys(f.strip() for f in raw.split(",") if f.strip()))
    return forms or DEFAULT_FORMS


def build_all(settings, session=None) -> list[NewsSource]:
    keep = (getattr(settings, "edgar_keep", "") or KEEP_TRACKED_PLUS_CRITICAL).strip().lower()
    if keep not in KEEP_RULES:
        log.warning("SOVA_EDGAR_KEEP=%r is not one of %s; using the default", keep, KEEP_RULES)
        keep = KEEP_TRACKED_PLUS_CRITICAL
    any_items = parse_item_codes(
        getattr(settings, "edgar_any_company_8k_items", None) or CRITICAL_8K_ITEMS
    )
    universes = [u for u in (getattr(settings, "edgar_universes", "") or "").split(",") if u]
    tracked = tracked_symbols(session, universes or None) if keep != KEEP_ALL else frozenset()
    directory = TickerDirectory(settings.edgar_user_agent, tickers_cache_path(settings))
    max_pages = int(getattr(settings, "edgar_max_pages", DEFAULT_MAX_PAGES) or 1)
    # Read once, before any request: what is stored and when each form last succeeded.
    known = stored_external_ids(session, "edgar")
    fetched = last_fetch_times(session, "edgar")
    overlap = timedelta(hours=WALK_OVERLAP_H)
    return [
        EDGARFilingsSource(
            form,
            settings.edgar_user_agent,
            keep=keep,
            tracked=tracked,
            any_company_items=any_items,
            tickers=directory,
            max_pages=max_pages,
            known_ids=known,
            resume_from=fetched[f"edgar.{form}"] - overlap if f"edgar.{form}" in fetched else None,
        )
        for form in configured_forms(settings)
    ]
