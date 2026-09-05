"""Offline tests for the Phase 1 news/OSINT adapters.

Everything runs against httpx.MockTransport or injected fetch functions: no
database, no network. Payloads mirror live responses captured 2026-09-05.
"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from sova.config import Settings
from sova.ingestion.news import (
    _common,
    alphavantage_news,
    congress_source,
    edgar_source,
    gdelt_source,
    marketaux_source,
    massive_news,
    tiingo_news,
    yfinance_news,
)
from sova.ingestion.news.alphavantage_news import AlphaVantageNewsSource
from sova.ingestion.news.congress_source import CongressTradesSource
from sova.ingestion.news.edgar_source import DEFAULT_FORMS, EDGARFilingsSource
from sova.ingestion.news.gdelt_source import GDELTEventsSource
from sova.ingestion.news.marketaux_source import MarketauxSource
from sova.ingestion.news.massive_news import MassiveNewsSource
from sova.ingestion.news.tiingo_news import TiingoNewsSource
from sova.ingestion.news.yfinance_news import YFinanceTickerNewsSource
from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import SourceUnavailable

SETTINGS = Settings(_env_file=None)
NOW = datetime(2026, 9, 5, 10, 45, tzinfo=UTC)


# ----------------------------------------------------------------- helpers
class Recorder:
    """MockTransport handler: records requests, serves canned responses."""

    def __init__(self, router):
        self.router = router
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        result = self.router(request)
        if isinstance(result, Exception):
            raise result
        return result


def client_for(router) -> tuple[httpx.Client, Recorder]:
    recorder = Recorder(router)
    return httpx.Client(transport=httpx.MockTransport(recorder)), recorder


def json_client(payload, status: int = 200) -> tuple[httpx.Client, Recorder]:
    return client_for(lambda _req: httpx.Response(status, json=payload))


def exhausted_budget(name: str) -> RateBudget:
    return RateBudget(name, per_minute=0)


# ------------------------------------------------------------------ _common
def test_clean_text_strips_html_unescapes_and_caps():
    dirty = "<p>Crude &amp; gas <b>spike</b></p>\n\n<script>alert(1)</script>" + "x" * 5000
    cleaned = _common.clean_text(dirty)
    assert cleaned.startswith("Crude & gas spike alert(1) x")
    assert "<" not in cleaned
    assert len(cleaned) == 4000
    assert _common.clean_text("   ") is None
    assert _common.clean_url("javascript:alert(1)") is None
    assert _common.clean_url(" https://ok.example/a ") == "https://ok.example/a"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-09-04T17:25:28-04:00", datetime(2026, 9, 4, 21, 25, 28, tzinfo=UTC)),
        ("2026-09-05T10:00:00.000000Z", datetime(2026, 9, 5, 10, 0, tzinfo=UTC)),
        ("2026-09-05T10:00:00", datetime(2026, 9, 5, 10, 0, tzinfo=UTC)),
        (1757066400, datetime(2025, 9, 5, 10, 0, tzinfo=UTC)),
        ("1757066400000", datetime(2025, 9, 5, 10, 0, tzinfo=UTC)),
        ("not a date", None),
        (None, None),
    ],
)
def test_parse_utc_variants(value, expected):
    assert _common.parse_utc(value) == expected


# -------------------------------------------------------------------- GDELT
GDELT_LASTUPDATE = (
    "50115 ecf8 http://data.gdeltproject.org/gdeltv2/20260905104500.export.CSV.zip\n"
    "64184 7bbf http://data.gdeltproject.org/gdeltv2/20260905104500.mentions.CSV.zip\n"
    "3419399 1b86 http://data.gdeltproject.org/gdeltv2/20260905104500.gkg.csv.zip\n"
)


def gdelt_row(event_id, actor1, actor2, root, quad, mentions, url="https://news.example/a"):
    cols = [""] * 61
    cols[0], cols[1], cols[6], cols[16] = str(event_id), "20260905", actor1, actor2
    cols[26], cols[28], cols[29], cols[30] = f"{root}3", root, str(quad), "-7.0"
    cols[31], cols[32], cols[33], cols[34] = str(mentions), "3", str(mentions), "-4.25"
    cols[52], cols[53], cols[56], cols[57] = "Gaza Strip", "GZ", "31.425074", "34.373398"
    cols[59], cols[60] = "20260905104500", url
    return "\t".join(cols)


def gdelt_zip(rows: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("20260905104500.export.CSV", "\n".join(rows) + "\n")
    return buf.getvalue()


def gdelt_router(zip_bytes: bytes):
    def route(request: httpx.Request):
        if request.url.path.endswith("lastupdate.txt"):
            return httpx.Response(200, text=GDELT_LASTUPDATE)
        if request.url.path.endswith(".export.CSV.zip"):
            return httpx.Response(200, content=zip_bytes)
        return httpx.Response(404)

    return route


# Filter semantics since B58 (2026-11-22): CAMEO root class in the keep set (13, 15, 16, 17,
# 19, 20) and enough mentions; one item per article URL. tests/test_news_filters.py covers
# the thresholds, the de-duplication and the GKG headlines on rows cut from a real slice.
GDELT_ROWS = [
    gdelt_row(1001, "ISRAEL", "WEST BANK", "19", 4, 12),  # fight -> kept
    gdelt_row(1002, "UNITED STATES", "CHINA", "17", 4, 6, url="https://news.example/b"),  # kept
    gdelt_row(1003, "FRANCE", "GERMANY", "01", 1, 40),  # statement -> dropped
    gdelt_row(1004, "", "PROTESTER", "14", 3, 2),  # protest class, too few mentions -> dropped
    gdelt_row(1005, "UNITED STATES", "CHINA", "05", 1, 60),  # diplomatic cooperation -> dropped
    "short\trow",  # malformed -> dropped
]


def test_gdelt_parses_filters_and_ranks_events():
    client, recorder = client_for(gdelt_router(gdelt_zip(GDELT_ROWS)))
    source = GDELTEventsSource(client=client)
    items = source.fetch(since=None)

    assert [i.external_id for i in items] == ["1001", "1002"]  # sorted by mentions desc
    first = items[0]
    # this router serves no GKG file and the URL has no headline in it: the coded sentence
    assert first.title == "Israel fought West Bank (Gaza Strip)"
    assert first.raw["title_source"] == "cameo" and first.raw["cameo_title"] == first.title
    assert first.url == "https://news.example/a"
    assert first.published_at == datetime(2026, 9, 5, 10, 45, tzinfo=UTC)
    assert first.raw["lat"] == pytest.approx(31.425074)
    assert first.raw["lon"] == pytest.approx(34.373398)
    assert first.raw["goldstein"] == -7.0 and first.raw["tone"] == pytest.approx(-4.25)
    assert first.raw["mentions"] == 12 and first.raw["country"] == "GZ"
    assert first.raw["event_code"] == "193" and first.raw["quad_class"] == 4
    assert items[1].title.startswith("United States coerced China")
    # http:// links inside lastupdate.txt are rewritten to https://
    assert all(req.url.scheme == "https" for req in recorder.requests)


def test_gdelt_since_filter_and_limit():
    client, _ = client_for(gdelt_router(gdelt_zip(GDELT_ROWS)))
    source = GDELTEventsSource(client=client)
    assert source.fetch(since=NOW) == []  # slice ts == since -> nothing newer
    assert len(source.fetch(since=NOW - timedelta(minutes=15), limit=1)) == 1


def test_gdelt_check_fetches_only_lastupdate():
    client, recorder = client_for(gdelt_router(gdelt_zip(GDELT_ROWS)))
    result = GDELTEventsSource(client=client).check()
    assert result.ok and "20260905104500.export.CSV.zip" in result.detail
    assert len(recorder.requests) == 1


def test_gdelt_budget_exhaustion_and_network_error():
    client, _ = client_for(gdelt_router(gdelt_zip(GDELT_ROWS)))
    with pytest.raises(BudgetExhausted):
        GDELTEventsSource(client=client, budget=exhausted_budget("gdelt")).fetch(None)

    broken, _ = client_for(lambda req: httpx.ConnectError("refused", request=req))
    with pytest.raises(SourceUnavailable):
        GDELTEventsSource(client=broken).fetch(None)
    assert GDELTEventsSource(client=broken).check().ok is False


def test_gdelt_build_all():
    sources = gdelt_source.build_all(SETTINGS, None)
    assert [(s.name, s.kind) for s in sources] == [("gdelt", "gdelt")]


# -------------------------------------------------------------------- EDGAR
def edgar_entry(form: str, company: str, cik: str, accession: str, updated: str, summary: str):
    href = (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
        f"{accession.replace('-', '')}/{accession}-index.htm"
    )
    return f"""<entry>
<title>{form} - {company} ({cik}) (Filer)</title>
<link rel="alternate" type="text/html" href="{href}"/>
<summary type="html">{summary}</summary>
<updated>{updated}</updated>
<category scheme="https://www.sec.gov/" label="form type" term="{form}"/>
<id>urn:tag:sec.gov,2008:accession-number={accession}</id>
</entry>"""


EDGAR_ATOM = (
    '<?xml version="1.0" encoding="ISO-8859-1" ?>\n'
    '<feed xmlns="http://www.w3.org/2005/Atom">\n'
    "<title>Latest Filings - Sat, 05 Sep 2026 06:35:43 EDT</title>\n"
    "<updated>2026-09-05T06:35:43-04:00</updated>\n"
    + edgar_entry(
        "4",
        "Smith John",
        "0001472091",
        "0001140361-26-035809",
        "2026-09-04T17:25:28-04:00",
        " &lt;b&gt;Filed:&lt;/b&gt; 2026-09-04 &lt;b&gt;AccNo:&lt;/b&gt; 0001140361-26-035809"
        " &lt;br&gt;Item 1.01: Entry into a Material Definitive Agreement",
    )
    + edgar_entry(
        "4/A",
        "Greenland Mines Ltd",
        "0001907223",
        "0001213900-26-097770",
        "2026-09-03T09:00:00-04:00",
        "amendment",
    )
    + edgar_entry(
        "424B2",
        "Some Bank",
        "0000019617",
        "0000019617-26-000001",
        "2026-09-04T18:00:00-04:00",
        "prospectus (prefix-matched by EDGAR, must be dropped)",
    )
    + "</feed>\n"
)


def edgar_client(status: int = 200):
    return client_for(lambda _req: httpx.Response(status, content=EDGAR_ATOM.encode("latin-1")))


def test_edgar_parses_atom_entries_exactly_for_form():
    client, recorder = edgar_client()
    source = EDGARFilingsSource("4", "Sova test contact@example.com", client=client)
    items = source.fetch(since=None)

    assert [i.raw["form"] for i in items] == ["4", "4/A"]  # 424B2 filtered out
    item = items[0]
    # Constructed directly the source keeps everything; with no ticker file there is no
    # symbol. The keep/drop rule, tickers and 8-K items: tests/test_news_filters.py.
    assert item.title == "Form 4 (insider transaction) - Smith John"
    assert item.url.endswith("/0001140361-26-035809-index.htm")
    assert item.published_at == datetime(2026, 9, 4, 21, 25, 28, tzinfo=UTC)
    assert item.external_id == "urn:tag:sec.gov,2008:accession-number=0001140361-26-035809"
    assert item.raw == {
        "form": "4",
        "cik": "0001472091",
        "accession": "0001140361-26-035809",
        "role": "Filer",
        "company": "Smith John",
        "tickers": [],
        "tracked": False,
        "items": [],
        "item_labels": {},
        "event_type_hint": "filing.insider",
        "keep_reason": "all",
    }
    assert item.text == (
        "Smith John: SEC Form 4 (insider transaction) filed 2026-09-04. "
        "accession 0001140361-26-035809"
    )
    assert item.symbols == []
    request = recorder.requests[0]
    assert request.headers["User-Agent"] == "Sova test contact@example.com"
    assert request.url.params["type"] == "4" and request.url.params["output"] == "atom"


def test_edgar_since_filter_and_forbidden():
    client, _ = edgar_client()
    source = EDGARFilingsSource("4", "ua", client=client)
    newer = source.fetch(since=datetime(2026, 9, 4, tzinfo=UTC))
    assert [i.raw["form"] for i in newer] == ["4"]

    denied, _ = edgar_client(status=403)  # SEC's answer to a missing User-Agent
    with pytest.raises(SourceUnavailable):
        EDGARFilingsSource("4", "ua", client=denied).fetch(None)
    assert EDGARFilingsSource("4", "ua", client=denied).check().ok is False


def test_edgar_build_all_one_source_per_form():
    sources = edgar_source.build_all(SETTINGS, None)
    # one feed per form, then the per-company path (B63; tests/test_edgar_companies.py)
    assert [s.name for s in sources] == [*(f"edgar.{f}" for f in DEFAULT_FORMS), "edgar.companies"]
    assert {s.kind for s in sources} == {"edgar"}
    assert sources[0]._headers["User-Agent"] == SETTINGS.edgar_user_agent


# ----------------------------------------------------------------- Congress
def clerk_member(prefix, first, last, suffix, ftype, district, filed, doc_id):
    return (
        f"  <Member>\n    <Prefix>{prefix}</Prefix>\n    <Last>{last}</Last>\n"
        f"    <First>{first}</First>\n    <Suffix>{suffix}</Suffix>\n"
        f"    <FilingType>{ftype}</FilingType>\n    <StateDst>{district}</StateDst>\n"
        f"    <Year>2026</Year>\n    <FilingDate>{filed}</FilingDate>\n"
        f"    <DocID>{doc_id}</DocID>\n  </Member>\n"
    )


CLERK_XML = (
    '﻿<?xml version="1.0" encoding="utf-8"?>\n<FinancialDisclosure>\n'
    + clerk_member("Hon.", "Robert J.", "Wittman", "", "P", "VA01", "7/10/2026", "20034916")
    + clerk_member("Hon.", "Rudy C.", "Yakym", "III", "P", "IN02", "7/13/2026", "20034984")
    + clerk_member("", "William P.", "Abel", "", "C", "TX31", "5/13/2026", "10078016")
    + clerk_member("Hon.", "&lt;b&gt;Bad&lt;/b&gt;", "Actor", "", "P", "CA01", "7/1/2026", "../x")
    + "</FinancialDisclosure>\n"
)


def clerk_zip(xml_text: str = CLERK_XML) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("2026FD.txt", "")
        archive.writestr("2026FD.xml", xml_text.encode("utf-8"))
    return buf.getvalue()


def clerk_router(zip_bytes: bytes):
    def route(request: httpx.Request):
        assert request.url.path == "/public_disc/financial-pdfs/2026FD.zip"
        if request.method == "HEAD":
            return httpx.Response(
                200, headers={"Content-Length": "57223", "Last-Modified": "Fri, 04 Sep 2026"}
            )
        return httpx.Response(200, content=zip_bytes)

    return route


def test_congress_emits_one_item_per_ptr_filing():
    client, _ = client_for(clerk_router(clerk_zip()))
    source = CongressTradesSource(client=client, year=2026)
    items = source.fetch(since=None)

    assert [i.external_id for i in items] == ["house-fd-2026-20034984", "house-fd-2026-20034916"]
    newest = items[0]
    assert newest.title == "Hon. Rudy C. Yakym III filed a periodic transaction report (PTR) (IN02)"
    assert (
        newest.url == "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/2026/20034984.pdf"
    )
    assert newest.published_at == datetime(2026, 7, 13, tzinfo=UTC)
    assert newest.symbols == []  # per-trade parsing is Phase 2
    assert newest.raw["filing_type"] == "P" and newest.raw["trades_parsed"] is False
    assert newest.raw["member"]["last"] == "Yakym" and newest.raw["state_district"] == "IN02"
    # type C (candidate report) is not requested; non-numeric DocID never reaches a URL
    assert all("10078016" not in i.url and ".." not in i.url for i in items)


def test_congress_since_filter_uses_date_granularity():
    client, _ = client_for(clerk_router(clerk_zip()))
    source = CongressTradesSource(client=client, year=2026, budget=RateBudget("c", per_minute=10))
    same_day_later = datetime(2026, 7, 13, 15, 0, tzinfo=UTC)
    assert [i.raw["doc_id"] for i in source.fetch(since=same_day_later)] == ["20034984"]
    assert source.fetch(since=datetime(2026, 7, 14, tzinfo=UTC)) == []
    assert len(source.fetch(since=datetime(2026, 7, 10, tzinfo=UTC), limit=1)) == 1


def test_congress_check_uses_head_and_rejects_dtd():
    client, recorder = client_for(clerk_router(clerk_zip()))
    result = CongressTradesSource(client=client, year=2026).check()
    assert result.ok and "57223" in result.detail
    assert recorder.requests[0].method == "HEAD"

    evil = clerk_zip('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><FinancialDisclosure/>')
    client, _ = client_for(clerk_router(evil))
    with pytest.raises(SourceUnavailable):
        CongressTradesSource(client=client, year=2026).fetch(None)


def test_congress_build_all_and_budget():
    sources = congress_source.build_all(SETTINGS, None)
    assert [(s.name, s.kind) for s in sources] == [("congress.house", "api")]
    client, _ = client_for(clerk_router(clerk_zip()))
    with pytest.raises(BudgetExhausted):
        CongressTradesSource(client=client, year=2026, budget=exhausted_budget("c")).fetch(None)


# ------------------------------------------------------------------- Tiingo
TIINGO_PAYLOAD = [
    {
        "id": 123456,
        "title": "Oil <b>spikes</b> on Hormuz closure",
        "url": "https://example.com/oil",
        "description": "<p>Crude jumped &amp; gas followed.</p>",
        "publishedDate": "2026-09-05T10:00:00.000000Z",
        "tickers": ["xom", "cvx", "xom"],
        "source": "reuters.com",
        "tags": ["Energy", "Geopolitics"],
        "crawlDate": "2026-09-05T10:01:00.000000Z",
    },
    {
        "id": 123400,
        "title": "Older story",
        "url": "https://example.com/old",
        "description": "",
        "publishedDate": "2026-09-01T08:00:00.000000Z",
        "tickers": [],
        "source": "cnbc.com",
        "tags": [],
    },
]


def test_tiingo_parses_items_and_passes_start_date():
    client, recorder = json_client(TIINGO_PAYLOAD)
    source = TiingoNewsSource("secret", client=client)
    items = source.fetch(since=datetime(2026, 9, 4, 12, 0, tzinfo=UTC))

    assert len(items) == 1  # older story filtered client-side
    item = items[0]
    assert item.title == "Oil spikes on Hormuz closure"
    assert item.text == "Crude jumped & gas followed."
    assert item.published_at == datetime(2026, 9, 5, 10, 0, tzinfo=UTC)
    assert item.symbols == ["CVX", "XOM"]
    assert item.external_id == "123456" and item.raw["source"] == "reuters.com"
    request = recorder.requests[0]
    assert request.url.params["startDate"] == "2026-09-04"
    assert request.headers["Authorization"] == "Token secret"
    assert "secret" not in str(request.url)


def test_tiingo_unconfigured_and_auth_errors():
    client, recorder = json_client(TIINGO_PAYLOAD)
    source = TiingoNewsSource("", client=client)
    assert source.is_configured() is False
    check = source.check()
    assert check.configured is False and check.ok is False
    with pytest.raises(SourceUnavailable):
        source.fetch(None)
    assert recorder.requests == []  # never touched the network

    denied, _ = json_client({"detail": "Invalid token."}, status=401)
    with pytest.raises(SourceUnavailable):
        TiingoNewsSource("bad", client=denied).fetch(None)
    assert tiingo_news.build_all(SETTINGS, None)[0].name == "tiingo.news"


# ---------------------------------------------------------------- Marketaux
MARKETAUX_PAYLOAD = {
    "meta": {"found": 1000, "returned": 1, "limit": 3, "page": 1},
    "data": [
        {
            "uuid": "8f1c-uuid",
            "title": "Apple &amp; Microsoft rally",
            "description": "Big tech up.",
            "snippet": "Big tech up...",
            "url": "https://example.com/tech",
            "published_at": "2026-09-05T09:30:00.000000Z",
            "source": "cnbc.com",
            "relevance_score": None,
            "entities": [
                {
                    "symbol": "AAPL",
                    "name": "Apple Inc.",
                    "type": "equity",
                    "match_score": 25.0,
                    "sentiment_score": 0.6,
                },
                {
                    "symbol": "msft",
                    "name": "Microsoft",
                    "type": "equity",
                    "match_score": 10.0,
                    "sentiment_score": -0.2,
                },
            ],
        }
    ],
}


def test_marketaux_parses_entities_and_since_param():
    client, recorder = json_client(MARKETAUX_PAYLOAD)
    source = MarketauxSource("key", client=client)
    items = source.fetch(since=datetime(2026, 9, 5, 9, 0, tzinfo=UTC), limit=50)

    item = items[0]
    assert item.title == "Apple & Microsoft rally" and item.external_id == "8f1c-uuid"
    assert item.symbols == ["AAPL", "MSFT"]
    assert item.published_at == datetime(2026, 9, 5, 9, 30, tzinfo=UTC)
    assert item.raw["sentiment"] == pytest.approx(0.2)
    assert item.raw["entities"][0]["sentiment_score"] == 0.6
    params = recorder.requests[0].url.params
    assert params["published_after"] == "2026-09-05T09:00"
    assert params["limit"] == "3" and params["filter_entities"] == "true"


def test_marketaux_usage_limit_and_daily_budget():
    limited, _ = json_client({"error": {"code": "usage_limit_reached", "message": "Quota"}})
    with pytest.raises(SourceUnavailable, match="usage_limit_reached"):
        MarketauxSource("key", client=limited).fetch(None)

    client, _ = json_client(MARKETAUX_PAYLOAD)
    source = MarketauxSource("key", client=client, budget=RateBudget("mx", per_day=1))
    assert len(source.fetch(None)) == 1
    with pytest.raises(BudgetExhausted):
        source.fetch(None)
    assert marketaux_source.build_all(SETTINGS, None)[0].is_configured() == bool(
        SETTINGS.marketaux_api_key
    )


# ------------------------------------------------------------ Alpha Vantage
AV_PAYLOAD = {
    "items": "1",
    "feed": [
        {
            "title": "Exxon beats estimates",
            "url": "https://example.com/xom",
            "time_published": "20260905T101500",
            "summary": "Strong quarter.",
            "source": "Benzinga",
            "overall_sentiment_score": 0.21,
            "overall_sentiment_label": "Somewhat-Bullish",
            "topics": [{"topic": "Energy & Transportation", "relevance_score": "0.5"}],
            "ticker_sentiment": [
                {
                    "ticker": "XOM",
                    "relevance_score": "0.8",
                    "ticker_sentiment_score": "0.3",
                    "ticker_sentiment_label": "Somewhat-Bullish",
                },
                {
                    "ticker": "CRYPTO:BTC",
                    "relevance_score": "0.5",
                    "ticker_sentiment_score": "0.1",
                    "ticker_sentiment_label": "Neutral",
                },
                {
                    "ticker": "FOREX:USD",
                    "relevance_score": "0.9",
                    "ticker_sentiment_score": "0",
                    "ticker_sentiment_label": "Neutral",
                },
                {
                    "ticker": "AAPL",
                    "relevance_score": "0.02",
                    "ticker_sentiment_score": "0",
                    "ticker_sentiment_label": "Neutral",
                },
            ],
        }
    ],
}


def test_alphavantage_parses_feed_and_maps_tickers():
    client, recorder = json_client(AV_PAYLOAD)
    source = AlphaVantageNewsSource("key", client=client)
    items = source.fetch(since=datetime(2026, 9, 5, 8, 0, tzinfo=UTC), limit=50)

    item = items[0]
    assert item.published_at == datetime(2026, 9, 5, 10, 15, tzinfo=UTC)
    assert item.symbols == ["XOM", "BTC-USD"]  # forex dropped, low relevance dropped
    assert item.raw["overall_sentiment_score"] == pytest.approx(0.21)
    assert item.raw["ticker_sentiment"][0]["sentiment"] == pytest.approx(0.3)
    assert item.external_id == "https://example.com/xom"
    params = recorder.requests[0].url.params
    assert params["function"] == "NEWS_SENTIMENT" and params["time_from"] == "20260905T0800"
    assert params["limit"] == "50"


@pytest.mark.parametrize(
    "payload",
    [
        {"Information": "Thank you for using Alpha Vantage! Our standard API rate limit is 25/day"},
        {"Note": "Thank you for using Alpha Vantage! Please consider premium"},
        {"Error Message": "Invalid API call"},
    ],
)
def test_alphavantage_soft_limits_raise_unavailable(payload):
    """Information/Note are SourceNotEntitled (a SourceUnavailable subclass: soft skip);
    Error Message stays a plain SourceUnavailable (tests/test_ops_cost.py)."""
    client, _ = json_client(payload)
    with pytest.raises(SourceUnavailable):
        AlphaVantageNewsSource("key", client=client).fetch(None)
    assert AlphaVantageNewsSource("key", client=client).check().ok is False


def test_alphavantage_unconfigured_and_build_all():
    source = alphavantage_news.build_all(Settings(_env_file=None, alphavantage_api_key=""), None)[0]
    assert source.name == "alphavantage.news" and source.is_configured() is False
    assert source.check().configured is False


# ------------------------------------------------------------------ Massive
MASSIVE_PAYLOAD = {
    "status": "OK",
    "count": 1,
    "request_id": "r1",
    "results": [
        {
            "id": "abc123",
            "publisher": {"name": "Benzinga"},
            "title": "Apple unveils chips",
            "author": "A. Writer",
            "published_utc": "2026-09-05T10:05:00Z",
            "article_url": "https://example.com/massive",
            "tickers": ["aapl", "MSFT"],
            "description": "New silicon.",
            "keywords": ["chips"],
            "insights": [
                {
                    "ticker": "AAPL",
                    "sentiment": "positive",
                    "sentiment_reasoning": "Launch well received.",
                }
            ],
        }
    ],
}


def test_massive_parses_results_and_params():
    client, recorder = json_client(MASSIVE_PAYLOAD)
    source = MassiveNewsSource("mkey", client=client)
    items = source.fetch(since=datetime(2026, 9, 5, 10, 0, tzinfo=UTC), limit=100)

    item = items[0]
    assert item.external_id == "abc123" and item.url == "https://example.com/massive"
    assert item.published_at == datetime(2026, 9, 5, 10, 5, tzinfo=UTC)
    assert item.symbols == ["AAPL", "MSFT"]
    assert item.raw["publisher"] == "Benzinga"
    assert item.raw["insights"] == [
        {"ticker": "AAPL", "sentiment": "positive", "reasoning": "Launch well received."}
    ]
    request = recorder.requests[0]
    assert request.url.host == "api.massive.com" and request.url.path == "/v2/reference/news"
    assert request.url.params["published_utc.gte"] == "2026-09-05T10:00:00Z"
    assert request.url.params["order"] == "asc" and request.url.params["limit"] == "100"
    assert request.headers["Authorization"] == "Bearer mkey"


def test_massive_error_status_and_throttle():
    unauthorized, _ = json_client({"status": "NOT_AUTHORIZED", "message": "bad key"}, status=403)
    with pytest.raises(SourceUnavailable):
        MassiveNewsSource("k", client=unauthorized).fetch(None)
    soft_error, _ = json_client({"status": "ERROR", "error": "Unknown API Key"})
    with pytest.raises(SourceUnavailable, match="Unknown API Key"):
        MassiveNewsSource("k", client=soft_error).fetch(None)
    throttled, _ = json_client({}, status=429)
    with pytest.raises(SourceUnavailable):
        MassiveNewsSource("k", client=throttled).fetch(None)
    assert massive_news.build_all(SETTINGS, None)[0].name == "massive.news"


# ----------------------------------------------------------------- yfinance
YF_CONTENT_ITEM = {
    "id": "c0ffee-1",
    "content": {
        "id": "c0ffee-1",
        "title": "Apple &amp; suppliers rally",
        "summary": "<p>Shares up.</p>",
        "pubDate": "2026-09-05T10:00:00Z",
        "canonicalUrl": {"url": "https://finance.yahoo.com/news/apple-rally"},
        "provider": {"displayName": "Reuters"},
    },
}
YF_LEGACY_ITEM = {
    "uuid": "legacy-9",
    "title": "Legacy headline",
    "link": "https://finance.yahoo.com/news/legacy",
    "publisher": "Bloomberg",
    "providerPublishTime": 1757066400,
    "type": "STORY",
}


def test_yfinance_content_schema_via_fetch_fn():
    calls: list[str] = []

    def fetch_fn(symbol: str) -> list[dict]:
        calls.append(symbol)
        return [YF_CONTENT_ITEM]

    source = YFinanceTickerNewsSource(["AAPL"], fetch_fn=fetch_fn)
    items = source.fetch(since=None)
    assert calls == ["AAPL"]
    item = items[0]
    assert item.title == "Apple & suppliers rally" and item.text == "Shares up."
    assert item.url == "https://finance.yahoo.com/news/apple-rally"
    assert item.published_at == datetime(2026, 9, 5, 10, 0, tzinfo=UTC)
    assert item.external_id == "c0ffee-1" and item.symbols == ["AAPL"]
    assert item.raw == {"provider": "Reuters", "schema": "content", "watch_symbol": "AAPL"}


def test_yfinance_legacy_schema_since_and_merge():
    def fetch_fn(symbol: str) -> list[dict]:
        return [YF_LEGACY_ITEM, YF_CONTENT_ITEM] if symbol == "MSFT" else [YF_LEGACY_ITEM]

    source = YFinanceTickerNewsSource(["AAPL", "MSFT", "AAPL"], fetch_fn=fetch_fn)
    items = source.fetch(since=None)
    assert len(items) == 2
    by_id = {i.external_id: i for i in items}
    legacy = by_id["legacy-9"]
    assert legacy.published_at == datetime(2025, 9, 5, 10, 0, tzinfo=UTC)
    assert legacy.raw["provider"] == "Bloomberg" and legacy.raw["schema"] == "legacy"
    assert legacy.symbols == ["AAPL", "MSFT"]  # same article under two symbols -> merged
    assert by_id["c0ffee-1"].symbols == ["MSFT"]
    # since filter drops the 2025 legacy item
    recent = source.fetch(since=datetime(2026, 1, 1, tzinfo=UTC))
    assert [i.external_id for i in recent] == ["c0ffee-1"]


def test_yfinance_failures_and_budget():
    def boom(_symbol: str) -> list[dict]:
        raise RuntimeError("Too Many Requests")

    with pytest.raises(SourceUnavailable):
        YFinanceTickerNewsSource(["AAPL", "MSFT"], fetch_fn=boom).fetch(None)
    assert YFinanceTickerNewsSource(["AAPL"], fetch_fn=boom).check().ok is False

    def flaky(symbol: str) -> list[dict]:
        if symbol == "BAD":
            raise RuntimeError("404")
        return [YF_CONTENT_ITEM]

    assert len(YFinanceTickerNewsSource(["BAD", "AAPL"], fetch_fn=flaky).fetch(None)) == 1
    with pytest.raises(BudgetExhausted):
        YFinanceTickerNewsSource(["AAPL"], fetch_fn=flaky, budget=exhausted_budget("y")).fetch(None)
    # budget dying mid-watchlist returns the partial result instead of failing
    partial = YFinanceTickerNewsSource(
        ["AAPL", "MSFT", "NVDA"], fetch_fn=flaky, budget=RateBudget("y", per_minute=1)
    )
    assert len(partial.fetch(None)) == 1


class _StubResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _StubSession:
    def __init__(self, rows):
        self._rows = rows
        self.statements = []

    def execute(self, stmt):
        self.statements.append(stmt)
        return _StubResult(self._rows)


def test_yfinance_build_all_uses_active_watchlist():
    assert yfinance_news.build_all(SETTINGS, None) == []
    empty = _StubSession([])
    assert yfinance_news.build_all(SETTINGS, empty) == []
    # build_all now selects (symbol, name) so Indian tickers can be searched by company name
    session = _StubSession(
        [("AAPL", "Apple"), ("RELIANCE.NS", "Reliance Industries"), ("", None), ("SPY", None)]
    )
    sources = yfinance_news.build_all(SETTINGS, session)
    assert len(sources) == 1 and sources[0].name == "yfinance.news"
    assert sources[0].symbols == ["AAPL", "RELIANCE.NS", "SPY"]
    assert sources[0]._names == {"AAPL": "Apple", "RELIANCE.NS": "Reliance Industries"}
    sql = str(session.statements[0])
    assert "asset_class" in sql and "is_active" in sql


# ----------------------------------------------------------------- registry
def test_registry_builds_every_phase1_news_source_without_session():
    from sova.ingestion.registry import build_news_sources

    sources = build_news_sources(SETTINGS, None)
    names = [s.name for s in sources]
    assert len(names) == len(set(names))  # sources.name is UNIQUE in the schema
    expected = {
        "gdelt",
        "congress.house",
        "tiingo.news",
        "marketaux",
        "alphavantage.news",
        "massive.news",
        *(f"edgar.{f}" for f in DEFAULT_FORMS),
        "edgar.companies",
    }
    assert expected <= set(names)
    assert "yfinance.news" not in names  # no session -> no watchlist
    allowed_kinds = {"rss", "api", "edgar", "gdelt", "social", "manual", "agent"}
    assert all(s.kind in allowed_kinds for s in sources)


def test_tiingo_news_is_off_by_default_even_with_a_key():
    """News is a paid Tiingo entitlement: a key alone must not turn the adapter on."""
    settings = SETTINGS.model_copy(update={"tiingo_api_key": "secret"})
    source = tiingo_news.build_all(settings, None)[0]
    assert source.is_configured() is False
    check = source.check()
    assert check.ok is False and check.configured is False
    assert "SOVA_TIINGO_NEWS_ENABLED" in check.detail

    enabled = tiingo_news.build_all(
        settings.model_copy(update={"tiingo_news_enabled": True}), None
    )[0]
    assert enabled.is_configured() is True


def test_alphavantage_news_is_on_by_default_with_a_key_and_can_be_disabled():
    """Owner decision 2026-10-11: keep AlphaVantage ON and fall back when it declines (a
    premium/quota reply is a soft skip). SOVA_ALPHAVANTAGE_NEWS_ENABLED=0 switches it off."""
    from sova.ingestion.news import alphavantage_news

    settings = SETTINGS.model_copy(update={"alphavantage_api_key": "secret"})
    assert settings.alphavantage_news_enabled is True
    assert alphavantage_news.build_all(settings, None)[0].is_configured() is True
    disabled = alphavantage_news.build_all(
        settings.model_copy(update={"alphavantage_news_enabled": False}), None
    )[0]
    assert disabled.is_configured() is False
    check = disabled.check()
    assert check.ok is False and check.configured is False
    assert "SOVA_ALPHAVANTAGE_NEWS_ENABLED" in check.detail


def test_yahoo_news_falls_back_to_the_company_name_for_indian_tickers(monkeypatch):
    """Yahoo's search endpoint indexes Indian names by company, not ticker (2026-10-12)."""
    import yfinance as yf

    from sova.ingestion.news import yfinance_news as mod

    calls: list[str] = []

    class FakeSearch:
        def __init__(self, query, news_count=5, max_results=0):
            calls.append(query)
            self.news = [{"title": f"hit for {query}"}] if query == "Reliance Industries" else []

    class FakeTicker:
        def __init__(self, symbol):
            pass

        def get_news(self, count=5):
            calls.append("ticker.get_news")
            return []

    monkeypatch.setattr(yf, "Search", FakeSearch)
    monkeypatch.setattr(yf, "Ticker", FakeTicker)
    monkeypatch.setattr(mod, "resolve_name", lambda sym: "Reliance Industries")
    rows = mod._yahoo_news("RELIANCE.NS", 5)
    assert rows and rows[0]["title"] == "hit for Reliance Industries"
    assert calls == ["RELIANCE.NS", "Reliance Industries"]  # legacy call never needed
    # a US ticker that Yahoo indexes directly never consults the name
    calls.clear()
    monkeypatch.setattr(
        yf,
        "Search",
        lambda q, news_count=5, max_results=0: type("R", (), {"news": [{"title": q}]})(),
    )
    assert mod._yahoo_news("AAPL", 5)[0]["title"] == "AAPL"
