"""Offline tests for the ingestion framework (no DB, no network)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pandas as pd
import pytest

from sova.ingestion.events.canonicalizer import classify, dedup_key, normalize_title
from sova.ingestion.marketdata.chain import FallbackMarketData
from sova.ingestion.marketdata.yfinance_source import frame_to_bars
from sova.ingestion.ratelimit import BudgetExhausted, RateBudget
from sova.providers.base import BarData, MarketDataSource, SourceCheck, SourceUnavailable

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)


class FakeSource(MarketDataSource):
    def __init__(self, name, asset_classes=frozenset(), fail=False, configured=True, bars=None):
        self.name = name
        self.asset_classes = frozenset(asset_classes)
        self._fail = fail
        self._configured = configured
        self._bars = bars or []
        self.calls = 0

    def is_configured(self):
        return self._configured

    def get_bars(self, symbol, timeframe, start, end):
        self.calls += 1
        if self._fail:
            raise SourceUnavailable(f"{self.name} down")
        return self._bars

    def check(self):
        return SourceCheck(self.name, True, "fake")


def _bar(price="100"):
    p = Decimal(price)
    return BarData(ts=NOW, open=p, high=p, low=p, close=p, volume=Decimal("1"))


# ----------------------------------------------------------------- rate budget
def test_rate_budget_consumes_then_exhausts():
    budget = RateBudget("t", per_minute=2, per_day=3)
    budget.consume()
    budget.consume()
    assert not budget.available()
    with pytest.raises(BudgetExhausted):
        budget.consume()
    assert budget.remaining_today() == 1


# ------------------------------------------------------------- fallback chain
def test_chain_uses_first_supporting_source():
    primary = FakeSource("alpaca", {"equity"}, bars=[_bar("101")])
    fallback = FakeSource("yfinance", bars=[_bar("99")])
    chain = FallbackMarketData([primary], fallback)
    bars = chain.get_bars("SPY", "1d", NOW - timedelta(days=1), NOW, asset_class="equity")
    assert bars[0].close == Decimal("101") and chain.last_source == "alpaca"
    assert fallback.calls == 0


def test_chain_skips_unsupported_and_unconfigured_and_failing_sources():
    fx_only = FakeSource("twelvedata", {"forex"}, bars=[_bar("1")])
    unconfigured = FakeSource("tiingo", {"equity"}, configured=False, bars=[_bar("2")])
    failing = FakeSource("massive", {"equity"}, fail=True)
    fallback = FakeSource("yfinance", bars=[_bar("99")])
    chain = FallbackMarketData([fx_only, unconfigured, failing], fallback)
    bars = chain.get_bars("SPY", "1d", NOW - timedelta(days=1), NOW, asset_class="equity")
    assert bars[0].close == Decimal("99") and chain.last_source == "yfinance"
    assert fx_only.calls == 0 and unconfigured.calls == 0 and failing.calls == 1


def test_chain_raises_when_everything_fails():
    chain = FallbackMarketData([FakeSource("a", fail=True)], FakeSource("yf", fail=True))
    with pytest.raises(SourceUnavailable, match="all sources failed"):
        chain.get_bars("SPY", "1d", NOW, NOW)


# ------------------------------------------------------------ yfinance frames
def test_frame_to_bars_converts_utc_decimal_and_skips_nan():
    idx = pd.to_datetime(["2026-09-01", "2026-09-02", "2026-09-03"]).tz_localize("America/New_York")
    df = pd.DataFrame(
        {
            "Open": [1.5, float("nan"), 3.25],
            "High": [2, 2, 4],
            "Low": [1, 1, 3],
            "Close": [1.75, 2, 3.5],
            "Volume": [1000, 0, 2000],
        },
        index=idx,
    )
    bars = frame_to_bars(df)
    assert len(bars) == 2
    assert bars[0].ts.tzinfo is UTC and bars[0].ts.hour == 4  # 00:00 NY == 04:00 UTC (EDT)
    assert bars[0].open == Decimal("1.5") and bars[1].volume == Decimal("2000")


def test_frame_to_bars_empty():
    assert frame_to_bars(pd.DataFrame()) == []


# ------------------------------------------------------------- canonicalizer
def test_normalize_title_strips_stopwords_and_orders():
    a = normalize_title("BREAKING: Iran seizes tanker in the Strait of Hormuz, oil jumps")
    b = normalize_title("Iran seizes tanker in Strait of Hormuz; oil jumps — live updates")
    assert a == b == "iran seizes tanker strait hormuz oil jumps"


def test_dedup_key_same_story_same_day_matches_different_day_differs():
    d1 = datetime(2026, 9, 5, 8, tzinfo=UTC)
    d2 = datetime(2026, 9, 5, 20, tzinfo=UTC)
    d3 = datetime(2026, 9, 6, 1, tzinfo=UTC)
    t = "OPEC+ agrees output cut of 1 million barrels"
    assert dedup_key(t, d1) == dedup_key("OPEC+ agrees to output cut of 1 million barrels", d2)
    assert dedup_key(t, d1) != dedup_key(t, d3)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Fed holds rates steady, signals cut in December", "macro.rates"),
        ("OPEC output cut lifts Brent above $90", "energy.supply"),
        ("Nvidia earnings beat; guidance raised", "corporate.earnings"),
        ("US imposes new sanctions on Russian oil exports", "geopolitics.sanctions"),
        ("Local bakery wins award", "general.news"),
    ],
)
def test_classify_taxonomy(text, expected):
    assert classify(text)[0] == expected


def test_ingestion_jobs_register_on_scheduler():
    from sova.providers.scheduler.local import LocalScheduler
    from sova.worker.jobs import register_ingestion_jobs

    scheduler = LocalScheduler()
    register_ingestion_jobs(scheduler)
    ids = {job.id for job in scheduler._scheduler.get_jobs()}
    assert {"ingest.news", "bars.us", "bars.in", "bars.24x7"} <= ids


def test_rss_strip_html_decodes_entities_and_tags():
    from sova.ingestion.news.rss_source import _strip_html

    raw = "S&amp;P 500 &amp;amp; Dow <b>slip</b>&nbsp;today"
    assert _strip_html(raw) == "S&P 500 & Dow slip today"


def test_chain_treats_unsupported_timeframe_as_unavailable():
    from sova.ingestion.marketdata.yfinance_source import YFinanceSource

    with pytest.raises(SourceUnavailable):
        YFinanceSource().get_bars("SPY", "3h", NOW - timedelta(days=1), NOW)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Option strike price rises as volatility jumps", "general.news"),
        ("Bill Gates donates to foundation", "general.news"),
        ("Returns fell across the board this quarter", "general.news"),
        ("Drone strike hits Saudi refinery", "geopolitics.conflict"),
        ("Activist takes 5% stake in retailer", "filing.institutional"),
    ],
)
def test_classify_avoids_ambiguous_finance_words(text, expected):
    assert classify(text)[0] == expected


def test_chain_falls_through_when_a_source_returns_no_bars():
    """Alpaca answers 200 + [] for symbols it does not carry (NSE names, futures); an
    empty result must not end the chain before the universal yfinance fallback."""
    empty = FakeSource("alpaca", {"equity"}, bars=[])
    fallback = FakeSource("yfinance", bars=[_bar("1145")])
    chain = FallbackMarketData([empty], fallback)
    bars = chain.get_bars("RELIANCE.NS", "1d", NOW - timedelta(days=1), NOW, asset_class="equity")
    assert bars[0].close == Decimal("1145") and chain.last_source == "yfinance"
    # an empty answer from the LAST resort is still a legitimate (empty) answer
    chain2 = FallbackMarketData([], FakeSource("yfinance", bars=[]))
    assert chain2.get_bars("ZZNOBARS", "1d", NOW - timedelta(days=1), NOW) == []
