"""Risk engine: exposure to one active intelligence theme across all strategies."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from sova.models import Decision, Fill, Lot, Order, Position, Prediction, RiskLimit, Signal, Theme
from sova.risk.engine import DEFAULTS, RiskEngine
from tests.conftest import own_rows_only, requires_db
from tests.test_risk_engine import (
    NOW,
    _bars,
    _hold,
    _instrument,
    _proposal,
    _result,
    _world,
)

pytestmark = requires_db
CHECK = "news_theme_exposure"


def _theme(session, symbols, *, status="active", first_seen=NOW - timedelta(days=3)):
    theme = Theme(
        title="ZZ test theme",
        status=status,
        first_seen_at=first_seen,
        last_event_at=NOW,
        attrs={"affected": [{"symbol": s, "direction": "down", "why": "x"} for s in symbols]},
    )
    session.add(theme)
    session.flush()
    return theme


def _setup(db_session, n=3, count_affected=True):
    own_rows_only(db_session, Theme)  # the live themes must not decide a test
    w = _world(db_session, target="60", hi="80")
    insts = [_instrument(db_session, f"{w.nonce}{k}") for k in range(n)]
    for inst in insts:
        _bars(db_session, inst)
    if count_affected:  # off by default (DEFAULTS); most cases here test the wider rule
        db_session.add(
            RiskLimit(
                portfolio_id=w.portfolio.id, key="news_theme_count_affected", value={"pct": 1}
            )
        )
        db_session.flush()
    return w, insts, RiskEngine(db_session)


def _call(session, w, theme, inst):
    pred = Prediction(
        claim="theme call",
        instrument_id=inst.id,
        direction="down",
        horizon_end=NOW + timedelta(days=5),
        confidence=Decimal("0.6"),
        attrs={"theme_id": str(theme.id)},
    )
    session.add(pred)
    session.flush()
    signal = Signal(
        strategy_id=w.strategy.id, prediction_id=pred.id, instrument_id=inst.id, action="buy"
    )
    session.add(signal)
    session.flush()
    return pred, signal


def _order(session, w, inst, qty, *, signal=None, status="new", fill_price=None):
    """decision -> order for a call (optionally filled into a lot and a position)."""
    decision = Decision(
        portfolio_id=w.portfolio.id,
        signal_id=signal.id if signal is not None else None,
        instrument_id=inst.id,
        decided_by_kind="system",
        action="buy",
        quantity=Decimal(qty),
        reason="test",
        status="approved",
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=w.portfolio.id,
        strategy_id=w.strategy.id,
        instrument_id=inst.id,
        side="buy",
        quantity=Decimal(qty),
        status=status,
        placed_at=NOW - timedelta(hours=2),
    )
    session.add(order)
    session.flush()
    if fill_price is not None:
        at = NOW - timedelta(hours=1)
        fill = Fill(
            order_id=order.id, quantity=Decimal(qty), price=Decimal(fill_price), filled_at=at
        )
        session.add(fill)
        session.flush()
        session.add_all(
            [
                Lot(
                    portfolio_id=w.portfolio.id,
                    strategy_id=w.strategy.id,
                    instrument_id=inst.id,
                    open_fill_id=fill.id,
                    quantity=Decimal(qty),
                    quantity_remaining=Decimal(qty),
                    cost_basis_per_unit=Decimal(fill_price),
                    opened_at=at,
                ),
                Position(
                    portfolio_id=w.portfolio.id,
                    strategy_id=w.strategy.id,
                    instrument_id=inst.id,
                    quantity=Decimal(qty),
                    avg_cost=Decimal(fill_price),
                ),
            ]
        )
        session.flush()
    return order


def _eval(engine, w, notional, inst, **kw):
    return _result(engine.evaluate(_proposal(w, notional, inst=inst, **kw), now=NOW), CHECK)


def test_cap_counts_affected_instruments_across_strategies(db_session):
    w, (a, b, c), engine = _setup(db_session)
    assert DEFAULTS["news_theme_exposure_pct"] == Decimal("15")
    r = _eval(engine, w, "5000", a)
    assert r.passed and "none of the 0 active theme(s)" in r.detail
    theme = _theme(db_session, [a.symbol, b.symbol.lower()])
    _hold(db_session, w, a, "60", "100")  # 6 % under the test strategy
    _hold(db_session, w, a, "40", "100", strategy_id=None)  # 4 % owner/manual: also counts
    r = _eval(engine, w, "4000", b)
    assert r.passed and "10000.00 -> 14000.00 (14.00% of capital; cap 15%" in r.detail
    r = _eval(engine, w, "6000", b)
    assert not r.passed and "16.00% of capital" in r.detail and "over the cap" in r.detail
    assert f"T-{str(theme.id)[:8]}" in r.detail and "(affected)" in r.detail
    assert _eval(engine, w, "6000", c).passed  # not tied to the theme
    r = _eval(engine, w, "6000", a, side="sell")  # reduces: always passes
    assert r.passed and "sell or closing" in r.detail

    # the owner's per-portfolio limit overrides the default
    db_session.add(
        RiskLimit(portfolio_id=w.portfolio.id, key="news_theme_exposure_pct", value={"pct": 25})
    )
    db_session.flush()
    r = _eval(engine, w, "6000", b)
    assert r.passed and "cap 25%" in r.detail


def test_dormant_and_not_yet_existing_themes_do_not_count(db_session):
    w, (a, b, _), engine = _setup(db_session)
    dormant = _theme(db_session, [a.symbol, b.symbol], status="dormant")
    future = _theme(db_session, [a.symbol, b.symbol], first_seen=NOW + timedelta(days=1))
    _hold(db_session, w, a, "140", "100")
    assert "none of the 0 active" in _eval(engine, w, "6000", b).detail
    dormant.status = "active"
    assert not _eval(engine, w, "6000", b).passed
    dormant.status, future.first_seen_at = "dormant", NOW - timedelta(hours=1)
    assert not _eval(engine, w, "6000", b).passed


def test_an_instrument_in_several_themes_is_checked_against_each(db_session):
    w, (a, b, c), engine = _setup(db_session)
    light = _theme(db_session, [a.symbol])
    heavy = _theme(db_session, [a.symbol, b.symbol, c.symbol])
    _hold(db_session, w, b, "70", "100")
    _hold(db_session, w, c, "60", "100")
    r = _eval(engine, w, "3000", a)  # light: 3 %, heavy: 13 % + 3 % = 16 %
    assert not r.passed and "2 theme(s) checked" in r.detail
    assert f"over the cap: T-{str(heavy.id)[:8]}" in r.detail
    assert f"T-{str(light.id)[:8]}" not in r.detail.split("over the cap")[1]
    assert _eval(engine, w, "1500", a).passed


def test_calls_link_proxies_and_pending_buys_count(db_session):
    w, (a, proxy, other), engine = _setup(db_session)
    theme = _theme(db_session, [a.symbol])  # the proxy is NOT in the affected list
    _, sig = _call(db_session, w, theme, proxy)
    _order(db_session, w, proxy, "80", signal=sig, status="filled", fill_price="100")  # 8 %
    rows = engine.news_theme_exposures(w.portfolio, NOW)
    assert [(r.held, r.pending) for r in rows] == [(Decimal("8000"), Decimal("0"))]
    assert rows[0].legs[0][0] == proxy.symbol and rows[0].legs[0][3] == "call"
    assert _eval(engine, w, "6000", a).passed  # 14 %
    _order(db_session, w, a, "20", status="new")  # a deferred buy of an affected name: 2 %
    r = _eval(engine, w, "6000", a)
    assert not r.passed and "pending buys 2000.00" in r.detail and "16.00%" in r.detail
    _, sig2 = _call(db_session, w, theme, other)
    pending = _order(db_session, w, other, "30", signal=sig2, status="submitted")  # via call: 3 %
    assert "13000.00 -> 14000.00" in _eval(engine, w, "1000", a).detail
    pending.status = "cancelled"
    db_session.flush()
    assert "10000.00 -> 11000.00" in _eval(engine, w, "1000", a).detail
    # closing the lot removes the link
    lot = db_session.execute(select(Lot).where(Lot.instrument_id == proxy.id)).scalar_one()
    lot.quantity_remaining = Decimal("0")
    pos = db_session.execute(
        select(Position).where(Position.instrument_id == proxy.id)
    ).scalar_one()
    db_session.delete(pos)
    db_session.flush()
    assert "2000.00 -> 3000.00" in _eval(engine, w, "1000", a).detail


def test_a_proposal_from_a_theme_call_is_checked_against_that_theme(db_session):
    w, (a, inverse, _), engine = _setup(db_session)
    theme = _theme(db_session, [a.symbol])
    _hold(db_session, w, a, "120", "100")  # 12 %
    assert "none of the 1 active" in _eval(engine, w, "4000", inverse).detail  # no link known
    pred, _sig = _call(db_session, w, theme, inverse)  # the undecided buy signal for the call
    r = _eval(engine, w, "4000", inverse)
    assert not r.passed and "(call)" in r.detail and "16.00%" in r.detail
    assert _eval(engine, w, "2000", inverse).passed
    # once the signal has a decision it no longer marks later proposals
    _order(db_session, w, inverse, "1", signal=_sig, status="cancelled")
    assert "none of the 1 active" in _eval(engine, w, "4000", inverse).detail
    r = _eval(engine, w, "4000", inverse, prediction_id=pred.id)  # the caller names the call
    assert not r.passed and "(call)" in r.detail


def test_affected_list_membership_does_not_count_by_default(db_session):
    """The model-written affected list names broad ETFs; by default only money put on a
    theme's own calls counts, so an unrelated buy of a listed symbol is not capped."""
    assert DEFAULTS["news_theme_count_affected"] == Decimal("0")
    w, (a, b, _), engine = _setup(db_session, count_affected=False)
    _theme(db_session, [a.symbol, b.symbol])
    r = _eval(engine, w, "18000", a)  # 18 % of capital, above the 15 % cap
    assert r.passed and "tied to none" in r.detail
