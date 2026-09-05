"""GDELT 2.0 Events adapter (no key).

GDELT publishes a new 15-minute slice of the global Events table every quarter
hour; `lastupdate.txt` lists the three current files (export, mentions, gkg).
We take the *.export.CSV.zip (about 50-100 KB compressed, ~800-2500 rows per
slice), unzip it in memory and keep conflict / cooperation events with enough
mentions to matter. Actor and location strings are UNTRUSTED text: cleaned and
capped, never interpreted. `raw` carries goldstein/tone/lat/lon for the map.

Verified live 2026-09-05: http://data.gdeltproject.org now 301s to https://,
so we request https directly and rewrite the http:// links in lastupdate.txt.
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Iterator
from datetime import datetime

import httpx

from sova.ingestion.news._common import (
    clean_text,
    clean_url,
    http_get,
    is_newer,
    parse_compact_utc,
    to_float,
    to_int,
)
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

LASTUPDATE_URL = "https://data.gdeltproject.org/gdeltv2/lastupdate.txt"
EXPECTED_COLUMNS = 61
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024  # a slice is single-digit MB; refuse zip bombs

# CAMEO root codes 01-20, phrased so a title reads with or without Actor2.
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

# Column offsets in the 61-column GDELT 2.0 Events export (tab separated).
_ID, _SQLDATE, _ACTOR1, _ACTOR2 = 0, 1, 6, 16
_EVENT_CODE, _ROOT_CODE, _QUAD, _GOLDSTEIN = 26, 28, 29, 30
_MENTIONS, _SOURCES, _ARTICLES, _TONE = 31, 32, 33, 34
_GEO_NAME, _GEO_COUNTRY, _GEO_LAT, _GEO_LON = 52, 53, 56, 57
_DATEADDED, _SOURCEURL = 59, 60


class GDELTEventsSource(NewsSource):
    name = "gdelt"
    kind = "gdelt"

    def __init__(
        self,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        min_mentions: int = 5,
        quad_classes: frozenset[int] = CONFLICT_QUAD_CLASSES,
        root_codes: frozenset[str] = CONFLICT_ROOT_CODES | COOPERATION_ROOT_CODES,
        lastupdate_url: str = LASTUPDATE_URL,
    ):
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=6)
        self._min_mentions = min_mentions
        self._quad_classes = frozenset(quad_classes)
        self._root_codes = frozenset(root_codes)
        self._lastupdate_url = lastupdate_url

    def _latest_export_url(self) -> str:
        response = http_get(self._client, self._lastupdate_url, name=self.name, budget=self._budget)
        for line in response.text.splitlines():
            parts = line.split()
            if parts and parts[-1].endswith(".export.CSV.zip"):
                url = parts[-1]
                if url.startswith("http://"):
                    url = "https://" + url[len("http://") :]
                return url
        raise SourceUnavailable(f"{self.name}: lastupdate.txt lists no export file")

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        url = self._latest_export_url()
        response = http_get(self._client, url, name=self.name, budget=self._budget, timeout=60.0)
        kept: list[NewsItem] = []
        for cols in _read_rows(response.content, self.name):
            item = self._row_to_item(cols)
            if item is not None and is_newer(item.published_at, since):
                kept.append(item)
        kept.sort(key=lambda i: i.raw["mentions"], reverse=True)  # most-covered events first
        log.info("gdelt slice %s: kept %d events", url.rsplit("/", 1)[-1], len(kept))
        return kept[:limit]

    def _row_to_item(self, cols: list[str]) -> NewsItem | None:
        if len(cols) < EXPECTED_COLUMNS:
            return None
        mentions, quad = to_int(cols[_MENTIONS]), to_int(cols[_QUAD])
        root = cols[_ROOT_CODE].strip()
        if mentions is None or mentions < self._min_mentions:
            return None
        if quad not in self._quad_classes and root not in self._root_codes:
            return None
        actor1 = clean_text(cols[_ACTOR1], 80) or "Unknown"
        actor2 = clean_text(cols[_ACTOR2], 80)
        location = clean_text(cols[_GEO_NAME], 120)
        title = f"{actor1.title()} {CAMEO_ROOT_LABELS.get(root, f'CAMEO {root}')}"
        if actor2:
            title += f" {actor2.title()}"
        if location:
            title += f" ({location})"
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
            "location": location,
            "country": cols[_GEO_COUNTRY].strip() or None,
            "lat": to_float(cols[_GEO_LAT]),
            "lon": to_float(cols[_GEO_LON]),
            "event_date": cols[_SQLDATE].strip(),
        }
        text = f"CAMEO {raw['event_code']}; {mentions} mentions"
        if raw["tone"] is not None:
            text += f"; avg tone {raw['tone']:.1f}"
        if raw["goldstein"] is not None:
            text += f"; goldstein {raw['goldstein']:+.1f}"
        if location:
            text += f"; location {location}"
        if hint := GDELT_TYPE_HINTS.get(root):
            raw["event_type_hint"] = hint
        return NewsItem(
            title=title,
            url=clean_url(cols[_SOURCEURL]),
            published_at=parse_compact_utc(cols[_DATEADDED], "%Y%m%d%H%M%S")
            or parse_compact_utc(cols[_SQLDATE], "%Y%m%d"),
            text=text,
            external_id=cols[_ID].strip() or None,
            raw=raw,
        )

    def check(self) -> SourceCheck:
        try:
            url = self._latest_export_url()
            return SourceCheck(self.name, True, f"latest slice {url.rsplit('/', 1)[-1]}")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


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


def build_all(settings, session=None) -> list[NewsSource]:
    return [GDELTEventsSource()]
