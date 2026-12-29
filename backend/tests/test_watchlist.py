"""The Desk's watchlist and the call end dates on a holding."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sova.api.v1 import access, portfolio, watchlist
from sova.models import Bar
from tests.conftest import requires_db
from tests.test_api_v1_m2 import _agent, _instrument, _owner, _prediction, _viewer

pytestmark = requires_db


def test_a_group_shows_closes_open_calls_and_only_what_the_viewer_may_see(db_session, monkeypatch):
    inst = _instrument(db_session)
    lists = [{"name": "Mine", "symbols": [inst.symbol, "NOT-SEEDED"]}]
    monkeypatch.setattr(watchlist, "groups", lambda: lists)
    start = datetime(2026, 11, 2, 5, tzinfo=UTC)
    for i in range(30):
        c = 100 + i
        db_session.add(
            Bar(instrument_id=inst.id, ts=start + timedelta(days=i), timeframe="1d",
                open=c, high=c, low=c, close=c)
        )  # fmt: skip
    now = datetime.now(UTC)
    _prediction(db_session, _agent(db_session), inst, registered=now - timedelta(hours=1))
    owner = _owner(db_session)
    book = access.portfolio_for(db_session, owner)
    (group,) = watchlist.watchlist(db_session, owner, book)
    (row,) = group.rows  # a symbol that is not seeded is left out
    assert (row.close, row.change_pct, row.month_pct) == (129.0, 0.78, 19.44)
    assert len(row.closes) == 22 and row.open_calls == 1 and row.held_by == []
    guest = _viewer(db_session, ["performance"])
    (row,) = watchlist.watchlist(db_session, guest, book)[0].rows
    assert row.open_calls is None and row.held_by is None and row.close == 129.0


def test_the_shipped_groups_name_seeded_instruments():
    import yaml

    seed = yaml.safe_load((watchlist.PATH.parent / "instruments.yaml").read_text())
    rows = seed if isinstance(seed, list) else [r for v in seed.values() for r in v]
    known = {r["symbol"] for r in rows if isinstance(r, dict)}
    assert {s for g in watchlist.groups() for s in g["symbols"]} <= known


def test_a_holding_says_when_its_call_ends(db_session):
    owner = _owner(db_session)
    book = access.portfolio_for(db_session, owner)
    rows = [r for g in portfolio.positions(db_session, owner, book).groups for r in g.rows]
    followed = [r for r in rows if r.strategy == "call_follower"]
    if not followed:
        pytest.skip("this database holds nothing bought on a call")
    assert all(r.calls >= 1 and r.call_ends_at <= r.last_call_ends_at for r in followed)
    assert all(r.calls == 0 and r.call_ends_at is None for r in rows if r.strategy == "momentum_us")
