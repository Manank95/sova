"""GDELT 2.0 Events adapter (no key).

GDELT publishes a new 15-minute slice of the global Events table every quarter
hour; `lastupdate.txt` lists the three current files (export, mentions, gkg).
We take the *.export.CSV.zip (about 50-100 KB compressed, ~800-2500 rows per
slice) and unzip it in memory. Actor, location and headline strings are UNTRUSTED
text: cleaned and capped, never interpreted. `raw` carries goldstein/tone/lat/lon
for the map.

Verified live 2026-09-05: http://data.gdeltproject.org now 301s to https://,
so we request https directly and rewrite the http:// links in lastupdate.txt.

What is emitted (B58, 2026-11-22). The export has one row per CODED EVENT, and one news
article yields about seven of them ("Moscow fought", "Russia fought Ukraine", ...), each
with a machine-built title. Until 2026-11-22 each row was an item: 26,913 rows in eleven
weeks, 77 % under the pre-score floor, none triaged at 0.7 or above, and none ever merged
with the same story from RSS or a wire, because "Russia fought Ukraine (Kyiv, Kyyiv, Misto,
Ukraine)" neither matches nor embeds near a real headline. Now:

1. Row filter — CAMEO root class in `root_codes`, at least `min_mentions` mentions and, by
   `actors`, how many of the two actors must be a coded country ("international" = two
   different countries, the configured default). On the stored history the class and the
   actor countries separated useful rows from noise; a higher mention or source count did
   not (rows with 11+ mentions held FEWER of the high-scoring rows per row kept than rows
   with 5-10), so `min_mentions` stays at 5. Class + international keeps 3.7 % of the rows
   and 46 % of those triaged >= 0.5 (45 re-read slices, 4,308 stored rows). Those scores
   were given to the coded sentence, not to the article, so read them as a guide only.
2. One item per ARTICLE (source URL): the coded row with the most mentions represents it.
3. One item per actor pair, CAMEO root class and event day within the slice: the
   most-mentioned article is kept and carries `same_event_articles`.
4. The title is the article's own headline, read from the slice's GKG file (the
   `<PAGE_TITLE>` GDELT recorded; nothing is fetched from the article's site). Without a
   GKG headline the URL's last path segment is used when it reads as words, else the coded
   sentence. The coded sentence always stays in `text` and `raw.cameo_title`. A trailing
   site name (" - The Trussville Tribune", " | POLITICO") is cut when it matches the URL's
   host, so the same story from a wire and from GDELT can meet on one title.

Identity. The service's document hash is URL + title, and the title depends on whether the
GKG file could be read. An article is therefore identified by its URL: `build_all` reads
the GDELT URLs stored in the last few days (`stored.stored_urls`) and an article already
stored — under a headline, a URL-derived title or a pre-B58 coded sentence — is not emitted
again. Any failure of the GKG file (missing, oversized, corrupt) costs only the headlines.
"""

from __future__ import annotations

import html
import io
import logging
import re
import zipfile
from collections.abc import Iterator
from datetime import datetime
from urllib.parse import unquote, urlsplit

import httpx

from sova.ingestion.news._common import (
    clean_text,
    clean_title,
    clean_url,
    http_get,
    is_newer,
    parse_compact_utc,
    to_float,
    to_int,
)
from sova.ingestion.news.stored import stored_urls
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

LASTUPDATE_URL = "https://data.gdeltproject.org/gdeltv2/lastupdate.txt"
EXPECTED_COLUMNS = 61
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024  # a slice is single-digit MB; refuse zip bombs
MAX_GKG_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # a GKG slice is 5-40 MB uncompressed
HEADLINE_LIMIT = 300

# CAMEO root code -> Sova event taxonomy hint (consumed by the canonicalizer).
GDELT_TYPE_HINTS = {
    "05": "geopolitics.trade",
    "06": "geopolitics.trade",
    "07": "geopolitics.trade",
    "14": "policy.politics",
    "15": "geopolitics.conflict",
    "16": "geopolitics.sanctions",
    "17": "geopolitics.sanctions",
    "18": "geopolitics.conflict",
    "19": "geopolitics.conflict",
    "20": "geopolitics.conflict",
}

# CAMEO root codes 01-20, phrased so a sentence reads with or without Actor2.
CAMEO_ROOT_LABELS = {
    "01": "made a public statement",
    "02": "appealed",
    "03": "expressed intent to cooperate",
    "04": "consulted",
    "05": "engaged in diplomatic cooperation",
    "06": "engaged in material cooperation",
    "07": "provided aid",
    "08": "yielded",
    "09": "investigated",
    "10": "made demands",
    "11": "disapproved",
    "12": "rejected",
    "13": "threatened",
    "14": "protested",
    "15": "exhibited force posture",
    "16": "reduced relations",
    "17": "coerced",
    "18": "assaulted",
    "19": "fought",
    "20": "used unconventional mass violence",
}
CONFLICT_ROOT_CODES = frozenset({"14", "15", "16", "17", "18", "19", "20"})
COOPERATION_ROOT_CODES = frozenset({"05", "06"})  # trade deals, sanctions relief
CONFLICT_QUAD_CLASSES = frozenset({3, 4})  # 3 = verbal conflict, 4 = material conflict
# Every class the adapter stored before 2026-11-22 (quad class 3/4 or root 05/06).
LEGACY_ROOT_CODES = frozenset(
    {"05", "06", "09", "10", "11", "12", "13", "14", "15", "16", "17", "18", "19", "20"}
)
# Default keep set: threaten, force posture, reduce relations, coerce (sanctions, seizures),
# fight, mass violence. On 26,913 stored rows these six classes were 35 % of the rows and
# held 9 of 9 rows triaged >= 0.6, 32 of 35 >= 0.5 and 74 % of the pre-scores >= 0.3.
# Dropped: 05 diplomatic cooperation (24 % of rows, none >= 0.5), 11 disapprove, 12 reject,
# 10 demand, 14 protest (99 % under the pre-score floor), 18 assault (crime reports) and
# 06 material cooperation (7 % of rows for 3 of the 82 rows >= 0.4).
DEFAULT_ROOT_CODES = frozenset({"13", "15", "16", "17", "19", "20"})

ACTORS_ANY = "any"
ACTORS_COUNTRY = "country"  # at least one actor is a coded country
ACTORS_INTERNATIONAL = "international"  # two actors from two different countries
ACTOR_RULES = (ACTORS_ANY, ACTORS_COUNTRY, ACTORS_INTERNATIONAL)

# Column offsets in the 61-column GDELT 2.0 Events export (tab separated).
_ID, _SQLDATE, _ACTOR1, _ACTOR2 = 0, 1, 6, 16
_ACTOR1_COUNTRY, _ACTOR2_COUNTRY = 7, 17
_EVENT_CODE, _ROOT_CODE, _QUAD, _GOLDSTEIN = 26, 28, 29, 30
_MENTIONS, _SOURCES, _ARTICLES, _TONE = 31, 32, 33, 34
_GEO_NAME, _GEO_COUNTRY, _GEO_LAT, _GEO_LON = 52, 53, 56, 57
_DATEADDED, _SOURCEURL = 59, 60
# GKG 2.1: column 4 is the document URL, the last column (26) the extras XML.
_GKG_URL, _GKG_EXTRAS = 4, 26

_PAGE_TITLE_RE = re.compile(rb"<PAGE_TITLE>(.*?)</PAGE_TITLE>", re.DOTALL)
_COUNTRY_CODE_RE = re.compile(r"^[A-Z]{3}$")
_SLUG_SPLIT_RE = re.compile(r"[-_+]+")
_SLUG_EXT_RE = re.compile(r"\.(html?|php|aspx?|shtml|cms|ece|jsp)$", re.IGNORECASE)


class GDELTEventsSource(NewsSource):
    name = "gdelt"
    kind = "gdelt"

    def __init__(
        self,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        min_mentions: int = 5,
        root_codes: frozenset[str] | set[str] = DEFAULT_ROOT_CODES,
        lastupdate_url: str = LASTUPDATE_URL,
        *,
        actors: str = ACTORS_ANY,
        dedupe: bool = True,
        headlines: bool = True,
        max_items: int = 100,
        known_urls: frozenset[str] | set[str] = frozenset(),
    ):
        """Constructed directly, the source filters by class and mentions only
        (`actors='any'`); `build_all` wires the configured rule (default 'international')."""
        if actors not in ACTOR_RULES:
            raise ValueError(f"gdelt actors rule must be one of {ACTOR_RULES}, got {actors!r}")
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=6)
        self._min_mentions = min_mentions
        self._root_codes = frozenset(root_codes)
        self._lastupdate_url = lastupdate_url
        self._actors = actors
        self._dedupe = dedupe
        self._headlines = headlines
        self._max_items = max(1, int(max_items))
        self._known_urls = frozenset(known_urls)
        # What the last fetch did, for the worker log and dry runs.
        self.last_stats: dict[str, int] = {}

    def _latest_urls(self) -> dict[str, str]:
        """{'export': url, 'gkg': url} from lastupdate.txt (http:// rewritten to https://)."""
        response = http_get(self._client, self._lastupdate_url, name=self.name, budget=self._budget)
        found: dict[str, str] = {}
        for line in response.text.splitlines():
            parts = line.split()
            if not parts:
                continue
            url = parts[-1]
            if url.startswith("http://"):
                url = "https://" + url[len("http://") :]
            if url.endswith(".export.CSV.zip"):
                found.setdefault("export", url)
            elif url.lower().endswith(".gkg.csv.zip"):
                found.setdefault("gkg", url)
        if "export" not in found:
            raise SourceUnavailable(f"{self.name}: lastupdate.txt lists no export file")
        return found

    def _latest_export_url(self) -> str:
        return self._latest_urls()["export"]

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        urls = self._latest_urls()
        response = http_get(
            self._client, urls["export"], name=self.name, budget=self._budget, timeout=60.0
        )
        rows = 0
        passed: list[NewsItem] = []
        for cols in _read_rows(response.content, self.name):
            rows += 1
            item = self._row_to_item(cols)
            if item is not None and is_newer(item.published_at, since):
                passed.append(item)
        articles = _one_per_article(passed) if self._dedupe else passed
        kept = _one_per_event(articles) if self._dedupe else articles
        fresh = [i for i in kept if not (i.url and i.url in self._known_urls)]
        already = len(kept) - len(fresh)  # this article is in the store, whatever its title
        kept = fresh
        # most-covered events first; the event id breaks ties so every pass orders alike
        kept.sort(key=lambda i: (-i.raw["mentions"], i.external_id or ""))
        kept = kept[: min(limit, self._max_items)]
        titled = self._apply_headlines(kept, urls.get("gkg")) if kept else 0
        self.last_stats = {
            "rows": rows,
            "rows_passed": len(passed),
            "articles": len(articles),
            "already_stored": already,
            "kept": len(kept),
            "gkg_headlines": titled,
        }
        log.info("gdelt slice %s: %s", urls["export"].rsplit("/", 1)[-1], self.last_stats)
        return kept

    # ------------------------------------------------------------ row filter
    def _row_to_item(self, cols: list[str]) -> NewsItem | None:
        if len(cols) < EXPECTED_COLUMNS:
            return None
        mentions, quad = to_int(cols[_MENTIONS]), to_int(cols[_QUAD])
        root = cols[_ROOT_CODE].strip()
        if mentions is None or mentions < self._min_mentions:
            return None
        if root not in self._root_codes:
            return None
        country1 = _country(cols[_ACTOR1_COUNTRY])
        country2 = _country(cols[_ACTOR2_COUNTRY])
        if self._actors == ACTORS_COUNTRY and not (country1 or country2):
            return None
        if self._actors == ACTORS_INTERNATIONAL and not (
            country1 and country2 and country1 != country2
        ):
            return None
        actor1 = clean_text(cols[_ACTOR1], 80) or "Unknown"
        actor2 = clean_text(cols[_ACTOR2], 80)
        location = clean_text(cols[_GEO_NAME], 120)
        coded = f"{actor1.title()} {CAMEO_ROOT_LABELS.get(root, f'CAMEO {root}')}"
        if actor2:
            coded += f" {actor2.title()}"
        if location:
            coded += f" ({location})"
        raw = {
            "event_code": cols[_EVENT_CODE].strip(),
            "root_code": root,
            "quad_class": quad,
            "goldstein": to_float(cols[_GOLDSTEIN]),
            "tone": to_float(cols[_TONE]),
            "mentions": mentions,
            "sources": to_int(cols[_SOURCES]),
            "articles": to_int(cols[_ARTICLES]),
            "actor1": actor1,
            "actor2": actor2,
            "actor1_country": country1,
            "actor2_country": country2,
            "location": location,
            "country": cols[_GEO_COUNTRY].strip() or None,
            "lat": to_float(cols[_GEO_LAT]),
            "lon": to_float(cols[_GEO_LON]),
            "event_date": cols[_SQLDATE].strip(),
            "cameo_title": coded,
            "title_source": "cameo",
            "coded_events": 1,
            "same_event_articles": 1,
        }
        if hint := GDELT_TYPE_HINTS.get(root):
            raw["event_type_hint"] = hint
        item = NewsItem(
            title=coded,
            url=clean_url(cols[_SOURCEURL]),
            published_at=parse_compact_utc(cols[_DATEADDED], "%Y%m%d%H%M%S")
            or parse_compact_utc(cols[_SQLDATE], "%Y%m%d"),
            text=None,
            external_id=cols[_ID].strip() or None,
            raw=raw,
        )
        item.text = _describe(item)
        return item

    # -------------------------------------------------------------- headlines
    def _apply_headlines(self, items: list[NewsItem], gkg_url: str | None) -> int:
        """Replace coded titles with the article's headline. Returns how many came from the
        GKG file; a missing, oversized or unreadable GKG file only costs the headlines."""
        wanted = {i.url for i in items if i.url}
        titles: dict[str, str] = {}
        if self._headlines and gkg_url and wanted:
            try:
                response = http_get(
                    self._client, gkg_url, name=self.name, budget=self._budget, timeout=45.0
                )
                titles = _gkg_titles(response.content, wanted)
            except Exception as exc:  # zlib.error, EOFError, a spent budget, a 404 ...:
                # whatever goes wrong with the optional file, the slice itself is kept
                log.warning("gdelt: no GKG headlines this slice (%s: %s)", type(exc).__name__, exc)
        from_gkg = 0
        for item in items:
            headline = titles.get(item.url or "")
            source = "gkg"
            if not headline:
                headline, source = _headline_from_url(item.url), "url"
            if not headline:
                continue
            item.title = headline
            item.raw["title_source"] = source
            item.text = _describe(item)
            from_gkg += source == "gkg"
        return from_gkg

    def check(self) -> SourceCheck:
        try:
            url = self._latest_export_url()
            return SourceCheck(self.name, True, f"latest slice {url.rsplit('/', 1)[-1]}")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def _country(value: str) -> str | None:
    code = value.strip().upper()
    return code if _COUNTRY_CODE_RE.match(code) else None


def _describe(item: NewsItem) -> str:
    """The coded facts in one line; the title carries the headline."""
    raw = item.raw
    text = f"GDELT coded event: {raw['cameo_title']}. CAMEO {raw['event_code']}"
    if raw["goldstein"] is not None:
        text += f"; goldstein {raw['goldstein']:+.1f}"
    text += f"; {raw['mentions']} mentions"
    if raw["tone"] is not None:
        text += f"; avg tone {raw['tone']:.1f}"
    if raw["coded_events"] > 1:
        text += f"; {raw['coded_events']} coded events in this article"
    if raw["same_event_articles"] > 1:
        text += f"; {raw['same_event_articles']} articles on this actor pair and event class"
    if raw["location"]:
        text += f"; location {raw['location']}"
    if item.url:
        text += f"; source {urlsplit(item.url).netloc}"
    return text


def _one_per_article(items: list[NewsItem]) -> list[NewsItem]:
    """Coded rows of the same article (URL) -> the row with the most mentions, which
    carries `coded_events`. Rows without a URL stay as they are."""
    best: dict[str, NewsItem] = {}
    count: dict[str, int] = {}
    loose: list[NewsItem] = []
    for item in items:
        if not item.url:
            loose.append(item)
            continue
        count[item.url] = count.get(item.url, 0) + 1
        current = best.get(item.url)
        if current is None or item.raw["mentions"] > current.raw["mentions"]:
            best[item.url] = item
    for url, item in best.items():
        item.raw["coded_events"] = count[url]
    return [*best.values(), *loose]


def _event_key(item: NewsItem) -> tuple[str, str, str, str]:
    raw = item.raw
    return (
        raw["actor1_country"] or raw["actor1"].upper(),
        raw["actor2_country"] or (raw["actor2"] or "").upper(),
        raw["root_code"],
        raw["event_date"],
    )


def _one_per_event(items: list[NewsItem]) -> list[NewsItem]:
    """Articles on the same actor pair, CAMEO root class and event day -> the most-mentioned
    one, which carries `same_event_articles` and the summed mentions of the group."""
    best: dict[tuple[str, str, str, str], NewsItem] = {}
    count: dict[tuple[str, str, str, str], int] = {}
    total: dict[tuple[str, str, str, str], int] = {}
    for item in items:
        key = _event_key(item)
        count[key] = count.get(key, 0) + 1
        total[key] = total.get(key, 0) + item.raw["mentions"]
        current = best.get(key)
        if current is None or item.raw["mentions"] > current.raw["mentions"]:
            best[key] = item
    for key, item in best.items():
        item.raw["same_event_articles"] = count[key]
        item.raw["event_mentions"] = total[key]
        item.text = _describe(item)
    return list(best.values())


def _gkg_titles(blob: bytes, wanted: set[str]) -> dict[str, str]:
    """URL -> headline for the wanted URLs, from a GKG 2.1 slice. The headline is whatever
    the page declared as its title: untrusted, so tags are stripped and length capped."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
        members = archive.infolist()
        if not members:
            raise SourceUnavailable("gdelt: empty GKG zip")
        if members[0].file_size > MAX_GKG_UNCOMPRESSED_BYTES:
            raise SourceUnavailable(f"gdelt: GKG slice too large ({members[0].file_size} bytes)")
        titles: dict[str, str] = {}
        wanted_bytes = {u.encode("utf-8", errors="replace") for u in wanted}
        with archive.open(members[0]) as handle:
            for line in handle:
                cols = line.rstrip(b"\r\n").split(b"\t")
                if len(cols) <= _GKG_EXTRAS or cols[_GKG_URL] not in wanted_bytes:
                    continue
                match = _PAGE_TITLE_RE.search(cols[_GKG_EXTRAS])
                if not match:
                    continue
                url = cols[_GKG_URL].decode("utf-8", errors="replace")
                headline = _clean_headline(match.group(1).decode("utf-8", errors="replace"), url)
                if headline:
                    titles[url] = headline
        return titles
    except zipfile.BadZipFile as exc:
        raise SourceUnavailable("gdelt: bad GKG zip") from exc


_SITE_SEPARATORS = (" | ", " - ", " \u2013 ", " \u2014 ", "--")


def _clean_headline(value: str, url: str | None) -> str | None:
    """A page title as plain text. The GKG extras XML escapes it once and some sites escape
    their own titles again, so entities are unescaped until nothing changes (three rounds
    at most) BEFORE tags are stripped: a double-escaped '&amp;lt;b&amp;gt;' must not come
    out as a literal '<b>'. A trailing site name that matches the URL's host is cut."""
    text = value
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped
    headline = clean_text(text)
    if not headline:
        return None
    headline = _strip_site_suffix(headline, url)[:HEADLINE_LIMIT].strip()
    return headline or None


def _strip_site_suffix(headline: str, url: str | None) -> str:
    """'Missile hits Poland, says Tusk - The Trussville Tribune' on trussvilletribune.com
    -> 'Missile hits Poland, says Tusk'. Only when the last segment, reduced to letters and
    digits, contains or is contained in the host name (so 'Ukraine - the view from Kyiv'
    on bbc.com is left alone), and at least four words of headline remain."""
    host = re.sub(r"[^a-z0-9]", "", (urlsplit(url).netloc if url else "").lower())
    host = host.removeprefix("www")
    if len(host) < 4:
        return headline
    cut = max(((headline.rfind(sep), sep) for sep in _SITE_SEPARATORS), key=lambda p: p[0])
    position, separator = cut
    if position <= 0:
        return headline
    head, tail = headline[:position].rstrip(), headline[position + len(separator) :]
    site = re.sub(r"[^a-z0-9]", "", tail.lower())
    if len(site) < 4 or len(head.split()) < 4:
        return headline
    labels = [re.sub(r"[^a-z0-9]", "", p) for p in urlsplit(url).netloc.lower().split(".")]
    core = max((p for p in labels if p != "www"), key=len, default="")
    if site in host or (len(core) >= 4 and core in site):
        return head
    return headline


def _headline_from_url(url: str | None) -> str | None:
    """'https://x.example/world/russia-opens-terrorism-case-over-attack-123.html' ->
    'Russia opens terrorism case over attack'. Only when the last path segment reads as
    at least four words; numeric ids and hashes are dropped."""
    if not url:
        return None
    segments = [s for s in urlsplit(url).path.split("/") if s]
    for segment in reversed(segments[-2:]):
        slug = _SLUG_EXT_RE.sub("", unquote(segment))
        words = [
            w
            for w in _SLUG_SPLIT_RE.split(slug)
            if w and not any(ch.isdigit() for ch in w) and w.isalpha()
        ]
        if len(words) >= 4:
            headline = clean_title(" ".join(words))[:HEADLINE_LIMIT]
            return headline[:1].upper() + headline[1:] if headline else None
    return None


def _read_rows(blob: bytes, name: str) -> Iterator[list[str]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
        members = archive.infolist()
        if not members:
            raise SourceUnavailable(f"{name}: empty zip")
        if members[0].file_size > MAX_UNCOMPRESSED_BYTES:
            raise SourceUnavailable(f"{name}: slice too large ({members[0].file_size} bytes)")
        data = archive.read(members[0])
    except zipfile.BadZipFile as exc:
        raise SourceUnavailable(f"{name}: bad zip") from exc
    for line in data.decode("utf-8", errors="replace").splitlines():
        if line:
            yield line.split("\t")


def parse_root_codes(value: str | None) -> frozenset[str]:
    """'13, 15,19' -> {'13', '15', '19'}; anything that is not a CAMEO root code is ignored."""
    codes = {p.strip().zfill(2) for p in (value or "").split(",") if p.strip()}
    return frozenset(c for c in codes if c in CAMEO_ROOT_LABELS)


def build_all(settings, session=None) -> list[NewsSource]:
    roots = parse_root_codes(getattr(settings, "gdelt_root_codes", "")) or DEFAULT_ROOT_CODES
    actors = (getattr(settings, "gdelt_actors", "") or ACTORS_INTERNATIONAL).strip().lower()
    if actors not in ACTOR_RULES:
        log.warning("SOVA_GDELT_ACTORS=%r is not one of %s; using the default", actors, ACTOR_RULES)
        actors = ACTORS_INTERNATIONAL
    return [
        GDELTEventsSource(
            min_mentions=int(getattr(settings, "gdelt_min_mentions", 5)),
            root_codes=roots,
            actors=actors,
            dedupe=bool(getattr(settings, "gdelt_dedupe", True)),
            headlines=bool(getattr(settings, "gdelt_headlines", True)),
            max_items=int(getattr(settings, "gdelt_max_items", 40)),
            known_urls=stored_urls(session, "gdelt"),  # read once, before any request
        )
    ]
