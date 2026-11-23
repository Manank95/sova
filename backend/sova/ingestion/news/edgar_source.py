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

Per-company path (B63, 2026-11-23): `EDGARCompanyFilingsSource`, source `edgar.companies`.
At peak the Form 4 feed turns over faster than a two-hour poll can walk it, and over four
weeks the feeds had stored 58 of 123 Form 4s, 20 of 28 8-Ks and 7 of 13 10-Qs of 25 sampled
tracked companies. `https://data.sec.gov/submissions/CIK##########.json` lists every recent
filing of one company, so each pass reads the record of up to `SOVA_EDGAR_COMPANY_MAX_PER_POLL`
tracked companies (the ones read longest ago first) and emits the forms in
`SOVA_EDGAR_COMPANY_FORMS` that are not stored yet, under the same accession identity, URL
and title as the feed path. The 13F-HR and S-1 feeds are no longer read by default (0 of
4,076 rows ever reached importance 0.6); naming them in `SOVA_EDGAR_FORMS` reads them again.
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx

from sova.ingestion.news._common import (
    clean_text,
    clean_title,
    clean_url,
    http_get,
    is_newer,
    parse_utc,
)
from sova.ingestion.news.edgar_reference import (
    CRITICAL_8K_ITEMS,
    EIGHT_K_ITEMS,
    FORM_LABELS,
    CompanyRotation,
    CompanyTickers,
    TickerDirectory,
    base_form,
    event_type_hint,
    parse_8k_items,
    parse_item_codes,
    rotation_path,
    tickers_cache_path,
    title_items,
    tracked_symbols,
)
from sova.ingestion.news.stored import LOOKBACK_DAYS, last_fetch_times, stored_external_ids
from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

EDGAR_CURRENT_URL = "https://www.sec.gov/cgi-bin/browse-edgar"
DEFAULT_FORMS = ("8-K", "4", "10-K", "10-Q", "SCHEDULE 13D")
PAGE_SIZE = 100
DEFAULT_MAX_PAGES = 4  # inside the per-form budget of 5 requests a minute
PAGE_PAUSE_S = 0.25
# The walk goes back this far before the form's last successful ingest: three two-hour
# passes, so one partial or failed pass is re-read by the next ones.
WALK_OVERLAP_H = 6.0

# ---- per-company path (data.sec.gov/submissions), B63
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
ARCHIVES_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{name}"
ENTRY_ID_PREFIX = "urn:tag:sec.gov,2008:accession-number="  # the feed's Atom entry id
DEFAULT_COMPANY_FORMS = ("4", "8-K", "10-K", "10-Q", "SCHEDULE 13D", "SCHEDULE 13G")
DEFAULT_COMPANY_MAX_PER_POLL = 80
COMPANY_PAUSE_S = 0.3  # between requests: at most ~3 a second, SEC's limit is 10
COMPANY_BUDGET_PER_MIN = 240  # a hard stop well under the SEC limit if the pause is bypassed
# A filing older than this is not emitted: the stored-id snapshot (`stored.LOOKBACK_DAYS`)
# would no longer show that it is already in the store.
COMPANY_MAX_AGE_DAYS = LOOKBACK_DAYS - 1
MAX_ROWS_PER_COMPANY = 5000  # newest first; JPMorgan lists ~100 filings a day
MAX_SUBMISSIONS_BYTES = 40_000_000  # the largest record seen is 4.6 MB
MAX_OWNERSHIP_BYTES = 2_000_000
MAX_OWNER_CHECKS = 25  # ownership documents read per pass (see `_ownership`)
MAX_CONSECUTIVE_FAILURES = 3
MAX_OWNER_CHECK_FAILURES = 2  # in a row: www.sec.gov is not answering, stop asking this pass
OWNERSHIP_FORMS = frozenset({"3", "4", "5"})
STAKE_FORMS = frozenset({"SCHEDULE 13D", "SCHEDULE 13G"})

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
_ACCESSION_NUMBER_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FORM_NAME_RE = re.compile(r"^[A-Z0-9][A-Z0-9 \-]{0,30}(/A)?$")
_ITEM_IN_LIST_RE = re.compile(r"(?<![\d.])\d\.\d\d(?![\d.])")
_XML_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,120}\.xml$")
_ISSUER_CIK_RE = re.compile(r"<issuerCik>\s*(\d{1,10})\s*</issuerCik>")
_OWNER_NAME_RE = re.compile(r"<rptOwnerName>([^<]{1,300})</rptOwnerName>")

# The entry that names the company a filing is ABOUT, by form; others name who filed it.
_SUBJECT_ROLE = {"4": "issuer", "SCHEDULE 13D": "subject", "SCHEDULE 13G": "subject"}
_REPORTER_NOTE = {"4": "reported by", "SCHEDULE 13D": "filed by", "SCHEDULE 13G": "filed by"}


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
    items: list[str] | None = None  # 8-K item codes when the source lists them itself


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
        any_company_forms: frozenset[str] | set[str] = frozenset(),
        seen: dict[str, str] | None = None,
    ):
        """Constructed directly, the source keeps everything (`keep='all'`) and reads one
        page; `build_all` wires the configured rule, the tracked tickers, the shared ticker
        file and the page walk. `seen` is one map shared by every EDGAR source of a run:
        accession id -> the source that emitted it, so the feed path and the per-company
        path do not emit the same filing twice in one pass (`known_ids` was read before the
        pass). A source's own earlier items do not count: fetching twice returns the same."""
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
        self._any_forms = frozenset(f.strip().upper() for f in any_company_forms if f.strip())
        self._seen = seen if seen is not None else {}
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
            if any(self._is_stored(e.entry_id) for e in group):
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
        return self._emit(items, limit)

    def _is_stored(self, external_id: str | None) -> bool:
        if not external_id:
            return False
        if external_id in self._known_ids:
            return True
        return self._seen.get(external_id, self.name) != self.name  # emitted by another path

    def _emit(self, items: list[NewsItem], limit: int) -> list[NewsItem]:
        out = items[:limit]
        for item in out:
            if item.external_id:
                self._seen.setdefault(item.external_id, self.name)
        return out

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
        if base != "8-K":
            items = []
        elif first.items is not None:
            items = list(first.items)
        else:
            items = parse_8k_items(summaries)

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
        return item, self._keep_reason(first.form, symbols_all, tracked_hits, items)

    def _keep_reason(
        self, form: str, symbols_all: list[str], tracked_hits: list[str], items: list[str]
    ) -> str | None:
        base = base_form(form)
        if self._keep == KEEP_ALL:
            return "all"
        if tracked_hits:
            return "tracked"
        if (
            self._keep == KEEP_TRACKED_PLUS_CRITICAL
            and symbols_all
            and form.strip().upper() in self._any_forms  # exact: amendments only if listed
        ):
            return "any_company_form"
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


@dataclass
class _Pass:
    """State of one per-company pass, shared across the companies read in it."""

    checks_left: int
    now: float
    check_failures: int = 0  # consecutive ownership requests that failed
    emitted: set[str] = field(default_factory=set)  # accession numbers kept so far


class EDGARCompanyFilingsSource(EDGARFilingsSource):
    """Recent filings of the companies Sova tracks, one request per company (B63).

    `data.sec.gov/submissions/CIK##########.json` lists a company's filings newest first
    with form, accession number, acceptance time and, for an 8-K, its item codes. A pass:

    * takes the tracked tickers' CIKs from the shared ticker file and reads the record of
      at most `max_companies` of them, the ones read longest ago first (`CompanyRotation`),
      sequentially with `pause_s` between requests. The API sends no ETag or Last-Modified
      (checked 2026-11-23), so there is nothing to make conditional: the bound is the cap;
    * keeps rows whose form (or its amendment) is in `forms`, accepted after `since` and
      within `COMPANY_MAX_AGE_DAYS`, and not stored yet. Identity is the feed's: the Atom
      entry id built from the accession number, the same index URL and the same title, so
      the filing is stored once whichever path sees it first;
    * Schedule 13D / 13G: only rows with a `005-` file number. That number belongs to the
      SUBJECT company; a record also lists the schedules the company filed about others
      (BlackRock: 273 in four weeks) and those carry no file number;
    * Form 4: a record lists the forms where the company is the issuer and, for a company
      that itself reports holdings (`insiderTransactionForOwnerExists`), the ones it filed
      as an owner of another issuer. For those companies only, the filing's ownership XML
      is read (one request, at most `MAX_OWNER_CHECKS` a pass) and the filing is kept when
      its `issuerCik` is the company; the XML also names the reporting owner. A filing
      about another issuer is remembered in the rotation state and not asked about again;
      one whose XML cannot be read is not emitted and is looked up again on the company's
      next turn, and two failed look-ups in a row end the look-ups of that pass.

    One company's failure is skipped; `MAX_CONSECUTIVE_FAILURES` in a row end the pass, and
    a pass in which no record could be read fails the source. Everything read is UNTRUSTED:
    forms, names and file names are matched against strict patterns, cleaned and capped, the
    XML is searched with two patterns and never parsed, request hosts are fixed."""

    def __init__(
        self,
        user_agent: str,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        *,
        forms: tuple[str, ...] | list[str] = DEFAULT_COMPANY_FORMS,
        tracked: frozenset[str] | set[str] = frozenset(),
        tickers: TickerDirectory | CompanyTickers | None = None,
        max_companies: int = DEFAULT_COMPANY_MAX_PER_POLL,
        rotation: CompanyRotation | None = None,
        pause_s: float = COMPANY_PAUSE_S,
        sleep=time.sleep,
        known_ids: frozenset[str] | set[str] = frozenset(),
        seen: dict[str, str] | None = None,
        clock=time.time,
    ):
        super().__init__(
            "companies",
            user_agent,
            client=client,
            budget=budget or RateBudget("edgar.companies", per_minute=COMPANY_BUDGET_PER_MIN),
            keep=KEEP_TRACKED_ONLY,
            tracked=tracked,
            tickers=tickers,
            pause_s=pause_s,
            sleep=sleep,
            known_ids=known_ids,
            seen=seen,
        )
        self._forms = frozenset(f.strip().upper() for f in forms if f.strip())
        self._max_companies = max(1, int(max_companies))
        self._rotation = rotation or CompanyRotation()
        self._clock = clock
        self._requests = 0

    # ------------------------------------------------------------- requests
    def _get(self, url: str, timeout: float = 30.0) -> httpx.Response:
        if self._requests:
            self._sleep(self._pause_s)
        self._requests += 1
        return http_get(
            self._client,
            url,
            name=self.name,
            budget=self._budget,
            headers=self._headers,
            timeout=timeout,
        )

    def _record(self, cik: int) -> dict:
        response = self._get(SUBMISSIONS_URL.format(cik=cik))
        if len(response.content) > MAX_SUBMISSIONS_BYTES:
            raise SourceUnavailable(f"{self.name}: CIK {cik}: record too large")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SourceUnavailable(f"{self.name}: CIK {cik}: non-JSON response") from exc
        recent = (payload.get("filings") or {}).get("recent") if isinstance(payload, dict) else None
        if not isinstance(recent, dict) or not isinstance(recent.get("accessionNumber"), list):
            raise SourceUnavailable(f"{self.name}: CIK {cik}: unexpected shape")
        return payload

    def _ownership(self, cik: int, accession: str, document: str) -> tuple[int | None, list[str]]:
        """(issuer CIK, reporting owners) of a Form 3/4/5, from its ownership XML; (None, [])
        when the document names no issuer or is not an XML file. A request that fails raises
        SourceUnavailable. `document` is the record's `primaryDocument`, usually
        'xslF345X06/form4.xml' (the rendered view); the raw file sits one level up."""
        name = str(document or "").rsplit("/", 1)[-1]
        if not _XML_NAME_RE.match(name):
            return None, []
        url = ARCHIVES_URL.format(cik=cik, folder=accession.replace("-", ""), name=name)
        try:
            response = self._get(url)
        except BudgetExhausted as exc:
            raise SourceUnavailable(f"{self.name}: {exc}") from exc
        if len(response.content) > MAX_OWNERSHIP_BYTES:
            return None, []
        text = response.text
        issuer = _first(_ISSUER_CIK_RE, text)
        owners = [clean_text(n, 100) for n in _OWNER_NAME_RE.findall(text)[:5]]
        return (int(issuer) if issuer else None), [n for n in owners if n]

    # --------------------------------------------------------------- filings
    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        self._requests = 0
        tickers = self._ticker_map()
        if tickers is None:
            raise SourceUnavailable(f"{self.name}: no CIK -> ticker file")
        ciks = tickers.ciks_for(self._tracked)
        now = self._clock()
        floor = datetime.fromtimestamp(now, tz=UTC) - timedelta(days=COMPANY_MAX_AGE_DAYS)
        cutoff = max(since, floor) if since is not None else floor
        stats = dict.fromkeys(
            ("read", "failed", "partial", "filings", "already_stored", "listed_twice")
            + ("filer_side", "owner_side", "deferred", "unverified"),
            0,
        )
        stats["companies"] = len(ciks)
        items: list[NewsItem] = []
        attempted: list[int] = []
        streak = 0
        run = _Pass(checks_left=MAX_OWNER_CHECKS, now=now)
        last_error: Exception | None = None
        for cik in self._rotation.due(ciks, self._max_companies):
            try:
                payload = self._record(cik)
            except BudgetExhausted as exc:
                log.info("%s: request budget spent after %d companies", self.name, stats["read"])
                stats["partial"], last_error = 1, exc
                break
            except SourceUnavailable as exc:
                attempted.append(cik)
                stats["failed"] += 1
                streak += 1
                last_error = exc
                log.warning("%s: CIK %d not read (%s)", self.name, cik, exc)
                if streak >= MAX_CONSECUTIVE_FAILURES:
                    stats["partial"] = 1
                    break
                continue
            attempted.append(cik)
            streak = 0
            stats["read"] += 1
            items.extend(self._company_items(cik, payload, tickers, cutoff, stats, run))
        # Before anything is raised: companies that fail every time must still take their
        # turn at the back, or the same few would be retried first on every pass.
        self._rotation.mark(attempted, now, keep=ciks)
        if attempted and not stats["read"]:
            raise SourceUnavailable(f"{self.name}: no company record could be read: {last_error}")
        items.sort(key=lambda i: i.published_at or datetime.min.replace(tzinfo=UTC))
        stats["kept"] = len(items)
        stats["requests"] = self._requests
        self.last_stats = stats
        self.last_dropped = []
        log.info("%s: %s", self.name, stats)
        # Oldest first: what does not fit `limit` is the newest and is read again next time.
        return self._emit(items, limit)

    def _company_items(
        self,
        cik: int,
        payload: dict,
        tickers: CompanyTickers,
        cutoff: datetime,
        stats: dict[str, int],
        run: _Pass,
    ) -> list[NewsItem]:
        recent = payload["filings"]["recent"]
        company = clean_text(payload.get("name"), 200) or ""
        company = _STATE_SUFFIX_RE.sub("", company).strip()
        files_as_owner = bool(payload.get("insiderTransactionForOwnerExists"))
        cik10 = f"{cik:010d}"

        def column(key: str) -> list:
            values = recent.get(key)
            return values if isinstance(values, list) else []

        accessions, forms = column("accessionNumber"), column("form")
        accepted, filed = column("acceptanceDateTime"), column("filingDate")
        file_numbers, item_lists = column("fileNumber"), column("items")
        documents = column("primaryDocument")

        def cell(values: list, index: int) -> str:
            return str(values[index] or "") if index < len(values) else ""

        out: list[NewsItem] = []
        for index in range(min(len(accessions), len(forms), MAX_ROWS_PER_COMPANY)):
            form = str(forms[index] or "").strip().upper()
            base = base_form(form)
            accession = str(accessions[index] or "")
            if (
                base not in self._forms
                or not _FORM_NAME_RE.match(form)
                or not _ACCESSION_NUMBER_RE.match(accession)
            ):
                continue
            day = cell(filed, index)
            day = day if _DATE_RE.match(day) else ""
            published = parse_utc(cell(accepted, index)) or parse_utc(day)
            if published is None or published <= cutoff:
                continue
            stats["filings"] += 1
            entry_id = ENTRY_ID_PREFIX + accession
            if self._is_stored(entry_id):
                stats["already_stored"] += 1
                continue
            if accession in run.emitted:
                # An 8-K or 10-Q with two tracked co-registrants is in both records, under
                # two URLs and titles: the first company read keeps it.
                stats["listed_twice"] += 1
                continue
            role = "Filer"
            reporters: list[str] = []
            if base in STAKE_FORMS:
                if not cell(file_numbers, index).startswith("005-"):
                    stats["filer_side"] += 1  # the company filed it about another company
                    continue
                role = "Subject"
            elif base in OWNERSHIP_FORMS:
                role = "Issuer"
                if files_as_owner:
                    if self._rotation.is_rejected(accession):
                        stats["owner_side"] += 1  # found on an earlier pass, not asked again
                        continue
                    if run.checks_left <= 0 or run.check_failures >= MAX_OWNER_CHECK_FAILURES:
                        stats["deferred"] += 1  # read again on this company's next turn
                        continue
                    run.checks_left -= 1
                    try:
                        issuer, reporters = self._ownership(cik, accession, cell(documents, index))
                    except SourceUnavailable as exc:
                        log.info("%s: ownership document of %s: %s", self.name, accession, exc)
                        run.check_failures += 1
                        issuer = None
                    else:
                        run.check_failures = 0
                    if issuer is None:
                        # Not emitted as the company's insider transaction on a guess; it
                        # is looked up again while it is inside the window.
                        stats["unverified"] += 1
                        stats["deferred"] += 1
                        continue
                    if issuer != cik:
                        stats["owner_side"] += 1  # the company's own trade in another issuer
                        self._rotation.reject(accession, run.now)
                        continue
            link = ARCHIVES_URL.format(
                cik=cik, folder=accession.replace("-", ""), name=f"{accession}-index.htm"
            )
            about = _Entry(
                form=form,
                company=company,
                cik=cik10,
                role=role,
                accession=accession,
                link=link,
                entry_id=entry_id,
                published=published,
                summary=f"Filed: {day}" if day else None,
                items=list(dict.fromkeys(_ITEM_IN_LIST_RE.findall(cell(item_lists, index)))),
            )
            group = [about] + [
                _Entry(form, name, None, "Reporting", accession, None, None, None, None)
                for name in reporters
            ]
            item, reason = self._filing(group, tickers)
            if reason is None:  # the ticker left the tracked set between the two look-ups
                continue
            item.raw["keep_reason"] = reason
            item.raw["via"] = "submissions"
            run.emitted.add(accession)
            out.append(item)
        return out

    def check(self) -> SourceCheck:
        try:
            tickers = self._ticker_map()
            ciks = tickers.ciks_for(self._tracked) if tickers is not None else []
            if not ciks:
                return SourceCheck(self.name, True, "no tracked company has an SEC ticker")
            self._requests = 0
            payload = self._record(self._rotation.due(ciks, 1)[0])
            rows = len(payload["filings"]["recent"]["accessionNumber"])
            per_pass = min(len(ciks), self._max_companies)
            return SourceCheck(
                self.name,
                True,
                f"{len(ciks)} tracked companies, {per_pass} read per pass; "
                f"sample record lists {rows} filings",
            )
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def _csv(value: str | None) -> tuple[str, ...]:
    return tuple(dict.fromkeys(f.strip() for f in (value or "").split(",") if f.strip()))


def configured_forms(settings) -> tuple[str, ...]:
    return _csv(getattr(settings, "edgar_forms", "")) or DEFAULT_FORMS


def build_all(settings, session=None) -> list[NewsSource]:
    keep = (getattr(settings, "edgar_keep", "") or KEEP_TRACKED_PLUS_CRITICAL).strip().lower()
    if keep not in KEEP_RULES:
        log.warning("SOVA_EDGAR_KEEP=%r is not one of %s; using the default", keep, KEEP_RULES)
        keep = KEEP_TRACKED_PLUS_CRITICAL
    any_items = parse_item_codes(
        getattr(settings, "edgar_any_company_8k_items", None) or CRITICAL_8K_ITEMS
    )
    any_forms = frozenset(_csv(getattr(settings, "edgar_any_company_forms", "")))
    universes = [u for u in (getattr(settings, "edgar_universes", "") or "").split(",") if u]
    per_poll = int(getattr(settings, "edgar_company_max_per_poll", 0) or 0)
    tracked = (
        tracked_symbols(session, universes or None)
        if (keep != KEEP_ALL or per_poll > 0)
        else frozenset()
    )
    directory = TickerDirectory(settings.edgar_user_agent, tickers_cache_path(settings))
    max_pages = int(getattr(settings, "edgar_max_pages", DEFAULT_MAX_PAGES) or 1)
    # Read once, before any request: what is stored and when each form last succeeded.
    known = stored_external_ids(session, "edgar")
    fetched = last_fetch_times(session, "edgar")
    overlap = timedelta(hours=WALK_OVERLAP_H)
    seen: dict[str, str] = {}  # accession id -> source that emitted it in this run
    sources: list[NewsSource] = [
        EDGARFilingsSource(
            form,
            settings.edgar_user_agent,
            keep=keep,
            tracked=tracked if keep != KEEP_ALL else frozenset(),
            any_company_items=any_items,
            any_company_forms=any_forms,
            tickers=directory,
            max_pages=max_pages,
            known_ids=known,
            resume_from=fetched[f"edgar.{form}"] - overlap if f"edgar.{form}" in fetched else None,
            seen=seen,
        )
        for form in configured_forms(settings)
    ]
    if per_poll > 0:
        # After the feeds: a filing both paths see is stored with the feed's reporter names.
        sources.append(
            EDGARCompanyFilingsSource(
                settings.edgar_user_agent,
                forms=_csv(getattr(settings, "edgar_company_forms", "")) or DEFAULT_COMPANY_FORMS,
                tracked=tracked,
                tickers=directory,
                max_companies=per_poll,
                rotation=CompanyRotation(rotation_path(settings)),
                known_ids=known,
                seen=seen,
            )
        )
    return sources
