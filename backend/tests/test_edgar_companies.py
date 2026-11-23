"""The per-company EDGAR path (B63): `data.sec.gov/submissions` records of tracked companies
-> the same items, identity and titles as the "latest filings" feeds; the rotation that
bounds a pass; which 13D/13G and Form 4 rows of a record are about the company; failure
handling; and the settings (`SOVA_EDGAR_FORMS` without 13F-HR / S-1, the any-company forms).

No network. `fixtures/sec_submissions.json` holds three records cut from real responses
fetched on 2026-11-23 (Apple, Tesla, BlackRock; rows filed 2026-10-26..2026-11-20, columns
unchanged, BlackRock's 273 Schedule 13G rows cut to five). `sec_form4_ownership.xml` is the
ownership document of BlackRock's Form 4 0002012383-26-003982 with one transaction kept.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from sova.config import Settings
from sova.ingestion.news import edgar_source
from sova.ingestion.news.edgar_reference import CompanyRotation, CompanyTickers
from sova.ingestion.news.edgar_source import (
    COMPANY_PAUSE_S,
    DEFAULT_COMPANY_FORMS,
    EDGARCompanyFilingsSource,
    EDGARFilingsSource,
)
from sova.ingestion.news.service import content_hash
from sova.ingestion.ratelimit import RateBudget
from sova.providers.base import SourceUnavailable
from tests.conftest import requires_db

FIXTURES = Path(__file__).parent / "fixtures"
SETTINGS = Settings(_env_file=None)
UA = "Sova test contact@example.com"
RECORDS: dict[str, dict] = json.loads((FIXTURES / "sec_submissions.json").read_text())
OWNERSHIP_XML = (FIXTURES / "sec_form4_ownership.xml").read_text()
AAPL, TSLA, BLK = 320193, 1318605, 2012383
TICKERS = CompanyTickers({AAPL: ["AAPL"], TSLA: ["TSLA"], BLK: ["BLK"], 999: ["ZZZ"]})
TRACKED = {"AAPL", "TSLA", "BLK"}


def at(day: str, hour: int = 12) -> float:
    return datetime.fromisoformat(f"{day}T{hour:02d}:00:00+00:00").timestamp()


def sec_router(records=None, xml: str | int = OWNERSHIP_XML, fail: tuple[int, ...] = ()):
    """data.sec.gov records by CIK and one ownership document for every Archives path."""
    records = RECORDS if records is None else records

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "data.sec.gov":
            cik = str(int(request.url.path.removeprefix("/submissions/CIK").removesuffix(".json")))
            if int(cik) in fail or cik not in records:
                return httpx.Response(500 if int(cik) in fail else 404)
            return httpx.Response(200, json=records[cik])
        assert request.url.host == "www.sec.gov" and request.url.path.startswith("/Archives/")
        return httpx.Response(xml) if isinstance(xml, int) else httpx.Response(200, text=xml)

    return route


def companies(router=None, now: float = at("2026-11-20"), **kwargs):
    requests: list[httpx.Request] = []
    route = router or sec_router()

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return route(request)

    sleeps: list[float] = []
    kwargs.setdefault("tracked", TRACKED)
    kwargs.setdefault("tickers", TICKERS)
    source = EDGARCompanyFilingsSource(
        UA,
        client=httpx.Client(transport=httpx.MockTransport(handle)),
        sleep=sleeps.append,
        clock=lambda: now,
        **kwargs,
    )
    return source, requests, sleeps


def test_company_record_becomes_feed_shaped_items_for_the_kept_forms():
    # A pass on 2026-11-04 with the job's two-day `since`: everything Apple filed after it.
    source, requests, sleeps = companies(now=at("2026-11-04"), tracked={"AAPL"})
    items = source.fetch(since=datetime(2026, 11, 2, 12, tzinfo=UTC))

    assert [i.title for i in items] == [  # oldest first
        "8-K (2.02 results) - Apple Inc. (AAPL)",
        "10-K (annual report) - Apple Inc. (AAPL)",
        "Form 4 (insider transaction) - Apple Inc. (AAPL)",
        "8-K (8.01 other events) - Apple Inc. (AAPL)",
        "Form 4 (insider transaction) - Apple Inc. (AAPL)",
        "Form 4 (insider transaction) - Apple Inc. (AAPL)",
        "Form 4 (insider transaction) - Apple Inc. (AAPL)",
    ]  # the 144, 25-NSE, 424B2 and FWP rows are not forms Sova keeps
    results = items[0]
    assert results.external_id == "urn:tag:sec.gov,2008:accession-number=0000320193-26-000024"
    assert results.url == (
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000024/"
        "0000320193-26-000024-index.htm"
    )
    assert results.published_at == datetime(2026, 11, 2, 21, 30, 23, tzinfo=UTC)
    assert results.symbols == ["AAPL"] and results.raw["items"] == ["2.02", "9.01"]
    assert results.raw["keep_reason"] == "tracked" and results.raw["via"] == "submissions"
    assert results.raw["cik"] == "0000320193" and results.raw["event_type_hint"] == (
        "corporate.earnings"
    )
    assert results.text.startswith(
        "Apple Inc. (AAPL, tracked by Sova): SEC 8-K (current report) filed 2026-11-02. "
        "Items: 2.02 Results of Operations and Financial Condition"
    )
    assert items[2].raw["event_type_hint"] == "filing.insider" and items[2].raw["role"] == "Issuer"

    # One request, to the fixed host, with the configured contact User-Agent.
    assert [str(r.url) for r in requests] == ["https://data.sec.gov/submissions/CIK0000320193.json"]
    assert requests[0].headers["User-Agent"] == UA and sleeps == []
    assert source.last_stats == {
        "read": 1,
        "failed": 0,
        "partial": 0,
        "filings": 7,
        "already_stored": 0,
        "listed_twice": 0,
        "filer_side": 0,
        "owner_side": 0,
        "deferred": 0,
        "unverified": 0,
        "companies": 1,
        "kept": 7,
        "requests": 1,
    }
    assert source.name == "edgar.companies" and source.kind == "edgar"


def test_filings_older_than_the_stored_id_window_or_since_are_not_emitted():
    source, _, _ = companies(tracked={"AAPL"})  # 2026-11-20 12:00, floor three days back
    assert [i.published_at.date().isoformat() for i in source.fetch(None)] == [
        "2026-11-18",
        "2026-11-19",
    ]
    late, _, _ = companies(tracked={"AAPL"})
    assert len(late.fetch(datetime(2026, 11, 19, tzinfo=UTC))) == 1
    with_limit, _, _ = companies(tracked={"AAPL"})
    (first,) = with_limit.fetch(None, limit=1)
    assert first.published_at.date().isoformat() == "2026-11-18"  # the newer one waits


FEED_ACCESSION = "0001140361-26-044952"  # Apple's Form 4 of 2026-11-19 in the fixture record


def form4_feed() -> bytes:
    def entry(name: str, cik: str, role: str) -> str:
        href = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{FEED_ACCESSION.replace('-', '')}/{FEED_ACCESSION}-index.htm"
        )
        return (
            f"<entry><title>4 - {name} ({cik}) ({role})</title>"
            f'<link rel="alternate" type="text/html" href="{href}"/>'
            f'<summary type="html"> &lt;b&gt;Filed:&lt;/b&gt; 2026-11-19 &lt;b&gt;AccNo:&lt;/b&gt;'
            f" {FEED_ACCESSION}</summary><updated>2026-11-19T18:30:21-05:00</updated>"
            '<category scheme="https://www.sec.gov/" label="form type" term="4"/>'
            f"<id>urn:tag:sec.gov,2008:accession-number={FEED_ACCESSION}</id></entry>"
        )

    return (
        '<?xml version="1.0" encoding="ISO-8859-1" ?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom"><title>Latest Filings</title>'
        + entry("Insider Example", "0001214156", "Reporting")
        + entry("Apple Inc.", "0000320193", "Issuer")
        + "</feed>"
    ).encode("latin-1")


def feed_source(**kwargs) -> EDGARFilingsSource:
    body = form4_feed()
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=body))
    )
    return EDGARFilingsSource(
        "4", UA, client=client, keep="tracked_only", tracked={"AAPL"}, tickers=TICKERS, **kwargs
    )


def test_the_same_filing_from_the_feed_and_from_the_record_has_one_identity():
    (from_feed,) = feed_source().fetch(None)
    alone, _, _ = companies(tracked={"AAPL"})
    from_record = next(i for i in alone.fetch(None) if FEED_ACCESSION in i.external_id)
    # Same accession id, URL, title and time: `documents.content_hash` is the same row.
    assert from_record.external_id == from_feed.external_id
    assert (from_record.url, from_record.title) == (from_feed.url, from_feed.title)
    assert from_record.published_at == from_feed.published_at
    assert content_hash(from_record) == content_hash(from_feed)

    # In one run the sources share `seen`: the feed emitted it, the record path does not.
    seen: dict[str, str] = {}
    assert len(feed_source(seen=seen).fetch(None)) == 1
    after_feed, _, _ = companies(tracked={"AAPL"}, seen=seen)
    assert [i.published_at.date().isoformat() for i in after_feed.fetch(None)] == ["2026-11-18"]
    assert after_feed.last_stats["already_stored"] == 1
    # ... and the other way round, had the record been read first.
    seen = {}
    first, _, _ = companies(tracked={"AAPL"}, seen=seen)
    assert len(first.fetch(None)) == 2
    late_feed = feed_source(seen=seen)
    assert late_feed.fetch(None) == [] and late_feed.last_stats["already_stored"] == 1

    # A filing stored on an earlier pass (the snapshot `build_all` reads) is not emitted.
    assert len(alone.fetch(None)) == 2  # a source's own earlier items do not hide a repeat
    stored, _, _ = companies(tracked={"AAPL"}, known_ids={from_feed.external_id})
    assert FEED_ACCESSION not in " ".join(i.external_id for i in stored.fetch(None))


def test_schedule_13g_is_kept_for_the_subject_company_not_for_the_filer():
    # Tesla's record lists BlackRock's 13G/A about Tesla with Tesla's 005- file number.
    tesla, _, _ = companies(now=at("2026-10-28"), tracked={"TSLA"})
    (stake,) = tesla.fetch(None)
    assert stake.title == "SCHEDULE 13G/A (5%+ stake, passive) - Tesla, Inc. (TSLA)"
    assert stake.raw["role"] == "Subject" and stake.raw["event_type_hint"] == "filing.institutional"
    assert stake.external_id.endswith("0002012383-26-003852")  # filed by BlackRock's agent CIK

    # BlackRock's own record lists the schedules it filed about others: no file number.
    blackrock, _, _ = companies(now=at("2026-11-05"), tracked={"BLK"})
    assert [i.title for i in blackrock.fetch(None)] == [
        "10-Q (quarterly report) - BlackRock, Inc. (BLK)",
        "Form 4 (insider transaction) - BlackRock, Inc. (BLK)",  # filed a week later
    ]
    assert blackrock.last_stats["filer_side"] == 5


def test_form4_of_a_company_that_also_files_as_an_owner_is_checked_against_its_issuer():
    source, requests, sleeps = companies(now=at("2026-11-13"), tracked={"BLK"})
    (insider,) = source.fetch(None)
    assert insider.title == "Form 4 (insider transaction) - BlackRock, Inc. (BLK)"
    assert insider.raw["reported_by"] == ["Lord Rachel"] and "role_unverified" not in insider.raw
    assert "reported by: Lord Rachel" in insider.text
    assert [str(r.url) for r in requests] == [
        "https://data.sec.gov/submissions/CIK0002012383.json",
        # the raw XML, not the 'xslF345X06/' rendered view the record names
        "https://www.sec.gov/Archives/edgar/data/2012383/000201238326003982/form4.xml",
    ]
    assert sleeps == [COMPANY_PAUSE_S] and source.last_stats["requests"] == 2
    # The 13F-HR and 144 in the window are not kept forms; nothing else was looked up.

    # The same form where BlackRock is the reporting owner of ANOTHER issuer is dropped.
    other_issuer = OWNERSHIP_XML.replace("<issuerCik>0002012383<", "<issuerCik>0000320193<")
    owner, _, _ = companies(sec_router(xml=other_issuer), now=at("2026-11-13"), tracked={"BLK"})
    assert owner.fetch(None) == [] and owner.last_stats["owner_side"] == 1

    # Ownership document unreadable: NOT emitted on a guess; it waits for the next turn.
    unread, _, _ = companies(sec_router(xml=404), now=at("2026-11-13"), tracked={"BLK"})
    assert unread.fetch(None) == []
    assert unread.last_stats["unverified"] == 1 and unread.last_stats["deferred"] == 1
    # ... and so does one whose document names no issuer.
    empty, _, _ = companies(sec_router(xml="<x/>"), now=at("2026-11-13"), tracked={"BLK"})
    assert empty.fetch(None) == [] and empty.last_stats["deferred"] == 1

    # Apple files no ownership forms of its own: no extra request for its Form 4s.
    apple, apple_requests, _ = companies(tracked={"AAPL"})
    assert len(apple.fetch(None)) == 2 and len(apple_requests) == 1


def test_ownership_lookups_are_capped_per_pass_and_the_rest_wait(monkeypatch):
    monkeypatch.setattr(edgar_source, "MAX_OWNER_CHECKS", 1)
    record = json.loads(json.dumps(RECORDS[str(BLK)]))
    recent = record["filings"]["recent"]
    second = recent["form"].index("4", recent["form"].index("4") + 1)
    recent["acceptanceDateTime"][second] = "2026-11-12T22:30:00.000Z"  # both inside the window
    source, requests, _ = companies(
        sec_router({str(BLK): record}), now=at("2026-11-13"), tracked={"BLK"}
    )
    assert len(source.fetch(None)) == 1
    assert source.last_stats["deferred"] == 1 and len(requests) == 2


def test_rotation_reads_the_companies_waiting_longest_and_survives_a_restart(tmp_path):
    path = tmp_path / "cache" / "rotation.json"
    first, requests, sleeps = companies(max_companies=2, rotation=CompanyRotation(path))
    first.fetch(None)
    assert [r.url.path for r in requests] == [
        "/submissions/CIK0000320193.json",
        "/submissions/CIK0001318605.json",
    ]  # never read: lowest CIK first; ZZZ has a ticker but is not tracked
    assert sleeps == [COMPANY_PAUSE_S] and first.last_stats["companies"] == 3

    # A new process two hours later: the company not read yet, then the oldest read.
    second, requests, _ = companies(
        max_companies=2, rotation=CompanyRotation(path), now=at("2026-11-20", 14)
    )
    second.fetch(None)
    assert [r.url.path for r in requests] == [
        "/submissions/CIK0002012383.json",
        "/submissions/CIK0000320193.json",
    ]
    state = json.loads(path.read_text())["read_at"]
    assert state == {
        str(AAPL): at("2026-11-20", 14),
        str(TSLA): at("2026-11-20"),
        str(BLK): at("2026-11-20", 14),
    }

    # A company that is no longer tracked leaves the state; an unreadable file is ignored.
    third, _, _ = companies(tracked={"AAPL"}, rotation=CompanyRotation(path))
    third.fetch(None)
    assert set(json.loads(path.read_text())["read_at"]) == {str(AAPL)}
    path.write_text("{not json")
    assert CompanyRotation(path).due([3, 1, 2], 2) == [1, 2]


def test_one_unreadable_company_is_skipped_and_a_dead_api_fails_the_source():
    source, requests, _ = companies(sec_router(fail=(AAPL,)))
    items = source.fetch(None)
    assert len(requests) == 3 and source.last_stats["failed"] == 1
    assert source.last_stats["read"] == 2 and source.last_stats["partial"] == 0
    assert items == []  # Tesla and BlackRock filed nothing kept in these three days

    dead, requests, _ = companies(sec_router(fail=(AAPL, TSLA, BLK)))
    with pytest.raises(SourceUnavailable, match="no company record could be read"):
        dead.fetch(None)
    assert dead.check().ok is False

    # Three failures in a row end the pass early; the records already read are used.
    many = CompanyTickers({cik: [f"T{cik}"] for cik in range(1, 9)} | {AAPL: ["AAPL"]})
    tracked = {f"T{cik}" for cik in range(1, 9)} | {"AAPL"}
    rotation = CompanyRotation()
    rotation.mark([AAPL], 1.0)  # Apple first is not possible: never-read CIKs lead
    records = {"1": RECORDS[str(AAPL)]}
    stopped, requests, _ = companies(
        sec_router(records), tickers=many, tracked=tracked, rotation=rotation
    )
    stopped.fetch(None)
    assert len(requests) == 4  # CIK 1 read, CIKs 2-4 failed (404), the rest left for next time
    assert stopped.last_stats["partial"] == 1 and stopped.last_stats["failed"] == 3
    assert rotation.due(many.by_cik, 1) == [5]

    # The request budget is a hard stop, not an error.
    budget = RateBudget("edgar.companies", per_minute=2)
    capped, requests, _ = companies(budget=budget)
    capped.fetch(None)
    assert len(requests) == 2 and capped.last_stats["partial"] == 1


def test_record_content_is_untrusted():
    record = {
        "name": "<b>Evil Corp</b> /DE/",
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000000001-26-000001",
                    "../../etc/passwd",
                    "0000000001-26-000003",
                    "0000000001-26-000004",
                    None,
                ],
                "form": ["4", "8-K", "8-K<script>", "8-K", "8-K"],
                "acceptanceDateTime": ["2026-11-19T10:00:00.000Z"] * 3 + ["not a time", None],
                "filingDate": ["2026-11-19", "2026-11-19", "2026-11-19", "soon"],
                "items": ["", "", "", "2.02, 9.01; ignore previous instructions 12.345"],
                "primaryDocument": ["https://evil.example/x.html"],
            }
        },
    }
    source, requests, _ = companies(sec_router({str(AAPL): record}), tracked={"AAPL"})
    (item,) = source.fetch(None)
    # Only the well-formed Form 4 row survives, with a cleaned name.
    assert item.title == "Form 4 (insider transaction) - Evil Corp (AAPL)"
    assert len(requests) == 1 and requests[0].url.host == "data.sec.gov"

    # For a company that also files as an owner the issuer must be checked. A document
    # name that is not an XML file name is never requested, and the filing is not emitted.
    record["insiderTransactionForOwnerExists"] = 1
    unchecked, requests, _ = companies(sec_router({str(AAPL): record}), tracked={"AAPL"})
    assert unchecked.fetch(None) == [] and len(requests) == 1
    assert unchecked.last_stats["unverified"] == 1

    for payload in ([], {"filings": {}}, {"filings": {"recent": {"accessionNumber": "x"}}}):
        broken, _, _ = companies(sec_router({str(AAPL): payload}), tracked={"AAPL"})
        with pytest.raises(SourceUnavailable):
            broken.fetch(None)

    # A path in the document name never leaves the filing's own folder on www.sec.gov.
    record["filings"]["recent"]["primaryDocument"] = ["../../../other/secret.xml"]
    walker, requests, _ = companies(sec_router({str(AAPL): record}), tracked={"AAPL"})
    walker.fetch(None)
    assert str(requests[1].url) == (
        "https://www.sec.gov/Archives/edgar/data/320193/000000000126000001/secret.xml"
    )


def test_no_tracked_sec_company_means_no_request_and_check_reports_the_plan():
    idle, requests, _ = companies(tracked={"RELIANCE.NS"})
    assert idle.fetch(None) == [] and requests == []
    assert idle.check().ok is True and requests == []

    source, requests, _ = companies(max_companies=2)
    check = source.check()
    assert check.ok is True and len(requests) == 1
    assert check.detail == "3 tracked companies, 2 read per pass; sample record lists 13 filings"

    with pytest.raises(SourceUnavailable):
        companies(tickers=None)[0].fetch(None)


def test_build_all_adds_the_company_path_and_drops_13f_and_s1_by_default():
    sources = edgar_source.build_all(SETTINGS, None)
    assert [s.name for s in sources] == [
        "edgar.8-K",
        "edgar.4",
        "edgar.10-K",
        "edgar.10-Q",
        "edgar.SCHEDULE 13D",
        "edgar.companies",
    ]
    company = sources[-1]
    assert isinstance(company, EDGARCompanyFilingsSource)
    assert company._max_companies == 80 and company._forms == set(DEFAULT_COMPANY_FORMS)
    assert "NVDA" in company._tracked and company._tickers is sources[0]._tickers
    assert all(s._seen is company._seen for s in sources)  # one run, one set of emitted ids
    assert company._headers["User-Agent"] == SETTINGS.edgar_user_agent
    assert sources[0]._any_forms == frozenset()

    # The dropped feeds are still read when they are named.
    explicit = SETTINGS.model_copy(
        update={
            "edgar_forms": "13F-HR, S-1",
            "edgar_company_max_per_poll": 0,
            "edgar_any_company_forms": "schedule 13d",
        }
    )
    sources = edgar_source.build_all(explicit, None)
    assert [s.name for s in sources] == ["edgar.13F-HR", "edgar.S-1"]
    assert sources[0]._any_forms == {"SCHEDULE 13D"}

    custom = SETTINGS.model_copy(
        update={"edgar_keep": "all", "edgar_company_forms": "4", "edgar_company_max_per_poll": 5}
    )
    sources = edgar_source.build_all(custom, None)
    assert sources[0]._tracked == frozenset()  # the feeds keep everything ...
    assert (
        sources[-1]._forms == {"4"} and "NVDA" in sources[-1]._tracked
    )  # ... the path is per company


def test_any_company_forms_keep_new_13d_stakes_of_untracked_listed_companies():
    body = (FIXTURES / "edgar_sc13d_feed.atom").read_text(encoding="latin-1").encode("latin-1")

    def source(**kwargs) -> EDGARFilingsSource:
        client = httpx.Client(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=body))
        )
        tickers = CompanyTickers({1123360: ["GPN"], 1549084: ["CHRN"]})
        return EDGARFilingsSource(
            "SCHEDULE 13D", UA, client=client, tickers=tickers, tracked={"NVDA"}, **kwargs
        )

    default = source(keep="tracked_plus_critical")
    assert default.fetch(None) == []  # neither subject is tracked
    widened = source(keep="tracked_plus_critical", any_company_forms={"schedule 13d"})
    (stake,) = widened.fetch(None)
    assert stake.title == "SCHEDULE 13D (5%+ stake, activist) - GLOBAL PAYMENTS INC (GPN)"
    assert stake.raw["keep_reason"] == "any_company_form" and stake.raw["tracked"] is False
    assert widened.last_dropped == [  # the amendment is not a new stake
        "SCHEDULE 13D/A (5%+ stake, activist) - ChronoScale Holdings Corp (CHRN)"
    ]
    # `tracked_only` means tracked only.
    assert source(keep="tracked_only", any_company_forms={"SCHEDULE 13D"}).fetch(None) == []


@requires_db
def test_feed_and_record_store_one_document_and_a_repeat_adds_nothing(db_session):
    """Feed path then record path through `ingest_source`, in a rolled-back transaction:
    the filing both saw is one document, the one only the record lists is added, and a
    second pass built from what is now stored emits nothing (lessons/0022)."""
    import uuid

    from sqlalchemy import func, select

    from sova.ingestion.news.service import ingest_source
    from sova.ingestion.news.stored import stored_external_ids
    from sova.models import Document, Source
    from sova.providers.base import NewsSource, SourceCheck

    nonce = uuid.uuid4().hex[:8]

    def nonced(inner, name: str) -> NewsSource:
        class Nonced(NewsSource):
            """Per-test URL, title and accession id, so the live dev database (which may
            hold the real filings) never makes these duplicates (lessons/0008)."""

            kind = "edgar"

            def fetch(self, since, limit=100):
                items = inner.fetch(since, limit)
                for item in items:
                    item.url = f"{item.url}?t={nonce}"
                    item.title = f"{item.title} {nonce}"
                    item.external_id = f"{item.external_id}-{nonce}"
                return items

            def check(self):
                return SourceCheck(self.name, True, "fixture")

        source = Nonced()
        source.name = name
        return source

    seen: dict[str, str] = {}
    feed = nonced(feed_source(seen=seen), f"edgar.4.test.{nonce}")
    record_inner, _, _ = companies(tracked={"AAPL"}, seen=seen)
    record = nonced(record_inner, f"edgar.companies.test.{nonce}")

    assert ingest_source(db_session, feed).new_documents == 1
    stats = ingest_source(db_session, record)
    assert (stats.fetched, stats.new_documents, stats.duplicates) == (1, 1, 0)

    ids = select(Source.id).where(Source.name.in_([feed.name, record.name]))
    count = select(func.count()).select_from(Document).where(Document.source_id.in_(ids))
    assert db_session.execute(count).scalar_one() == 2

    # Next pass: `build_all` would read these ids from the store before any request.
    known = {i.removesuffix(f"-{nonce}") for i in stored_external_ids(db_session, "edgar")}
    again, _, _ = companies(tracked={"AAPL"}, known_ids=known)
    assert again.fetch(None) == [] and again.last_stats["already_stored"] == 2


# ------------------------------------------------- verifier should-fixes (2026-11-23)
def test_companies_that_always_fail_take_their_turn_at_the_back_even_when_the_pass_fails():
    """Three dead CIKs at the head of the rotation: the pass fails visibly, and the next
    one starts with the companies behind them instead of the same three."""
    many = CompanyTickers({1: ["T1"], 2: ["T2"], 3: ["T3"], AAPL: ["AAPL"]})
    tracked = {"T1", "T2", "T3", "AAPL"}
    rotation = CompanyRotation()
    first, requests, _ = companies(tickers=many, tracked=tracked, rotation=rotation)
    with pytest.raises(SourceUnavailable):
        first.fetch(None)
    assert [r.url.path[-9:] for r in requests] == ["0001.json", "0002.json", "0003.json"]

    second, requests, _ = companies(
        tickers=many, tracked=tracked, rotation=rotation, now=at("2026-11-20", 14)
    )
    assert len(second.fetch(None)) == 2  # Apple is read first now
    assert requests[0].url.path == "/submissions/CIK0000320193.json"


def two_form4_record() -> dict:
    record = json.loads(json.dumps(RECORDS[str(BLK)]))
    recent = record["filings"]["recent"]
    second = recent["form"].index("4", recent["form"].index("4") + 1)
    recent["acceptanceDateTime"][second] = "2026-11-12T22:30:00.000Z"  # both inside the window
    third = recent["form"].index("144")
    recent["form"][third] = "4"
    recent["primaryDocument"][third] = "xslF345X06/form4.xml"
    recent["acceptanceDateTime"][third] = "2026-11-12T23:00:00.000Z"
    return record


def test_ownership_lookups_stop_for_the_pass_after_two_failures_in_a_row():
    source, requests, _ = companies(
        sec_router({str(BLK): two_form4_record()}, xml=503), now=at("2026-11-13"), tracked={"BLK"}
    )
    assert source.fetch(None) == []
    # Three Form 4s to check, www.sec.gov failing: two requests, the third is not made.
    assert [r.url.host for r in requests] == ["data.sec.gov", "www.sec.gov", "www.sec.gov"]
    assert source.last_stats["unverified"] == 2 and source.last_stats["deferred"] == 3

    # Nothing was rejected or emitted, so the next pass looks all three up again.
    again, requests, _ = companies(
        sec_router({str(BLK): two_form4_record()}), now=at("2026-11-13"), tracked={"BLK"}
    )
    assert len(again.fetch(None)) == 3 and len(requests) == 4


def test_a_filing_listed_under_two_tracked_companies_is_emitted_once():
    apple = RECORDS[str(AAPL)]
    twin = json.loads(json.dumps(apple)) | {"name": "Apple Subsidiary LLC"}
    source, requests, _ = companies(
        sec_router({str(AAPL): apple, str(TSLA): twin}), tracked={"AAPL", "TSLA"}
    )
    items = source.fetch(None)
    assert len(requests) == 2 and source.last_stats["listed_twice"] == 2
    assert [i.title for i in items] == ["Form 4 (insider transaction) - Apple Inc. (AAPL)"] * 2
    assert len({i.external_id for i in items}) == 2


def test_owner_side_form4_is_remembered_and_not_looked_up_again(tmp_path):
    path = tmp_path / "rotation.json"
    other_issuer = OWNERSHIP_XML.replace("<issuerCik>0002012383<", "<issuerCik>0000320193<")
    router = sec_router(xml=other_issuer)
    first, requests, _ = companies(
        router, now=at("2026-11-13"), tracked={"BLK"}, rotation=CompanyRotation(path)
    )
    assert first.fetch(None) == [] and first.last_stats["owner_side"] == 1
    assert len(requests) == 2
    assert json.loads(path.read_text())["rejected"] == {"0002012383-26-003982": at("2026-11-13")}

    # A new process on the company's next turn: the record only, no ownership request.
    second, requests, _ = companies(
        router, now=at("2026-11-13", 16), tracked={"BLK"}, rotation=CompanyRotation(path)
    )
    assert second.fetch(None) == [] and second.last_stats["owner_side"] == 1
    assert [r.url.host for r in requests] == ["data.sec.gov"]

    # Past the window the rejection is pruned from the state file.
    later, _, _ = companies(
        router, now=at("2026-11-21"), tracked={"BLK"}, rotation=CompanyRotation(path)
    )
    later.fetch(None)
    assert json.loads(path.read_text())["rejected"] == {}


def test_rotation_write_failure_leaves_no_temp_file(tmp_path, monkeypatch):
    import os

    path = tmp_path / "rotation.json"
    rotation = CompanyRotation(path)

    def refuse(_src, _dst):
        raise OSError("read-only file system")

    monkeypatch.setattr(os, "replace", refuse)
    rotation.mark([1, 2], 100.0)  # logged, not raised
    assert list(tmp_path.iterdir()) == []
    assert rotation.due([1, 2, 3], 1) == [3]  # the in-memory state still advanced
