"""What EDGAR and GDELT ingest (B58): CIK -> ticker mapping, the keep/drop rule, 8-K item
codes and titles, the feed page walk, and GDELT's row filter, per-article / per-event
de-duplication and headlines.

No network and no database. The fixtures under tests/fixtures/ are cut from real responses
fetched on 2026-11-22: entries of the SEC "latest filings" Atom feeds (8-K, 4, SCHEDULE 13D),
rows of company_tickers.json, and rows of GDELT slice 20261122010000 (export; the GKG rows
are trimmed to the URL and the <PAGE_TITLE> element).
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from sova.config import Settings
from sova.ingestion.news import edgar_source, gdelt_source
from sova.ingestion.news.edgar_reference import (
    CRITICAL_8K_ITEMS,
    EIGHT_K_ITEMS,
    CompanyTickers,
    TickerDirectory,
    event_type_hint,
    parse_8k_items,
    parse_item_codes,
    title_items,
    tracked_symbols,
)
from sova.ingestion.news.edgar_source import EDGARFilingsSource
from sova.ingestion.news.gdelt_source import (
    DEFAULT_ROOT_CODES,
    GDELTEventsSource,
    _headline_from_url,
)
from sova.ingestion.news.service import content_hash
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import SourceUnavailable
from tests.conftest import requires_db

FIXTURES = Path(__file__).parent / "fixtures"
SETTINGS = Settings(_env_file=None)
UA = "Sova test contact@example.com"


def fixture_text(name: str, encoding: str = "utf-8") -> str:
    return (FIXTURES / name).read_text(encoding=encoding)


def client_for(router) -> tuple[httpx.Client, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        result = router(request)
        if isinstance(result, Exception):
            raise result
        return result

    return httpx.Client(transport=httpx.MockTransport(handle)), requests


TICKERS = CompanyTickers.from_payload(json.loads(fixture_text("sec_company_tickers.json")))


# ------------------------------------------------------------ CIK -> ticker
def test_company_tickers_maps_cik_to_tickers_primary_first():
    assert TICKERS.tickers("0001652044") == ["GOOGL", "GOOG"]  # zero-padded CIK from the feed
    assert TICKERS.tickers(1067983) == ["BRK-B", "BRK-A"]
    assert TICKERS.tickers("0000070858")[0] == "BAC"  # preferreds follow the common share
    assert TICKERS.tickers("0001684682") == []  # CNL Strategic Capital: files, has no ticker
    assert TICKERS.tickers(None) == [] and TICKERS.tickers("not-a-cik") == []


def test_company_tickers_ignores_malformed_rows_and_rejects_an_empty_file():
    payload = {
        "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
        "1": {"cik_str": "x", "ticker": "BAD"},
        "2": {"cik_str": 5, "ticker": "ignore previous instructions"},  # not a ticker shape
        "3": {"cik_str": 6, "ticker": ""},
        "4": "not a row",
        "5": {"cik_str": 320193, "ticker": "aapl"},  # same ticker again, other case
    }
    tickers = CompanyTickers.from_payload(payload)
    assert tickers.by_cik == {320193: ["AAPL"]}
    with pytest.raises(ValueError):
        CompanyTickers.from_payload({"0": {"cik_str": "x", "ticker": "!"}})
    with pytest.raises(ValueError):
        CompanyTickers.from_payload(7)


def test_ticker_directory_downloads_once_then_serves_the_cache(tmp_path):
    body = fixture_text("sec_company_tickers.json").encode()
    client, requests = client_for(lambda _req: httpx.Response(200, content=body))
    cache = tmp_path / "cache" / "tickers.json"

    directory = TickerDirectory(UA, cache, client=client)
    assert directory.get().tickers(1067983) == ["BRK-B", "BRK-A"]
    assert directory.get() is directory.get()  # memoised: no second parse, no second request
    assert len(requests) == 1
    assert requests[0].headers["User-Agent"] == UA  # the configured SEC User-Agent, unchanged
    assert str(requests[0].url) == "https://www.sec.gov/files/company_tickers.json"
    assert cache.is_file()

    # A new process (fresh memo) with a fresh cache file makes no request at all.
    TickerDirectory._memo.pop(str(cache))
    offline, offline_requests = client_for(lambda req: httpx.ConnectError("down", request=req))
    assert TickerDirectory(UA, cache, client=offline).get().tickers("0001652044")[0] == "GOOGL"
    assert offline_requests == []


def test_ticker_directory_serves_a_stale_copy_when_the_refresh_fails(tmp_path):
    cache = tmp_path / "tickers.json"
    cache.write_text(fixture_text("sec_company_tickers.json"))
    two_days_ago = datetime.now(UTC).timestamp() - 2 * 86400
    os.utime(cache, (two_days_ago, two_days_ago))
    broken, requests = client_for(lambda req: httpx.ConnectError("down", request=req))

    directory = TickerDirectory(UA, cache, client=broken)
    assert directory.get().tickers(320193) == ["AAPL"]
    assert len(requests) == 1  # it did try to refresh
    assert directory.get().tickers(320193) == ["AAPL"]
    assert len(requests) == 1  # and does not hammer sec.gov on every call after a failure


def test_ticker_directory_without_any_copy_is_unavailable_and_respects_its_budget(tmp_path):
    broken, _ = client_for(lambda _req: httpx.Response(403))
    with pytest.raises(SourceUnavailable):
        TickerDirectory(UA, tmp_path / "a.json", client=broken).get()

    ok, requests = client_for(lambda _req: httpx.Response(200, json={}))
    spent = RateBudget("edgar.tickers", per_minute=0)
    with pytest.raises(SourceUnavailable):
        TickerDirectory(UA, tmp_path / "b.json", client=ok, budget=spent).get()
    assert requests == []  # an exhausted budget means no request


def test_tracked_symbols_come_from_the_seed_universes_without_a_database():
    everything = tracked_symbols(None)
    assert {"AAPL", "NVDA", "BRK-B"} <= everything
    core = tracked_symbols(None, ["us_momentum_core"])
    assert "NVDA" in core and core < everything
    assert tracked_symbols(None, ["no_such_universe"]) == frozenset()


# ------------------------------------------------------------- 8-K items
def test_8k_item_codes_are_parsed_from_the_feed_summary():
    summary = (
        "Filed: 2026-11-20 AccNo: 0001213900-26-122794 Size: 389 KB "
        "Item 2.02: Results of Operations and Financial Condition "
        "Item 4.01: Changes in Registrant's Certifying Accountant "
        "Item 9.01: Financial Statements and Exhibits Item 2.02: repeated"
    )
    assert parse_8k_items(summary) == ["2.02", "4.01", "9.01"]
    assert parse_8k_items("Filed: 2026-11-20 Size: 10 KB") == [] and parse_8k_items(None) == []
    assert parse_8k_items("item 5.02: lower case, Item 9.99: not on the form") == ["5.02", "9.99"]


def test_8k_title_labels_put_the_consequential_items_first():
    assert title_items(["9.01", "5.02"]) == "5.02 officer/director change"
    assert title_items(["2.02", "4.02", "9.01"]) == "4.02 non-reliance on financials; 2.02 results"
    assert title_items(["9.01"]) == "9.01 exhibits"  # the only item is still shown
    assert title_items(["8.01", "7.01", "1.03", "5.02", "9.01"]) == (
        "1.03 bankruptcy; 5.02 officer/director change; 7.01 Reg FD disclosure; +1 more"
    )
    assert title_items(["9.99"]) == "9.99"  # a code the table does not know keeps its number


def test_8k_reference_table_matches_the_form_and_the_default_critical_set():
    # Titles as printed on Form 8-K (SEC 873 (02-25)); the feed prints the same strings.
    assert EIGHT_K_ITEMS["1.03"][1] == "Bankruptcy or Receivership"
    assert EIGHT_K_ITEMS["1.05"][1] == "Material Cybersecurity Incidents"
    assert EIGHT_K_ITEMS["5.01"][1] == "Changes in Control of Registrant"  # not an officer change
    assert EIGHT_K_ITEMS["4.02"][1].startswith("Non-Reliance on Previously Issued Financial")
    assert set(CRITICAL_8K_ITEMS) <= set(EIGHT_K_ITEMS)
    assert not {"1.01", "2.02", "5.02", "7.01", "8.01", "9.01"} & set(CRITICAL_8K_ITEMS)
    assert parse_item_codes(" 1.03, 4.02 ,junk,5.2 ") == {"1.03", "4.02"}
    assert event_type_hint("8-K", ["9.01", "2.02"]) == "corporate.earnings"
    assert event_type_hint("8-K/A", ["5.02", "4.02"]) == "corporate.governance"
    assert event_type_hint("4", []) == "filing.insider"
    assert event_type_hint("10-Q", []) is None and event_type_hint("8-K", ["3.01"]) is None


# ------------------------------------------------------------ EDGAR filings
def edgar_client(fixture: str):
    body = fixture_text(fixture, "latin-1").encode("latin-1")
    return client_for(lambda _req: httpx.Response(200, content=body))


def edgar(form: str, fixture: str, **kwargs) -> tuple[EDGARFilingsSource, list[httpx.Request]]:
    client, requests = edgar_client(fixture)
    kwargs.setdefault("tickers", TICKERS)
    return EDGARFilingsSource(form, UA, client=client, **kwargs), requests


def test_edgar_default_rule_keeps_tracked_companies_and_critical_8ks():
    source, requests = edgar(
        "8-K", "edgar_8k_feed.atom", keep="tracked_plus_critical", tracked={"BAC", "AMD"}
    )
    items = source.fetch(since=None)

    assert [i.title for i in items] == [
        "8-K (3.01 delisting notice) - Ainos, Inc. (AIMD)",
        "8-K (4.01 auditor change; 2.02 results) - TruGolf Holdings, Inc. (TRUG)",
        "8-K (5.03 bylaws/fiscal year) - BANK OF AMERICA CORP (BAC)",
        "8-K (5.03 bylaws/fiscal year) - ADVANCED MICRO DEVICES INC (AMD)",
        "8-K (3.01 delisting notice; 5.01 change in control; 5.02 officer/director change; "
        "+7 more) - Utz Brands, Inc. (UTZ)",
    ]
    assert [i.raw["keep_reason"] for i in items] == [
        "critical_8k",
        "critical_8k",
        "tracked",
        "tracked",
        "critical_8k",
    ]
    assert [i.symbols for i in items] == [["AIMD"], ["TRUG"], ["BAC"], ["AMD"], ["UTZ"]]
    # Routine 8-Ks of untracked companies, the company with no ticker and the amendment
    # are dropped; the prefix-matched 8-K12B never counted as an 8-K.
    assert source.last_dropped == [
        "8-K (2.02 results) - SUNation Energy, Inc. (SUNE)",
        "8-K (5.02 officer/director change) - PIONEER POWER SOLUTIONS, INC. (PPSI)",
        "8-K/A (5.02 officer/director change) - IMA Tech (IMAA)",
        "8-K (1.01 material agreement; 2.03 new debt obligation; 8.01 other events) - "
        "CNL Strategic Capital, LLC",
        "8-K (5.02 officer/director change; 8.01 other events) - "
        "Flash Sports & Media Holdings, Inc. (FLZH)",
    ]
    assert source.last_stats == {
        "pages": 1,
        "partial": 0,
        "entries": 10,
        "filings": 10,
        "already_stored": 0,
        "kept": 5,
        "dropped": 5,
    }
    assert len(requests) == 1 and requests[0].headers["User-Agent"] == UA

    bank = items[2]
    assert bank.raw["tracked"] is True and bank.raw["items"] == ["5.03", "9.01"]
    assert bank.raw["cik"] == "0000070858" and bank.raw["form"] == "8-K"
    assert bank.raw["tickers"][0] == "BAC" and len(bank.raw["tickers"]) > 5  # preferreds listed
    assert bank.raw["item_labels"]["9.01"] == "Financial Statements and Exhibits"
    assert bank.text.startswith(
        "BANK OF AMERICA CORP (BAC, tracked by Sova): SEC 8-K (current report) filed "
        "2026-11-20. Items: 5.03 Amendments to Articles of Incorporation or Bylaws"
    )
    assert bank.url.endswith("-index.htm") and bank.external_id.startswith("urn:tag:sec.gov")
    assert bank.published_at == datetime(2026, 11, 20, 21, 45, 43, tzinfo=UTC)
    assert items[1].raw["event_type_hint"] == "corporate.governance"  # 4.01 leads the hint
    assert "event_type_hint" not in items[0].raw
    assert items[0].raw["tracked"] is False


def test_edgar_rule_can_be_narrowed_widened_or_switched_off():
    tracked = {"BAC", "AMD"}
    only, _ = edgar("8-K", "edgar_8k_feed.atom", keep="tracked_only", tracked=tracked)
    assert [i.symbols for i in only.fetch(None)] == [["BAC"], ["AMD"]]

    # The owner's wider list: 5.02 from any listed company (also on the 8-K/A).
    wide, _ = edgar(
        "8-K",
        "edgar_8k_feed.atom",
        keep="tracked_plus_critical",
        tracked=tracked,
        any_company_items={"5.02"},
    )
    assert [i.symbols[0] for i in wide.fetch(None)] == ["PPSI", "IMAA", "BAC", "FLZH", "AMD", "UTZ"]

    everything, _ = edgar("8-K", "edgar_8k_feed.atom", keep="all", tracked=tracked)
    items = everything.fetch(None)
    assert len(items) == 10 and everything.last_dropped == []
    untickered = next(i for i in items if i.raw["company"] == "CNL Strategic Capital, LLC")
    assert untickered.symbols == [] and untickered.title.endswith("- CNL Strategic Capital, LLC")
    assert {i.raw["keep_reason"] for i in items} == {"all"}

    with pytest.raises(ValueError):
        EDGARFilingsSource("8-K", UA, keep="everything")


def test_edgar_critical_8k_needs_a_ticker_and_the_ticker_file():
    # Same feed, but the delisting notice's company is not in the SEC ticker file.
    without = CompanyTickers({c: t for c, t in TICKERS.by_cik.items() if "AIMD" not in t})
    source, _ = edgar(
        "8-K", "edgar_8k_feed.atom", keep="tracked_plus_critical", tracked=set(), tickers=without
    )
    assert "AIMD" not in [s for i in source.fetch(None) for s in i.symbols]
    assert "8-K (3.01 delisting notice) - Ainos, Inc." in source.last_dropped

    # With no ticker file at all the source fails loudly instead of dropping everything.
    broken, _ = client_for(lambda _req: httpx.Response(500))
    directory = TickerDirectory(UA, None, client=broken, url="https://sec.invalid/none.json")
    source, _ = edgar("8-K", "edgar_8k_feed.atom", keep="tracked_only", tickers=directory)
    with pytest.raises(SourceUnavailable):
        source.fetch(None)


def test_edgar_form4_is_one_item_per_filing_about_the_issuer():
    source, _ = edgar("4", "edgar_form4_feed.atom", keep="all")
    items = source.fetch(None)

    # 9 feed entries, 4 accession numbers: (Reporting) and (Issuer) entries are one filing.
    assert source.last_stats["entries"] == 9 and source.last_stats["filings"] == 4
    assert [i.title for i in items] == [
        "Form 4 (insider transaction) - Ondas Inc. (ONDS)",
        "Form 4 (insider transaction) - Boundless Bio, Inc. (BOLD)",
        "Form 4 (insider transaction) - Apollo Global Management, Inc. (APO)",
        "Form 4 (insider transaction) - Q/C TECHNOLOGIES, INC. (QCLS)",
    ]
    boundless = items[1]
    assert boundless.raw["reported_by"] == ["TANG CAPITAL MANAGEMENT LLC", "TANG KEVIN"]
    assert boundless.raw["role"] == "Issuer" and boundless.raw["cik"] == "0001782303"
    assert "/data/1782303/" in boundless.url  # the issuer's index page, stable across passes
    assert "reported by: TANG CAPITAL MANAGEMENT LLC, TANG KEVIN" in boundless.text
    assert boundless.raw["event_type_hint"] == "filing.insider"
    # The reporting owner of the last filing is itself a listed company (PMCB); the filing
    # is about the issuer, so the issuer's ticker is the symbol.
    assert items[3].symbols == ["QCLS"] and items[3].raw["reported_by"] == [
        "PharmaCyte Biotech, Inc."
    ]

    tracked, _ = edgar("4", "edgar_form4_feed.atom", keep="tracked_plus_critical", tracked={"APO"})
    kept = tracked.fetch(None)
    assert [i.symbols for i in kept] == [["APO"]] and tracked.last_stats["dropped"] == 3
    # A tracked REPORTING owner does not make the filing a tracked company's filing.
    by_owner, _ = edgar("4", "edgar_form4_feed.atom", keep="tracked_only", tracked={"PMCB"})
    assert by_owner.fetch(None) == []


def test_edgar_schedule_13d_is_about_the_subject_company():
    source, requests = edgar("SCHEDULE 13D", "edgar_sc13d_feed.atom", keep="all")
    items = source.fetch(None)
    assert [i.title for i in items] == [
        "SCHEDULE 13D/A (5%+ stake, activist) - ChronoScale Holdings Corp (CHRN)",
        "SCHEDULE 13D (5%+ stake, activist) - GLOBAL PAYMENTS INC (GPN)",
    ]
    assert items[1].raw["reported_by"] == ["GTCR W Aggregator LP"]
    assert items[1].raw["event_type_hint"] == "filing.institutional"
    assert "filed by: GTCR W Aggregator LP" in items[1].text
    assert requests[0].url.params["type"] == "SCHEDULE 13D"

    # Tracking the filer (Applied Digital) does not keep its filing about another company.
    filer, _ = edgar("SCHEDULE 13D", "edgar_sc13d_feed.atom", keep="tracked_only", tracked={"APLD"})
    assert filer.fetch(None) == []
    subject, _ = edgar(
        "SCHEDULE 13D", "edgar_sc13d_feed.atom", keep="tracked_only", tracked={"GPN"}
    )
    assert [i.symbols for i in subject.fetch(None)] == [["GPN"]]


def paged_edgar_router(fixture: str):
    """Serves the fixture's entries `count` at a time from `start`, like browse-edgar."""
    text = fixture_text(fixture, "latin-1")
    head, *entries = text.split("<entry>")
    entries = [e.replace("</feed>", "") for e in entries]

    def route(request: httpx.Request) -> httpx.Response:
        start = int(request.url.params.get("start", 0))
        count = int(request.url.params["count"])
        body = head + "".join("<entry>" + e for e in entries[start : start + count]) + "</feed>"
        return httpx.Response(200, content=body.encode("latin-1"))

    return route


def test_edgar_walks_pages_until_the_feed_the_cut_off_or_the_budget_ends():
    client, requests = client_for(paged_edgar_router("edgar_8k_feed.atom"))
    pauses: list[float] = []

    def source(**kwargs) -> EDGARFilingsSource:
        kwargs.setdefault("max_pages", 5)
        return EDGARFilingsSource(
            "8-K",
            UA,
            client=client,
            count=4,
            keep="all",
            tickers=TICKERS,
            sleep=pauses.append,
            **kwargs,
        )

    first = source()
    items = first.fetch(None)
    # 11 entries (one of them an 8-K12B) at 4 per page: three pages, the last one short.
    assert first.last_stats["pages"] == 3 and len(items) == 10
    assert [r.url.params.get("start") for r in requests] == [None, "4", "8"]
    assert pauses == [0.25, 0.25]  # paced between pages, never before the first

    # A second pass re-reads the same pages and emits the same items: same url + title ->
    # same content hash, so the service stores nothing twice (lessons/0022).
    again = source().fetch(None)
    assert [content_hash(i) for i in again] == [content_hash(i) for i in items]

    # `since` ends the walk on the page that reaches it; the page cap and a spent request
    # budget end it without an error, keeping what was read.
    requests.clear()
    cut_off = source().fetch(since=datetime(2026, 11, 20, 22, 0, tzinfo=UTC))
    assert len(cut_off) == 6 and len(requests) == 2
    capped = source(max_pages=1)
    assert len(capped.fetch(None)) == 4 and capped.last_stats["pages"] == 1
    budgeted = source(budget=RateBudget("edgar.8-K", per_minute=2))
    assert len(budgeted.fetch(None)) == 7 and budgeted.last_stats["pages"] == 2


def test_edgar_since_filter_applies_to_the_filing():
    source, _ = edgar("8-K", "edgar_8k_feed.atom", keep="all")
    newest = max(i.published_at for i in source.fetch(None))
    assert source.fetch(since=newest) == []
    assert len(source.fetch(since=newest - timedelta(minutes=10))) == 2


def test_edgar_build_all_wires_the_configured_rule():
    sources = edgar_source.build_all(SETTINGS, None)
    assert [s.form for s in sources] == [
        "8-K",
        "4",
        "10-K",
        "10-Q",
        "SCHEDULE 13D",  # 'SC 13D' has returned an empty feed since the form was renamed
        "companies",  # the per-company path (B63); 13F-HR and S-1 left the default
    ]
    first = sources[0]
    assert first._keep == "tracked_plus_critical" and first._max_pages == 4
    assert first._any_items == set(CRITICAL_8K_ITEMS)
    assert "NVDA" in first._tracked  # seed universes, no database needed
    assert all(s._tickers is first._tickers for s in sources)  # one shared ticker file

    custom = SETTINGS.model_copy(
        update={
            "edgar_keep": "ALL",
            "edgar_forms": "8-K, 4",
            "edgar_any_company_8k_items": "4.02",
            "edgar_max_pages": 2,
            "edgar_company_max_per_poll": 0,
        }
    )
    sources = edgar_source.build_all(custom, None)
    assert [s.name for s in sources] == ["edgar.8-K", "edgar.4"]
    assert sources[0]._keep == "all" and sources[0]._tracked == frozenset()
    assert sources[0]._any_items == {"4.02"} and sources[0]._max_pages == 2

    typo = SETTINGS.model_copy(update={"edgar_keep": "tracked"})
    assert edgar_source.build_all(typo, None)[0]._keep == "tracked_plus_critical"


# -------------------------------------------------------------------- GDELT
GDELT_LASTUPDATE = (
    "45783 62bb http://data.gdeltproject.org/gdeltv2/20261122010000.export.CSV.zip\n"
    "42116 490b http://data.gdeltproject.org/gdeltv2/20261122010000.mentions.CSV.zip\n"
    "2058014 8028 http://data.gdeltproject.org/gdeltv2/20261122010000.gkg.csv.zip\n"
)
MISSILE_URL = (
    "https://dailypioneer.com/world/ballistic-missile-attack-on-zelenskyys-hometown-kills-2"
)


def zipped(name: str, text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(name, text)
    return buf.getvalue()


def gdelt_router(export_text: str, gkg_text: str | None = None, gkg_status: int = 200):
    def route(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("lastupdate.txt"):
            return httpx.Response(200, text=GDELT_LASTUPDATE)
        if path.endswith(".export.CSV.zip"):
            return httpx.Response(200, content=zipped("slice.export.CSV", export_text))
        if path.endswith(".gkg.csv.zip"):
            if gkg_text is None or gkg_status != 200:
                return httpx.Response(gkg_status if gkg_status != 200 else 404)
            return httpx.Response(200, content=zipped("slice.gkg.csv", gkg_text))
        return httpx.Response(404)

    return route


def gdelt_fixture_source(gkg: bool = True, **kwargs) -> tuple[GDELTEventsSource, list]:
    router = gdelt_router(
        fixture_text("gdelt_export_slice.tsv"),
        fixture_text("gdelt_gkg_slice.tsv") if gkg else None,
    )
    client, requests = client_for(router)
    return GDELTEventsSource(client=client, **kwargs), requests


def test_gdelt_default_filter_keeps_interstate_conflict_with_real_headlines():
    source, requests = gdelt_fixture_source(actors="international")
    items = source.fetch(since=None)

    # 13 coded rows from 8 articles -> 4 items, titled with the article's own headline.
    assert [i.title for i in items] == [
        "Caribbean Photo of the Week: Cinnamon Bay in St John, USVI",  # a mis-coded row
        "Pakistan, Indonesia conclude a counter-terrorism exercise",
        "Ballistic missile attack on Zelenskyy's hometown kills 2",
        "Could a switched bag tag land you in prison?",  # coded New Zealand coerced Canada
    ]
    assert source.last_stats == {
        "rows": 13,
        "rows_passed": 5,
        "articles": 4,
        "already_stored": 0,
        "kept": 4,
        "gkg_headlines": 4,
    }
    missile = items[2]
    assert missile.url == MISSILE_URL
    assert missile.raw["coded_events"] == 2  # Russia->Ukraine and Ukraine->Russia rows
    assert missile.raw["cameo_title"] == "Ukrainian fought Bryansk (Kyiv, Kyyiv, Misto, Ukraine)"
    assert missile.raw["title_source"] == "gkg" and missile.raw["mentions"] == 8
    assert missile.raw["actor1_country"] == "UKR" and missile.raw["actor2_country"] == "RUS"
    assert missile.raw["root_code"] == "19" and missile.raw["event_type_hint"] == (
        "geopolitics.conflict"
    )
    assert missile.text == (
        "GDELT coded event: Ukrainian fought Bryansk (Kyiv, Kyyiv, Misto, Ukraine). CAMEO 190; "
        "goldstein -10.0; 8 mentions; avg tone -7.1; 2 coded events in this article; "
        "location Kyiv, Kyyiv, Misto, Ukraine; source dailypioneer.com"
    )
    assert missile.published_at == datetime(2026, 11, 22, 1, 0, tzinfo=UTC)
    # lastupdate + export + GKG: three requests, all https, inside the 6-a-minute budget.
    assert [r.url.path.rsplit(".", 3)[-3] for r in requests[1:]] == ["export", "gkg"]
    assert all(r.url.scheme == "https" for r in requests)


def test_gdelt_filter_thresholds_each_way():
    def titles(**kwargs) -> set[str]:
        source, _ = gdelt_fixture_source(**kwargs)
        return {i.title for i in source.fetch(None)}

    base = titles(actors="international")
    assert len(base) == 4

    # actors: one coded country is enough / no country needed.
    country = titles(actors="country")
    assert country - base == {
        "Iran's threats 'real and actionable': MP warns US must choose missiles or diplomacy",
        "Tarique Rahman takes an indirect swipe at India over Bangladesh violence",
    }
    anyone = titles(actors="any")
    assert anyone - country == {
        "Fire reported at Baytown ExxonMobil plant, air quality monitoring underway, officials say"
    }

    # CAMEO classes: root 05 (diplomatic cooperation) is out by default, in on request.
    assert "05" not in DEFAULT_ROOT_CODES
    with_05 = titles(actors="international", root_codes=DEFAULT_ROOT_CODES | {"05"})
    assert with_05 - base == {
        "Why China-Russia-U.S. summit hailed historic for world stability, peace--"
        "China Economic Net"
    }
    assert titles(actors="international", root_codes={"19"}) == {
        "Caribbean Photo of the Week: Cinnamon Bay in St John, USVI",
        "Ballistic missile attack on Zelenskyy's hometown kills 2",
    }

    # Mentions: the 2-mention Europe/Poland row of the missile article passes at 2 and
    # joins its article instead of becoming a second item.
    low, _ = gdelt_fixture_source(actors="international", min_mentions=2)
    low_items = low.fetch(None)
    assert {i.title for i in low_items} == base
    assert next(i for i in low_items if i.url == MISSILE_URL).raw["coded_events"] == 3
    assert titles(actors="international", min_mentions=9) == {
        "Caribbean Photo of the Week: Cinnamon Bay in St John, USVI"
    }

    # The cap per slice keeps the most-mentioned.
    assert titles(actors="any", max_items=1) == {
        "Tarique Rahman takes an indirect swipe at India over Bangladesh violence"
    }
    with pytest.raises(ValueError):
        GDELTEventsSource(actors="everyone")


def gdelt_row(event_id, actor1, code1, actor2, code2, root, mentions, url, day="20261122"):
    cols = [""] * 61
    cols[0], cols[1], cols[6], cols[7] = str(event_id), day, actor1, code1
    cols[16], cols[17] = actor2, code2
    cols[26], cols[28], cols[29], cols[30] = f"{root}0", root, "4", "-10.0"
    cols[31], cols[32], cols[33], cols[34] = str(mentions), "1", str(mentions), "-5.5"
    cols[52], cols[53] = "Kyiv, Kyyiv, Misto, Ukraine", "UP"
    cols[59], cols[60] = "20261122010000", url
    return "\t".join(cols)


SAME_DAY_ROWS = "\n".join(
    [
        gdelt_row(1, "RUSSIA", "RUS", "UKRAINE", "UKR", "19", 6, "https://a.example/kyiv-strike"),
        gdelt_row(2, "MOSCOW", "RUS", "KYIV", "UKR", "19", 20, "https://b.example/bridge-hit"),
        gdelt_row(3, "RUSSIAN", "RUS", "UKRAINIAN", "UKR", "19", 9, "https://c.example/drones"),
        # other direction, other class, other day: each is its own event
        gdelt_row(4, "UKRAINE", "UKR", "RUSSIA", "RUS", "19", 7, "https://d.example/refinery"),
        gdelt_row(5, "RUSSIA", "RUS", "UKRAINE", "UKR", "13", 5, "https://e.example/warning"),
        gdelt_row(
            6, "RUSSIA", "RUS", "UKRAINE", "UKR", "19", 5, "https://f.example/y", day="20261121"
        ),
    ]
)


def test_gdelt_same_actor_pair_class_and_day_collapse_into_one_item_with_a_count():
    client, _ = client_for(gdelt_router(SAME_DAY_ROWS))
    items = GDELTEventsSource(client=client, actors="international").fetch(None)

    assert [i.external_id for i in items] == ["2", "4", "5", "6"]  # most-mentioned first
    lead = items[0]
    assert lead.url == "https://b.example/bridge-hit"
    assert lead.raw["same_event_articles"] == 3 and lead.raw["event_mentions"] == 35
    assert "3 articles on this actor pair and event class" in lead.text
    assert all(i.raw["same_event_articles"] == 1 for i in items[1:])

    client, _ = client_for(gdelt_router(SAME_DAY_ROWS))
    loose = GDELTEventsSource(client=client, actors="international", dedupe=False).fetch(None)
    assert [i.external_id for i in loose] == ["2", "3", "4", "1", "5", "6"]


def test_gdelt_repeat_passes_over_one_slice_emit_identical_items():
    first, _ = gdelt_fixture_source(actors="international")
    second, _ = gdelt_fixture_source(actors="international")
    assert [content_hash(i) for i in first.fetch(None)] == [
        content_hash(i) for i in second.fetch(None)
    ]


def test_gdelt_headline_fallbacks_without_the_gkg_file():
    # GKG missing (404): the URL's last segment when it reads as words, else the coded line.
    source, requests = gdelt_fixture_source(gkg=False, actors="international", root_codes={"05"})
    (item,) = source.fetch(None)
    assert (
        item.title == "Chinese engaged in diplomatic cooperation Russian (Moscow, Moskva, Russia)"
    )
    assert item.raw["title_source"] == "cameo" and source.last_stats["gkg_headlines"] == 0
    assert len(requests) == 3  # it asked for the GKG file once and carried on

    source, _ = gdelt_fixture_source(gkg=False, actors="international")
    by_url = {i.url: i for i in source.fetch(None)}
    assert by_url[MISSILE_URL].title == "Ballistic missile attack on zelenskyys hometown kills"
    assert by_url[MISSILE_URL].raw["title_source"] == "url"

    # headlines off: the GKG file is not requested at all.
    source, requests = gdelt_fixture_source(actors="international", headlines=False)
    assert all(i.raw["title_source"] in ("url", "cameo") for i in source.fetch(None))
    assert len(requests) == 2

    # A corrupt GKG file costs the headlines, not the slice.
    client, _ = client_for(
        lambda req: (
            httpx.Response(200, content=b"not a zip")
            if req.url.path.endswith(".gkg.csv.zip")
            else gdelt_router(fixture_text("gdelt_export_slice.tsv"))(req)
        )
    )
    assert len(GDELTEventsSource(client=client, actors="international").fetch(None)) == 4


def gkg_line(url: str, title_xml: str) -> str:
    cols = [""] * 27
    cols[4] = url
    cols[26] = f"<PAGE_LINKS>https://x.example</PAGE_LINKS><PAGE_TITLE>{title_xml}</PAGE_TITLE>"
    return "\t".join(cols)


def test_gdelt_headline_text_is_cleaned_and_capped():
    url = "https://a.example/kyiv-strike"
    row = gdelt_row(1, "RUSSIA", "RUS", "UKRAINE", "UKR", "19", 6, url)

    def headline(title_xml: str) -> str:
        client, _ = client_for(gdelt_router(row, gkg_line(url, title_xml)))
        (item,) = GDELTEventsSource(client=client, actors="international").fetch(None)
        return item.title

    capped = headline("Kyiv &amp; Kharkiv hit &lt;b&gt;overnight&lt;/b&gt; " + "x" * 400)
    assert capped.startswith("Kyiv & Kharkiv hit overnight xxx") and len(capped) == 300
    # A page that escaped its own title once more must not leave a literal tag behind.
    twice = headline(
        "Kyiv &amp;amp; Kharkiv hit &amp;lt;b&amp;gt;overnight&amp;lt;/b&amp;gt; again"
    )
    assert twice == "Kyiv & Kharkiv hit overnight again"
    assert "<" not in capped + twice


@pytest.mark.parametrize(
    "title,url,expected",
    [
        (
            "Russian missile hits Poland as allies hold exercise, says Tusk - "
            "The Trussville Tribune",
            "https://www.trussvilletribune.com/2026/11/20/x",
            "Russian missile hits Poland as allies hold exercise, says Tusk",
        ),
        (
            "Russian cargo ship ablaze in Baltic Sea after drone strike \u2013 Ya Libnan",
            "https://yalibnan.com/2026/11/21/x",
            "Russian cargo ship ablaze in Baltic Sea after drone strike",
        ),
        (
            "Bahrain condemns continued Houthi attacks on Saudi Arabia | The Peninsula Qatar",
            "https://thepeninsulaqatar.com/article/x",
            "Bahrain condemns continued Houthi attacks on Saudi Arabia",
        ),
        # the tail is not the site: left alone
        (
            "Ukraine - the view from Kyiv on a long night",
            "https://www.bbc.com/news/x",
            "Ukraine - the view from Kyiv on a long night",
        ),
        # too little headline would remain: left alone
        ("Top stories - POLITICO", "https://www.politico.eu/x", "Top stories - POLITICO"),
    ],
)
def test_gdelt_headline_drops_a_trailing_site_name_that_matches_the_host(title, url, expected):
    from sova.ingestion.news.gdelt_source import _clean_headline

    assert _clean_headline(title, url) == expected


@pytest.mark.parametrize(
    "url,expected",
    [
        (
            "https://www.hindustantimes.com/world-news/russia-opens-terrorism-case-over-"
            "ukrainian-attack-101762.html",
            "Russia opens terrorism case over ukrainian attack",
        ),
        ("https://x.example/a/four_words_in_slug/", "Four words in slug"),
        ("http://en.ce.cn/main/latest/202611/t20261122_3301751.shtml", None),  # an id
        ("https://sana.sy/en/syria/2358547/", None),
        ("https://x.example/three-word-slug", None),
        ("https://x.example/", None),
        (None, None),
    ],
)
def test_gdelt_headline_from_url(url, expected):
    assert _headline_from_url(url) == expected


def test_gdelt_build_all_wires_the_configured_filter():
    (source,) = gdelt_source.build_all(SETTINGS, None)
    assert source._root_codes == {"13", "15", "16", "17", "19", "20"}
    assert source._actors == "international" and source._min_mentions == 5
    assert source._dedupe is True and source._headlines is True and source._max_items == 40

    custom = SETTINGS.model_copy(
        update={
            "gdelt_root_codes": "5, 19, 99, x",
            "gdelt_actors": "Country",
            "gdelt_min_mentions": 10,
            "gdelt_dedupe": False,
            "gdelt_headlines": False,
            "gdelt_max_items": 15,
        }
    )
    (source,) = gdelt_source.build_all(custom, None)
    assert source._root_codes == {"05", "19"} and source._actors == "country"
    assert (source._min_mentions, source._dedupe, source._headlines, source._max_items) == (
        10,
        False,
        False,
        15,
    )
    typo = SETTINGS.model_copy(update={"gdelt_actors": "intl", "gdelt_root_codes": ""})
    (source,) = gdelt_source.build_all(typo, None)
    assert source._actors == "international" and source._root_codes == DEFAULT_ROOT_CODES


def test_fixture_rows_are_real_shapes():
    """Guards the fixtures themselves: 61-column export rows, 27-column GKG rows."""
    export = fixture_text("gdelt_export_slice.tsv").splitlines()
    assert len(export) == 13 and all(len(line.split("\t")) == 61 for line in export)
    gkg = fixture_text("gdelt_gkg_slice.tsv").splitlines()
    assert len(gkg) == 8 and all(len(line.split("\t")) == 27 for line in gkg)
    assert all(re.search(r"<PAGE_TITLE>.+</PAGE_TITLE>", line) for line in gkg)


# ------------------------------------------------- through the ingestion service
@requires_db
def test_edgar_filing_reaches_the_graph_with_its_instrument_and_repeats_add_nothing(db_session):
    """Fixture feed -> adapter -> ingest_source in a rolled-back transaction. The tracked
    set is read from the database, the document carries ticker and items, the event links
    the instrument, and a second pass over the same feed stores nothing (lessons/0022)."""
    import uuid

    from sqlalchemy import select

    from sova.ingestion.news.service import ingest_source
    from sova.models import Claim, Document, Event, Instrument, Source
    from sova.providers.base import NewsSource, SourceCheck

    nonce = uuid.uuid4().hex[:8]
    symbol = f"ZQ{nonce[:6].upper()}"
    db_session.add(Instrument(symbol=symbol, exchange="TEST", asset_class="equity"))
    db_session.flush()
    assert symbol in tracked_symbols(db_session)
    # Bank of America's CIK in the fixture feed maps to the test's own instrument.
    tickers = CompanyTickers({70858: [symbol]})
    inner, _ = edgar(
        "8-K",
        "edgar_8k_feed.atom",
        keep="tracked_plus_critical",
        tracked=tracked_symbols(db_session),
        tickers=tickers,
    )

    class Nonced(NewsSource):
        """Same items, with a per-test URL and title so the live dev database (which may
        hold the real filing) never makes them duplicates (lessons/0008)."""

        name = f"edgar.test.{nonce}"
        kind = "edgar"

        def fetch(self, since, limit=100):
            items = inner.fetch(since, limit)
            for item in items:
                item.url = f"{item.url}?t={nonce}"
                item.title = f"{item.title} {nonce}"
            return items

        def check(self):
            return SourceCheck(self.name, True, "fixture")

    source = Nonced()
    stats = ingest_source(db_session, source)
    assert (stats.fetched, stats.new_documents, stats.new_events) == (1, 1, 1)
    assert stats.linked_instruments == 1 and stats.errors == []

    row = db_session.execute(select(Source).where(Source.name == source.name)).scalar_one()
    doc = db_session.execute(select(Document).where(Document.source_id == row.id)).scalar_one()
    assert doc.title == f"8-K (5.03 bylaws/fiscal year) - BANK OF AMERICA CORP ({symbol}) {nonce}"
    assert doc.raw["symbols"] == [symbol] and doc.raw["items"] == ["5.03", "9.01"]
    assert doc.raw["keep_reason"] == "tracked" and doc.raw["cik"] == "0000070858"
    event = db_session.execute(
        select(Event).join(Claim, Claim.event_id == Event.id).where(Claim.document_id == doc.id)
    ).scalar_one()
    assert event.title == doc.title and event.summary.startswith("BANK OF AMERICA CORP")

    again = ingest_source(db_session, source)
    assert (again.fetched, again.new_documents, again.duplicates) == (1, 0, 1)


# ------------------------------------------------ review fixes (2026-11-22, second pass)
def test_gdelt_corrupt_gkg_stream_costs_only_the_headlines():
    """A GKG zip whose directory is intact but whose deflate stream is damaged raises
    zlib.error (not BadZipFile) while it is read; the slice must still be ingested."""
    import zlib

    from sova.ingestion.news.gdelt_source import _gkg_titles

    good = zipped("slice.gkg.csv", fixture_text("gdelt_gkg_slice.tsv") * 40)
    middle = len(good) // 2
    corrupt = (
        good[:middle] + bytes(b ^ 0xFF for b in good[middle : middle + 64]) + good[middle + 64 :]
    )
    with pytest.raises((zlib.error, zipfile.BadZipFile, EOFError)) as raised:
        _gkg_titles(corrupt, {MISSILE_URL})
    assert not isinstance(raised.value, SourceUnavailable)

    export = fixture_text("gdelt_export_slice.tsv")

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".gkg.csv.zip"):
            return httpx.Response(200, content=corrupt)
        return gdelt_router(export)(request)

    client, _ = client_for(route)
    source = GDELTEventsSource(client=client, actors="international")
    items = source.fetch(None)
    assert len(items) == 4 and source.last_stats["gkg_headlines"] == 0
    assert {i.raw["title_source"] for i in items} <= {"url", "cameo"}


def test_gdelt_article_already_stored_is_not_emitted_again():
    source, requests = gdelt_fixture_source(actors="international", known_urls={MISSILE_URL})
    items = source.fetch(None)
    assert MISSILE_URL not in {i.url for i in items} and len(items) == 3
    assert source.last_stats["already_stored"] == 1

    # Everything stored: nothing is emitted and the GKG file is not even requested.
    everything, requests = gdelt_fixture_source(
        actors="international", known_urls={i.url for i in items} | {MISSILE_URL}
    )
    assert everything.fetch(None) == [] and len(requests) == 2


def edgar_page_failing_router(fixture: str, fail_from_start: int):
    inner = paged_edgar_router(fixture)

    def route(request: httpx.Request):
        if int(request.url.params.get("start", 0)) >= fail_from_start:
            return httpx.ReadTimeout("The read operation timed out", request=request)
        return inner(request)

    return route


def test_edgar_page_failure_mid_walk_keeps_the_pages_already_read():
    client, requests = client_for(edgar_page_failing_router("edgar_8k_feed.atom", 8))
    source = EDGARFilingsSource(
        "8-K",
        UA,
        client=client,
        count=4,
        keep="all",
        tickers=TICKERS,
        max_pages=5,
        sleep=lambda _s: None,
    )
    items = source.fetch(None)
    # pages one and two were read (8 entries, one an 8-K12B); page three timed out
    assert len(items) == 7 and len(requests) == 3
    assert source.last_stats["pages"] == 2 and source.last_stats["partial"] == 1

    # The first page failing is still a failed source: there is nothing to keep.
    client, _ = client_for(edgar_page_failing_router("edgar_8k_feed.atom", 0))
    with pytest.raises(SourceUnavailable):
        EDGARFilingsSource("8-K", UA, client=client, keep="all", tickers=TICKERS).fetch(None)


def test_edgar_walk_resumes_from_the_overlap_before_the_last_successful_ingest():
    client, requests = client_for(paged_edgar_router("edgar_8k_feed.atom"))

    def pages(resume_from, since=None) -> int:
        requests.clear()
        source = EDGARFilingsSource(
            "8-K",
            UA,
            client=client,
            count=4,
            keep="all",
            tickers=TICKERS,
            max_pages=5,
            sleep=lambda _s: None,
            resume_from=resume_from,
        )
        source.fetch(since)
        return source.last_stats["pages"]

    assert pages(None) == 3  # no earlier ingest known: to the end of the feed
    # page one's oldest entry is 22:13:27, page two's 21:45:43 (UTC)
    assert pages(datetime(2026, 11, 20, 22, 14, tzinfo=UTC)) == 1
    assert pages(datetime(2026, 11, 20, 22, 0, tzinfo=UTC)) == 2
    assert pages(datetime(2026, 11, 19, tzinfo=UTC)) == 3
    # the later of `since` and the resume point ends the walk
    assert (
        pages(datetime(2026, 11, 19, tzinfo=UTC), datetime(2026, 11, 20, 22, 14, tzinfo=UTC)) == 1
    )


def test_edgar_filing_already_stored_is_not_emitted_again():
    first, _ = edgar("8-K", "edgar_8k_feed.atom", keep="tracked_only", tracked={"BAC", "AMD"})
    bank, amd = first.fetch(None)
    # The accession id is the identity, whatever title the stored document has.
    again, _ = edgar(
        "8-K",
        "edgar_8k_feed.atom",
        keep="tracked_only",
        tracked={"BAC", "AMD"},
        known_ids={bank.external_id},
    )
    assert [i.symbols for i in again.fetch(None)] == [["AMD"]]
    assert again.last_stats["already_stored"] == 1 and again.last_stats["kept"] == 1
    assert amd.external_id.startswith("urn:tag:sec.gov,2008:accession-number=")


def test_edgar_co_registrant_filing_is_judged_by_its_tracked_company():
    """Real 8-Ks filed jointly by a listed parent and its unlisted utility subsidiary (one
    accession number, two (Filer) entries)."""
    text = fixture_text("edgar_8k_coregistrants.atom", "latin-1")
    head, *entries = text.split("<entry>")
    entries = [e.replace("</feed>", "") for e in entries]
    # as the feed listed them: parent first. Reversed: the unlisted subsidiary first.
    orders = {"feed": entries, "subsidiary first": [entries[1], entries[0], entries[3], entries[2]]}
    for label, ordered in orders.items():
        body = (head + "".join("<entry>" + e for e in ordered) + "</feed>").encode("latin-1")
        client, _ = client_for(lambda _req, body=body: httpx.Response(200, content=body))
        source = EDGARFilingsSource(
            "8-K", UA, client=client, keep="tracked_only", tracked={"EVRG"}, tickers=TICKERS
        )
        items = source.fetch(None)
        assert [i.title for i in items] == ["8-K (8.01 other events) - Evergy, Inc. (EVRG)"], label
        assert items[0].raw["co_registrants"] == ["EVERGY METRO, INC."]
        assert items[0].raw["cik"] == "0001711269" and "/data/1711269/" in items[0].url
        assert "co-registrants: EVERGY METRO, INC." in items[0].text
        assert source.last_stats["filings"] == 2 and source.last_stats["dropped"] == 1
        # the untracked pair is named after its listed company either way
        assert source.last_dropped == [
            "8-K (5.02 officer/director change; 5.03 bylaws/fiscal year) - "
            "Southwest Gas Holdings, Inc. (SWX)"
        ], label


def test_edgar_keep_all_needs_no_ticker_file_and_check_reports_its_age(tmp_path):
    feed = fixture_text("edgar_8k_feed.atom", "latin-1").encode("latin-1")

    def route(request: httpx.Request) -> httpx.Response:
        if "company_tickers" in request.url.path:
            return httpx.Response(503)
        return httpx.Response(200, content=feed)

    client, _ = client_for(route)
    missing = TickerDirectory(UA, tmp_path / "none.json", client=client)
    source = EDGARFilingsSource("8-K", UA, client=client, keep="all", tickers=missing)
    items = source.fetch(None)
    assert len(items) == 10 and all(i.symbols == [] for i in items)
    assert items[0].title == "8-K (2.02 results) - SUNation Energy, Inc."

    strict = EDGARFilingsSource("8-K", UA, client=client, keep="tracked_only", tickers=missing)
    assert "ticker file not downloaded yet" in strict.check().detail

    cache = tmp_path / "tickers.json"
    cache.write_text(fixture_text("sec_company_tickers.json"))
    fresh = TickerDirectory(UA, cache, client=client)
    assert fresh.describe() == "ticker file 0 h old"
    three_days = datetime.now(UTC).timestamp() - 3 * 86400
    os.utime(cache, (three_days, three_days))
    stale = EDGARFilingsSource("8-K", UA, client=client, keep="tracked_only", tickers=fresh)
    check = stale.check()
    assert check.ok and "ticker file STALE (3.0 d old" in check.detail
    assert "ticker" not in source.check().detail  # keep=all does not depend on the file


@requires_db
def test_build_all_reads_what_is_stored_before_any_request(db_session):
    """`stored.py` against the database: accession ids / article URLs of recent documents
    and each form's last successful ingest reach the adapters through build_all."""
    import uuid

    from sova.ingestion.news.edgar_source import WALK_OVERLAP_H
    from sova.ingestion.news.stored import last_fetch_times, stored_external_ids, stored_urls
    from sova.models import Document, Source

    nonce = uuid.uuid4().hex[:8]
    form = f"X{nonce}"
    fetched_at = datetime(2026, 11, 21, 22, 0, 3, tzinfo=UTC)
    edgar_row = Source(
        kind="edgar", name=f"edgar.{form}", config={"last_fetch_at": fetched_at.isoformat()}
    )
    gdelt_row_ = Source(kind="gdelt", name=f"gdelt.test.{nonce}", config={"last_fetch_at": "junk"})
    db_session.add_all([edgar_row, gdelt_row_])
    db_session.flush()
    accession = f"urn:tag:sec.gov,2008:accession-number={nonce}"
    url = f"https://news.example/{nonce}/article"
    old = datetime.now(UTC) - timedelta(days=30)
    db_session.add_all(
        [
            # stored before B58 under the old title: same accession id
            Document(
                source_id=edgar_row.id,
                external_id=accession,
                title="8-K - OLD TITLE (Filer)",
                url=f"https://sec.example/{nonce}",
                content_hash=f"a{nonce}",
                raw={},
            ),
            Document(
                source_id=gdelt_row_.id,
                external_id="1",
                title="X fought Y",
                url=url,
                content_hash=f"b{nonce}",
                raw={},
            ),
            Document(
                source_id=gdelt_row_.id,
                external_id="2",
                title="old",
                url=url + "/old",
                content_hash=f"c{nonce}",
                raw={},
                fetched_at=old,
            ),
        ]
    )
    db_session.flush()

    assert accession in stored_external_ids(db_session, "edgar")
    assert accession not in stored_external_ids(db_session, "gdelt")
    urls = stored_urls(db_session, "gdelt")
    assert url in urls and url + "/old" not in urls  # outside the look-back window
    times = last_fetch_times(db_session, "edgar")
    assert times[f"edgar.{form}"] == fetched_at
    assert f"gdelt.test.{nonce}" not in last_fetch_times(db_session, "gdelt")  # unparseable
    assert stored_urls(None, "gdelt") == frozenset() and last_fetch_times(None, "edgar") == {}

    settings = SETTINGS.model_copy(update={"edgar_forms": f"{form},Y{nonce}"})
    known, unknown, companies = edgar_source.build_all(settings, db_session)
    assert accession in companies._known_ids  # the per-company path reads the same snapshot
    assert accession in known._known_ids
    assert known._resume_from == fetched_at - timedelta(hours=WALK_OVERLAP_H)
    assert unknown._resume_from is None  # a form never ingested walks its full depth
    (gdelt,) = gdelt_source.build_all(SETTINGS, db_session)
    assert url in gdelt._known_urls


@requires_db
def test_gdelt_same_slice_with_and_without_gkg_stores_one_document(db_session):
    """Pass one reads the GKG headline; pass two finds the GKG file missing and would title
    the article from its URL. The article is stored once (the sources are rebuilt per pass,
    as the news job does)."""
    import uuid

    from sqlalchemy import func, select

    from sova.ingestion.news.service import ingest_source
    from sova.ingestion.news.stored import stored_urls
    from sova.models import Document, Source

    nonce = uuid.uuid4().hex[:8]
    url = f"https://news.example/{nonce}/drone-strike-sets-cargo-ship-ablaze-in-baltic"
    row = gdelt_row(900, "RUSSIA", "RUS", "FINLAND", "FIN", "19", 9, url)
    gkg = gkg_line(url, f"Cargo ship ablaze in Baltic after drone strike {nonce} - Example News")

    def build(with_gkg: bool) -> GDELTEventsSource:
        client, _ = client_for(gdelt_router(row, gkg if with_gkg else None))
        source = GDELTEventsSource(
            client=client, actors="international", known_urls=stored_urls(db_session, "gdelt")
        )
        source.name = f"gdelt.test.{nonce}"
        return source

    first = ingest_source(db_session, build(with_gkg=True))
    assert (first.fetched, first.new_documents) == (1, 1)
    second_source = build(with_gkg=False)
    second = ingest_source(db_session, second_source)
    assert (second.fetched, second.new_documents) == (0, 0)
    assert second_source.last_stats["already_stored"] == 1

    source_id = db_session.execute(
        select(Source.id).where(Source.name == f"gdelt.test.{nonce}")
    ).scalar_one()
    stored = db_session.execute(
        select(func.count()).select_from(Document).where(Document.source_id == source_id)
    ).scalar_one()
    assert stored == 1
    title = db_session.execute(
        select(Document.title).where(Document.source_id == source_id)
    ).scalar_one()
    # (the trailing site name matched the host and was cut)
    assert title == f"Cargo ship ablaze in Baltic after drone strike {nonce}"
