"""core_index: buys every fund once in equal shares, holds, and evens out only a large drift."""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sova.cli import _ensure_base_allocation, set_owner_reserve
from sova.execution import portfolio as pf
from sova.models import AuditLog, Strategy
from sova.strategies.core_index import CoreIndex
from tests.conftest import requires_db


class Ctx:
    def __init__(self, held=None, prices=None, config=None, money=3000):
        self.money = money
        self.strategy = SimpleNamespace(config=config or {})
        self.held = {k: Decimal(v) for k, v in (held or {}).items()}
        self.prices = {"QQQ": 100, "VTI": 100, "VOO": 100} if prices is None else prices

    def bucket(self):
        return Decimal(self.money)

    def positions(self):
        return self.held

    def bars(self, symbol, n, timeframe="1d"):
        price = self.prices.get(symbol)
        return [SimpleNamespace(close=Decimal(price))] if price else []


def _signals(ctx):
    out = CoreIndex().on_schedule(ctx)
    for signal in out:
        signal.validate()  # what the engine asks of it before anything else
    return [(s.symbol, s.action) for s in out]


def test_buys_each_fund_once_in_equal_shares_then_holds():
    out = CoreIndex().on_schedule(Ctx())
    assert [(s.symbol, s.action) for s in out] == [("QQQ", "buy"), ("VTI", "buy"), ("VOO", "buy")]
    assert all(round(s.size_pct_of_bucket, 2) == 32.67 for s in out)
    assert _signals(Ctx(held={"QQQ": 10, "VTI": 10, "VOO": 11})) == []


def test_evens_out_a_fund_that_drifted_far_and_waits_for_a_missing_price():
    held = {"QQQ": 13, "VTI": 10, "VOO": 10}
    assert _signals(Ctx(held=held)) == [("QQQ", "rebalance")]
    assert _signals(Ctx(prices={"QQQ": 100, "VTI": 100})) == [("QQQ", "buy"), ("VTI", "buy")]


def test_more_or_less_money_moves_every_fund():
    held = {"QQQ": 10, "VTI": 10, "VOO": 10}
    for money in (6000, 1500):
        assert {a for _, a in _signals(Ctx(held=held, money=money))} == {"rebalance"}
    assert _signals(Ctx(held=held, money=0)) == []  # paused or without an allocation: hold


def test_the_funds_are_config():
    assert _signals(Ctx(prices={"SCHB": 10}, config={"universe": ["SCHB"]})) == [("SCHB", "buy")]


@requires_db
def test_the_owner_can_lower_the_reserve_and_it_is_audited(db_session):
    portfolio = pf.ensure_default_portfolio(
        db_session,
        name=f"test:{uuid.uuid4().hex[:6]}",
        initial_capital="100000",
        reserved_capital="20000",
        owner_email=f"{uuid.uuid4().hex[:6]}@test.local",
    )
    assert set_owner_reserve(db_session, portfolio, Decimal(10000)) == 20000
    assert portfolio.reserved_capital == 10000
    row = db_session.execute(
        select(AuditLog).where(
            AuditLog.action == "portfolio.reserve_changed", AuditLog.object_id == str(portfolio.id)
        )
    ).scalar_one()
    assert row.before == {"reserved_capital": "20000"}
    for bad in (None, Decimal(-1), Decimal(10**9)):
        with pytest.raises(ValueError):
            set_owner_reserve(db_session, portfolio, bad)


@requires_db
def test_a_strategy_that_cannot_trade_gets_no_share_of_the_money(db_session):
    portfolio = pf.ensure_default_portfolio(
        db_session, name=f"test:{uuid.uuid4().hex[:6]}", owner_email=f"{uuid.uuid4().hex}@t.local"
    )
    row = Strategy(key=f"t_{uuid.uuid4().hex[:6]}", name="Advises", family="ai", status="paper")
    db_session.add(row)
    db_session.flush()
    assert _ensure_base_allocation(db_session, portfolio, row, 10, advisory=True).target_pct == 0
