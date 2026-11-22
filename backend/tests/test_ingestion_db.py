"""Ingestion pipeline against live Postgres: seed pack, entity linking,
document dedup, event canonicalization, and strategy attribution columns."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from sova.ingestion.entities.linker import link
from sova.ingestion.news.service import ingest_source
from sova.knowledge.seed_loader import run_seed
from sova.models import Claim, Document, Event, Instrument, Portfolio, Position, Strategy, User
from sova.providers.base import NewsItem, NewsSource, SourceCheck
from tests.conftest import requires_db, seed_pack

pytestmark = requires_db

NOW = datetime(2026, 9, 5, 12, 0, tzinfo=UTC)


class FakeNews(NewsSource):
    name = "fake.news"
    kind = "api"

    def __init__(self, items):
        self._items = items

    def fetch(self, since, limit=100):
        return self._items[:limit]

    def check(self):
        return SourceCheck(self.name, True, "fake")


def test_seed_pack_loads_idempotently(db_session):
    first = run_seed(db_session)
    assert first.sources >= 15 and first.instruments >= 30 and first.entities >= 40
    n_after_first = db_session.execute(select(func.count()).select_from(Instrument)).scalar_one()
    second = run_seed(db_session)
    assert second.instruments == first.instruments
    n_after_second = db_session.execute(select(func.count()).select_from(Instrument)).scalar_one()
    assert n_after_second == n_after_first  # idempotent: no duplicates on re-run
    tna = db_session.execute(
        select(Instrument).where(Instrument.symbol == "TNA", Instrument.exchange == "ARCA")
    ).scalar_one()
    assert tna.constraints["max_holding_days"] == 1 and tna.constraints["leveraged"] == 3
    rel = db_session.execute(
        select(Instrument).where(Instrument.symbol == "RELIANCE.NS", Instrument.exchange == "NSE")
    ).scalar_one()
    assert rel.entity_id is not None  # linked to the Reliance company entity


def test_entity_linker_finds_tickers_countries_commodities(db_session):
    seed_pack(db_session)
    res = link(
        db_session,
        "Iran seizes tanker near Hormuz; Brent crude jumps, $XOM and NVDA rally",
        explicit_symbols=["AAPL"],
    )
    symbols = {db_session.get(Instrument, i).symbol for i in res.instrument_ids}
    assert {"XOM", "NVDA", "AAPL"} <= symbols
    assert "IR" in res.countries and "Crude Oil" in res.commodities
    assert len(res.entity_ids) >= 3  # Iran, Crude Oil, Exxon


def test_news_ingest_dedups_and_canonicalizes(db_session):
    import uuid

    from sova.ingestion.events.canonicalizer import dedup_key
    from sova.models import Source

    seed_pack(db_session)
    nonce = uuid.uuid4().hex[:8]  # keep titles unique vs. whatever the live DB holds
    opec_a = f"OPEC+ agrees output cut of 1 million barrels per day sources say {nonce}"
    opec_b = f"OPEC+ agrees to output cut of 1 million barrels per day sources say {nonce}"
    fed = f"Fed holds rates steady in surprise test move {nonce}"
    items = [
        NewsItem(opec_a, f"https://a/{nonce}/1", NOW, "Brent jumped."),
        NewsItem(opec_b, f"https://b/{nonce}/2", NOW + timedelta(hours=2), "Saudi Arabia led it."),
        NewsItem(fed, f"https://c/{nonce}/3", NOW, "Powell signals patience.", symbols=["SPY"]),
        NewsItem(opec_a, f"https://a/{nonce}/1", NOW),  # exact dup
    ]
    stats = ingest_source(db_session, FakeNews(items))
    assert stats.fetched == 4 and stats.new_documents == 3 and stats.duplicates == 1
    assert stats.new_events == 2  # two OPEC articles collapse onto one event
    assert stats.linked_instruments >= 1

    opec = db_session.execute(
        select(Event).where(Event.dedup_key == dedup_key(opec_a, NOW))
    ).scalar_one()
    assert opec.event_type == "energy.supply"
    assert opec.attrs["source_count"] == 2
    assert "country:SA" in opec.tags and "commodity:crude_oil" in opec.tags
    claims = db_session.execute(
        select(func.count()).select_from(Claim).where(Claim.event_id == opec.id)
    ).scalar_one()
    assert claims == 2

    again = ingest_source(db_session, FakeNews(items))
    assert again.new_documents == 0 and again.duplicates == 4 and again.new_events == 0
    src = db_session.execute(select(Source).where(Source.name == "fake.news")).scalar_one()
    n_docs = db_session.execute(
        select(func.count()).select_from(Document).where(Document.source_id == src.id)
    ).scalar_one()
    assert n_docs == 3


def test_positions_are_attributed_per_strategy(db_session):
    user = User(email="o@example.com", display_name="Owner", role="owner")
    db_session.add(user)
    db_session.flush()
    pf = Portfolio(owner_id=user.id, name="P", initial_capital=Decimal("1000"))
    inst = Instrument(symbol="ZZZT", exchange="TEST", asset_class="equity")
    s1 = Strategy(key="s.one", name="One", family="quant", status="paused")  # new status
    s2 = Strategy(key="s.two", name="Two", family="quant")
    db_session.add_all([pf, inst, s1, s2])
    db_session.flush()
    db_session.add_all(
        [
            Position(
                portfolio_id=pf.id,
                strategy_id=s1.id,
                instrument_id=inst.id,
                quantity=Decimal("1"),
                avg_cost=Decimal("1"),
            ),
            Position(
                portfolio_id=pf.id,
                strategy_id=s2.id,
                instrument_id=inst.id,
                quantity=Decimal("2"),
                avg_cost=Decimal("1"),
            ),
            Position(
                portfolio_id=pf.id,
                strategy_id=None,
                instrument_id=inst.id,
                quantity=Decimal("3"),
                avg_cost=Decimal("1"),
            ),
        ]
    )
    db_session.flush()
    # NULLS NOT DISTINCT: a second manual (NULL-strategy) row must be rejected.
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with db_session.begin_nested():
            db_session.add(
                Position(
                    portfolio_id=pf.id,
                    strategy_id=None,
                    instrument_id=inst.id,
                    quantity=Decimal("4"),
                    avg_cost=Decimal("1"),
                )
            )
            db_session.flush()


def test_linker_word_boundaries_and_aliases(db_session):
    from sova.models import Entity

    seed_pack(db_session)
    res = link(
        db_session,
        "Goldman Sachs upgrades Apple's outlook; tell us more about Indiana and Silver Lake",
    )
    assert res.commodities == [] and res.countries == []  # no Gold, no US, no India, no Silver
    names = {db_session.get(Entity, e).name for e in res.entity_ids}
    assert "Apple" in names and "Gold" not in names

    res2 = link(db_session, "OPEC+ and the Fed both meet this week; RBI holds; U.S. crude jumps")
    names2 = {db_session.get(Entity, e).name for e in res2.entity_ids}
    assert {
        "OPEC",
        "Federal Reserve",
        "Reserve Bank of India",
        "Crude Oil",
        "United States",
    } <= names2
    assert res2.countries == ["US"]


def test_event_type_hint_beats_keyword_taxonomy(db_session):
    import uuid

    from sova.ingestion.events.canonicalizer import dedup_key

    seed_pack(db_session)
    nonce = uuid.uuid4().hex[:8]
    title = f"Europe fought Russian forces near border town {nonce}"
    item = NewsItem(
        title,
        f"https://g/{nonce}",
        NOW,
        None,
        raw={"event_type_hint": "geopolitics.conflict", "goldstein": -10},
    )
    ingest_source(db_session, FakeNews([item]))
    ev = db_session.execute(
        select(Event).where(Event.dedup_key == dedup_key(title, NOW))
    ).scalar_one()
    assert ev.event_type == "geopolitics.conflict" and "geopolitics.conflict" in ev.tags
