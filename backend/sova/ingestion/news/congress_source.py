"""US House financial-disclosure adapter (no key) — politician trade filings.

What is live (verified 2026-09-05):
* The community "House/Senate Stock Watcher" S3 datasets
  (house-stock-watcher-data and senate-stock-watcher-data, s3-us-west-2)
  both return S3 `AccessDenied`. They are NOT used.
* The House Clerk publishes an official yearly index:
  https://disclosures-clerk.house.gov/public_disc/financial-pdfs/{year}FD.zip
  -> {year}FD.xml with <Member> rows (Prefix, Last, First, Suffix, FilingType,
  StateDst, Year, FilingDate M/D/YYYY, DocID). FilingType 'P' is a Periodic
  Transaction Report — the STOCK Act filing that lists trades — and its PDF is
  .../public_disc/ptr-pdfs/{year}/{DocID}.pdf (checked: 200, application/pdf).
  2026FD.zip on 2026-09-05: 57 KB, 1594 filings, 375 PTRs; refreshed daily.

This adapter emits one NewsItem per PTR *filing*: "member X disclosed trades".
Per-trade parsing (ticker, buy/sell, amount — inside the PDF) is deferred to
Phase 2, so `symbols` is empty and raw.trades_parsed is False. Senate PTRs
(efdsearch.senate.gov needs a session + agreement click) are also Phase 2.
FilingDate has day granularity, so `since` is compared by date and same-day
re-reads rely on the ingestion dedup (url + title).
"""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from xml.etree import ElementTree as ET

import httpx

from sova.ingestion.news._common import clean_text, http_get, parse_compact_utc
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import NewsItem, NewsSource, SourceCheck, SourceUnavailable

log = logging.getLogger(__name__)

CLERK_BASE_URL = "https://disclosures-clerk.house.gov"
MAX_XML_BYTES = 32 * 1024 * 1024
FILING_LABELS = {"P": "periodic transaction report (PTR)"}


class CongressTradesSource(NewsSource):
    name = "congress.house"
    kind = "api"

    def __init__(
        self,
        client: httpx.Client | None = None,
        budget: RateBudget | None = None,
        year: int | None = None,
        filing_types: frozenset[str] = frozenset({"P"}),
        base_url: str = CLERK_BASE_URL,
        user_agent: str | None = None,
    ):
        self._client = client or httpx.Client()
        self._budget = budget or RateBudget(self.name, per_minute=2)
        self._year = year  # None -> current UTC year at call time
        self._filing_types = frozenset(filing_types)
        self._base_url = base_url.rstrip("/")
        self._headers = {"User-Agent": user_agent} if user_agent else {}

    def _zip_url(self, year: int) -> str:
        return f"{self._base_url}/public_disc/financial-pdfs/{year}FD.zip"

    def fetch(self, since: datetime | None, limit: int = 100) -> list[NewsItem]:
        year = self._year or datetime.now(UTC).year
        response = http_get(
            self._client,
            self._zip_url(year),
            name=self.name,
            budget=self._budget,
            headers=self._headers,
            timeout=60.0,
        )
        since_date = None
        if since is not None:
            aware = since if since.tzinfo else since.replace(tzinfo=UTC)
            since_date = aware.astimezone(UTC).date()
        items: list[NewsItem] = []
        for member in _iter_members(_extract_xml(response.content, self.name), self.name):
            item = self._member_to_item(member, year)
            if item is None:
                continue
            if since_date and item.published_at and item.published_at.date() < since_date:
                continue
            items.append(item)
        items.sort(key=lambda i: i.published_at or datetime.min.replace(tzinfo=UTC), reverse=True)
        return items[:limit]

    def _member_to_item(self, member: dict[str, str], year: int) -> NewsItem | None:
        filing_type = member.get("FilingType", "")
        doc_id = member.get("DocID", "")
        if filing_type not in self._filing_types or not doc_id.isdigit():
            return None  # only numeric DocIDs may be interpolated into a URL
        parts = tuple(member.get(k) for k in ("Prefix", "First", "Last", "Suffix"))
        name = clean_text(" ".join(p for p in parts if p), 120) or "Unknown member"
        district = clean_text(member.get("StateDst"), 8)
        label = FILING_LABELS.get(filing_type, f"financial disclosure (type {filing_type})")
        title = f"{name} filed a {label}" + (f" ({district})" if district else "")
        folder = "ptr-pdfs" if filing_type == "P" else "financial-pdfs"
        return NewsItem(
            title=title,
            url=f"{self._base_url}/public_disc/{folder}/{year}/{doc_id}.pdf",
            published_at=parse_compact_utc(member.get("FilingDate"), "%m/%d/%Y"),
            text=f"House financial disclosure type {filing_type}, DocID {doc_id}. "
            "Trades are listed in the linked PDF (per-trade parsing deferred to Phase 2).",
            external_id=f"house-fd-{year}-{doc_id}",
            symbols=[],
            raw={
                "filing_type": filing_type,
                "doc_id": doc_id,
                "year": year,
                "state_district": district,
                "member": {
                    k.lower(): clean_text(member.get(k), 60)
                    for k in ("Prefix", "First", "Last", "Suffix")
                },
                "filing_date": clean_text(member.get("FilingDate"), 20),
                "trades_parsed": False,
            },
        )

    def check(self) -> SourceCheck:
        year = self._year or datetime.now(UTC).year
        try:
            response = http_get(
                self._client,
                self._zip_url(year),
                name=self.name,
                budget=self._budget,
                headers=self._headers,
                method="HEAD",
            )
            size = response.headers.get("content-length", "?")
            modified = response.headers.get("last-modified", "unknown")
            return SourceCheck(self.name, True, f"{year}FD.zip {size} bytes, modified {modified}")
        except Exception as exc:
            return SourceCheck(self.name, False, f"{type(exc).__name__}: {exc}")


def _extract_xml(blob: bytes, name: str) -> bytes:
    try:
        archive = zipfile.ZipFile(io.BytesIO(blob))
        xml_members = [m for m in archive.infolist() if m.filename.lower().endswith(".xml")]
        if not xml_members:
            raise SourceUnavailable(f"{name}: zip has no XML index")
        if xml_members[0].file_size > MAX_XML_BYTES:
            raise SourceUnavailable(f"{name}: XML index too large")
        data = archive.read(xml_members[0])
    except zipfile.BadZipFile as exc:
        raise SourceUnavailable(f"{name}: bad zip") from exc
    return data[3:] if data.startswith(b"\xef\xbb\xbf") else data


def _iter_members(xml_bytes: bytes, name: str) -> Iterator[dict[str, str]]:
    if b"<!DOCTYPE" in xml_bytes or b"<!ENTITY" in xml_bytes:
        raise SourceUnavailable(f"{name}: refusing XML with DTD/entities")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise SourceUnavailable(f"{name}: XML parse error") from exc
    for element in root.iter("Member"):
        yield {child.tag: (child.text or "").strip() for child in element}


def build_all(settings, session=None) -> list[NewsSource]:
    return [CongressTradesSource(user_agent=settings.edgar_user_agent)]
