"""Risk engine (design §9): one test per check incl. fail-closed cases, plus the
all-pass happy path. Runs against live Postgres inside the rolled-back db_session;
every row carries a nonce and every query is scoped to this test's portfolio."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from sova.execution import portfolio as pf
from sova.models import (
    Allocation,
    AuditLog,
    Bar,
    Decision,
    Entity,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Position,
    RiskLimit,
    Strategy,
    User,
)
from sova.providers.base import LiveTradingLockedError
from sova.risk.engine import BREAKER_ACTION, CHECKS, ProposedTrade, RiskEngine
from tests.conftest import requires_db

pytestmark = requires_db

# Pinned mid-day clock: every evaluate() call passes now=NOW and all fixtures are built
# relative to it, so "opened today"/"today's P&L" cannot straddle a UTC midnight when the
# suite runs at 00:xx UTC (it did, on 2026-09-20). Instruments are crypto (24/7), so the
# weekday is irrelevant (lessons/0008).
NOW = datetime(2026, 9, 16, 15, 0, tzinfo=UTC)
TODAY0 = NOW.replace(hour=0, minute=0, second=0)


def _nonce() -> str:
    return uuid.uuid4().hex[:8].upper()


@dataclass
class World:
    nonce: str
    user: User
    portfolio: Portfolio
    strategy: Strategy
    allocation: Allocation
    instrument: Instrument


def _instrument(session, nonce, *, symbol=None, asset_class="crypto", currency="USD", **kw):
    # crypto = 24/7 market: last session close is always today 00:00 UTC, so NOW-relative
    # bars are deterministic regardless of weekday/holiday (same trick as the scorer tests)
    inst = Instrument(
        symbol=symbol or f"ZZ{nonce}",
        exchange=f"T{nonce}",
        asset_class=asset_class,
        currency=currency,
        **kw,
    )
    session.add(inst)
    session.flush()
    return inst


def _bars(session, inst, *, days=25, close="100", volume="1000000", end_days_ago=0):
    for k in range(days):
        ts = TODAY0 - timedelta(days=end_days_ago + k)
        c = Decimal(close)
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=ts,
                timeframe="1d",
                open=c,
                high=c,
                low=c,
                close=c,
                volume=Decimal(volume) if volume is not None else None,
                source="test",
            )
        )
    session.flush()


def _world(
    session,
    *,
    capital="100000",
    reserve="0",
    status="paper",
    target="20",
    lo="10",
    hi="30",
    loss_limit=None,
    bars=True,
    constraints=None,
) -> World:
    nonce = _nonce()
    user = User(email=f"risk-{nonce}@example.com", display_name=f"Risk {nonce}", role="owner")
    session.add(user)
    session.flush()
    portfolio = Portfolio(
        owner_id=user.id,
        name=f"risk-{nonce}",
        mode="paper",
        initial_capital=Decimal(capital),
        reserved_capital=Decimal(reserve),
    )
    strategy = Strategy(
        key=f"test.risk.{nonce}",
        name=f"Risk {nonce}",
        family="quant",
        markets=["crypto"],
        status=status,
    )
    session.add_all([portfolio, strategy])
    session.flush()
    allocation = Allocation(
        portfolio_id=portfolio.id,
        strategy_id=strategy.id,
        target_pct=Decimal(target),
        min_pct=Decimal(lo) if lo is not None else None,
        max_pct=Decimal(hi) if hi is not None else None,
        loss_limit_pct=Decimal(loss_limit) if loss_limit is not None else None,
        set_by_kind="user",
        set_by_id="owner",
        effective_from=NOW - timedelta(days=30),
    )
    session.add(allocation)
    inst = _instrument(session, nonce, constraints=constraints or {})
    if bars:
        _bars(session, inst)
    session.flush()
    return World(nonce, user, portfolio, strategy, allocation, inst)


def _fill(session, w: World, inst: Instrument, side, qty, price, at, sid, fee="0") -> Fill:
    """decision -> order -> fill, stamped `at` (the ledger reads fills, so fixtures must
    write real ones: cash, today's P&L and start-of-day positions all derive from them)."""
    qty, price = Decimal(qty), Decimal(price)
    decision = Decision(
        portfolio_id=w.portfolio.id,
        instrument_id=inst.id,
        decided_by_kind="system",
        decided_by_id="test",
        action=side,
        quantity=qty,
        notional=qty * price,
        reason="test fixture",
        status="executed",
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=w.portfolio.id,
        strategy_id=sid,
        instrument_id=inst.id,
        side=side,
        quantity=qty,
        mode="paper",
        broker="sim",
        status="filled",
        placed_at=at,
    )
    session.add(order)
    session.flush()
    fill = Fill(order_id=order.id, quantity=qty, price=price, fee=Decimal(fee), filled_at=at)
    session.add(fill)
    session.flush()
    return fill


def _hold(
    session,
    w: World,
    inst: Instrument,
    qty,
    cost,
    *,
    strategy_id="default",
    opened_at=None,
    closed=False,
    realized=None,
):
    """Buy fill at `opened_at` -> lot (+ position). `closed=True` also writes the sell
    fill (today, 30 min ago) that realized `realized`, so fills and positions agree."""
    sid = w.strategy.id if strategy_id == "default" else strategy_id
    qty, cost = Decimal(qty), Decimal(cost)
    opened_at = opened_at or NOW - timedelta(hours=1)
    fill = _fill(session, w, inst, "buy", qty, cost, opened_at, sid)
    closed_at = NOW - timedelta(minutes=30)
    lot = Lot(
        portfolio_id=w.portfolio.id,
        strategy_id=sid,
        instrument_id=inst.id,
        open_fill_id=fill.id,
        quantity=qty,
        quantity_remaining=Decimal("0") if closed else qty,
        cost_basis_per_unit=cost,
        opened_at=opened_at,
        closed_at=closed_at if closed else None,
        realized_pnl=Decimal(realized) if realized is not None else None,
    )
    session.add(lot)
    if closed:
        exit_px = cost + Decimal(realized or 0) / qty
        _fill(session, w, inst, "sell", qty, exit_px, closed_at, sid)
    else:
        pos = session.execute(
            select(Position).where(
                Position.portfolio_id == w.portfolio.id,
                Position.instrument_id == inst.id,
                Position.strategy_id == sid,
            )
        ).scalar_one_or_none()
        if pos is None:
            session.add(
                Position(
                    portfolio_id=w.portfolio.id,
                    strategy_id=sid,
                    instrument_id=inst.id,
                    quantity=qty,
                    avg_cost=cost,
                )
            )
        else:
            pos.quantity += qty
    session.flush()
    return lot


def _sell(session, w: World, inst: Instrument, qty, price, *, at=None, strategy_id="default"):
    """Sell fill through the ledger's own FIFO/position helpers (what the engine does)."""
    sid = w.strategy.id if strategy_id == "default" else strategy_id
    at = at or NOW - timedelta(minutes=30)
    fill = _fill(session, w, inst, "sell", qty, price, at, sid)
    realized, _ = pf.close_lots_fifo(session, w.portfolio, sid, inst, fill, at)
    pf.apply_fill_to_position(
        session, w.portfolio.id, sid, inst.id, "sell", fill.quantity, fill.price, at
    )
    return realized


def _daily_bars(session, inst, closes):
    """1d bars for today, yesterday, ... (newest first)."""
    for k, close in enumerate(closes):
        c = Decimal(close)
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=TODAY0 - timedelta(days=k),
                timeframe="1d",
                open=c,
                high=c,
                low=c,
                close=c,
                volume=Decimal(1e6),
            )
        )
    session.flush()


def _breaker_rows(session, portfolio):
    return (
        session.execute(
            select(AuditLog).where(
                AuditLog.action == BREAKER_ACTION, AuditLog.object_id == str(portfolio.id)
            )
        )
        .scalars()
        .all()
    )


def _proposal(w: World, notional, side="buy", inst=None, **kw) -> ProposedTrade:
    inst = inst or w.instrument
    return ProposedTrade(
        portfolio_id=w.portfolio.id,
        symbol=inst.symbol,
        side=side,
        notional=Decimal(notional),
        strategy_id=kw.pop("strategy_id", w.strategy.id),
        instrument_id=inst.id,
        **kw,
    )


def _result(results, check):
    return next(r for r in results if r.check == check)


# ------------------------------------------------------------------ happy path
def test_all_checks_pass_happy_path(db_session):
    w = _world(db_session)
    engine = RiskEngine(db_session)
    ok, results = engine.approves(_proposal(w, "5000", quantity=Decimal("50")), now=NOW)
    assert [r.check for r in results] == list(CHECKS)
    assert ok, RiskEngine.explain(results)
    text = RiskEngine.explain(results)
    assert text.startswith("verdict: APPROVED (14/14")
    assert all(r.as_json()["passed"] for r in results)


def test_paper_mode_raises_for_live(db_session):
    w = _world(db_session)
    with pytest.raises(LiveTradingLockedError):
        RiskEngine(db_session).evaluate(_proposal(w, "1", mode="live"))
    with pytest.raises(ValueError):
        RiskEngine(db_session).evaluate(_proposal(w, "1", side="hold"))


def test_phase0_proposal_shape_still_works(db_session):
    """Phase-0 callers construct ProposedTrade with only the five original fields."""
    w = _world(db_session)
    p = ProposedTrade(
        portfolio_id=w.portfolio.id,
        symbol=w.instrument.symbol,
        side="buy",
        notional=Decimal("5000"),
    )
    ok, results = RiskEngine(db_session).approves(p, now=NOW)
    assert ok, RiskEngine.explain(results)
    assert "not applicable" in _result(results, "strategy_status").detail


# ---------------------------------------------------------------- per check
def test_max_position_pct_default_and_override(db_session):
    w = _world(db_session)
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "20000"), now=NOW), "max_position_pct")
    assert not r.passed and "20.00%" in r.detail
    db_session.add(
        RiskLimit(portfolio_id=w.portfolio.id, key="max_position_pct", value={"pct": 25})
    )
    db_session.flush()
    r = _result(engine.evaluate(_proposal(w, "20000"), now=NOW), "max_position_pct")
    assert r.passed and "limit 25%" in r.detail


def test_reserved_capital(db_session):
    w = _world(db_session, reserve="50000")
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "60000"), now=NOW), "reserved_capital")
    assert not r.passed and "owner reserve 50000.00" in r.detail
    r = _result(engine.evaluate(_proposal(w, "40000"), now=NOW), "reserved_capital")
    assert r.passed
    # a lot already spent cash: 100k - 45k = 55k cash; buying 10k dips into the reserve
    _hold(db_session, w, w.instrument, "450", "100")
    r = _result(engine.evaluate(_proposal(w, "10000"), now=NOW), "reserved_capital")
    assert not r.passed and "cash 55000.00" in r.detail
    r = _result(engine.evaluate(_proposal(w, "10000", side="sell"), now=NOW), "reserved_capital")
    assert r.passed


def test_strategy_bucket(db_session):
    w = _world(db_session, target="20")  # bucket = 20% of 100k equity
    engine = RiskEngine(db_session)
    _hold(db_session, w, w.instrument, "150", "100")  # 15k exposure
    r = _result(engine.evaluate(_proposal(w, "10000"), now=NOW), "strategy_bucket")
    assert not r.passed and "25000.00 vs bucket 20000.00" in r.detail
    r = _result(engine.evaluate(_proposal(w, "4000"), now=NOW), "strategy_bucket")
    assert r.passed
    # closing trades always pass (they reduce exposure)
    r = _result(engine.evaluate(_proposal(w, "10000", side="sell"), now=NOW), "strategy_bucket")
    assert r.passed and "closing" in r.detail
    # incubating / unallocated strategy has no bucket -> fail closed
    other = Strategy(key=f"test.other.{w.nonce}", name="x", family="quant", status="paper")
    db_session.add(other)
    db_session.flush()
    r = _result(
        engine.evaluate(_proposal(w, "1000", strategy_id=other.id), now=NOW), "strategy_bucket"
    )
    assert not r.passed and "no deployable bucket" in r.detail


def test_instrument_exposure_aggregates_across_strategies(db_session):
    w = _world(db_session)
    other = Strategy(key=f"test.other.{w.nonce}", name="x", family="quant", status="paper")
    db_session.add(other)
    db_session.flush()
    _hold(db_session, w, w.instrument, "150", "100", strategy_id=other.id)  # 15% elsewhere
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "10000"), now=NOW), "instrument_exposure")
    assert not r.passed and "25.00% of capital" in r.detail
    r = _result(engine.evaluate(_proposal(w, "4000"), now=NOW), "instrument_exposure")
    assert r.passed


def test_theme_exposure_crude_complex_and_entity_tags(db_session):
    w = _world(db_session)
    engine = RiskEngine(db_session)
    xle = _instrument(db_session, w.nonce + "X", symbol="XLE")
    uso = _instrument(db_session, w.nonce + "U", symbol="USO")
    _bars(db_session, xle)
    _bars(db_session, uso)
    _hold(db_session, w, xle, "250", "100")  # 25% in the crude complex
    r = _result(engine.evaluate(_proposal(w, "10000", inst=uso), now=NOW), "theme_exposure")
    assert not r.passed and "35.00% of capital" in r.detail and "theme:crude" in r.detail
    r = _result(engine.evaluate(_proposal(w, "4000", inst=uso), now=NOW), "theme_exposure")
    assert r.passed

    # sector/theme via instruments.entity_id -> entities.tags
    tag = f"sector_{w.nonce}"
    e1 = Entity(kind="company", name=f"Alpha {w.nonce}", tags=[tag])
    e2 = Entity(kind="company", name=f"Beta {w.nonce}", tags=[tag])
    e3 = Entity(kind="company", name=f"Gamma {w.nonce}", tags=[f"other_{w.nonce}"])
    db_session.add_all([e1, e2, e3])
    db_session.flush()
    a = _instrument(db_session, w.nonce + "A", asset_class="equity", entity_id=e1.id)
    b = _instrument(db_session, w.nonce + "B", asset_class="equity", entity_id=e2.id)
    c = _instrument(db_session, w.nonce + "C", asset_class="equity", entity_id=e3.id)
    _hold(db_session, w, a, "250", "100")  # 25% in the shared sector tag (marked at cost)
    r = _result(engine.evaluate(_proposal(w, "10000", inst=b), now=NOW), "theme_exposure")
    assert not r.passed and f"tag:{tag}" in r.detail
    r = _result(engine.evaluate(_proposal(w, "10000", inst=c), now=NOW), "theme_exposure")
    assert r.passed


def test_currency_exposure_converts_with_fx_bar_and_fails_closed_without(db_session):
    w = _world(db_session)
    engine = RiskEngine(db_session)
    ccy = f"Z{w.nonce[:5]}"
    fx = _instrument(
        db_session, w.nonce + "F", symbol=f"USD{ccy}=X", asset_class="forex", currency=ccy
    )
    _bars(db_session, fx, close="80")  # 80 units per USD
    foreign = _instrument(db_session, w.nonce + "I", asset_class="equity", currency=ccy)
    _bars(db_session, foreign, close="8000")  # = 100 USD
    _hold(db_session, w, foreign, "300", "8000")  # 2.4M ccy = 30k USD = 30%
    r = _result(
        engine.evaluate(_proposal(w, "1200000", inst=foreign), now=NOW), "currency_exposure"
    )  # +15k USD -> 45% > 40%
    assert not r.passed and "45.00% of capital" in r.detail and f"USD{ccy}=X" in r.detail
    r = _result(engine.evaluate(_proposal(w, "400000", inst=foreign), now=NOW), "currency_exposure")
    assert r.passed
    # max_position_pct compares the CONVERTED notional: 1.2M ccy = 15k USD = 15% > 10%
    r = _result(engine.evaluate(_proposal(w, "1200000", inst=foreign), now=NOW), "max_position_pct")
    assert not r.passed and "15.00%" in r.detail

    nofx = _instrument(db_session, w.nonce + "N", asset_class="equity", currency=f"Q{w.nonce[:5]}")
    _bars(db_session, nofx)
    results = engine.evaluate(_proposal(w, "1000", inst=nofx), now=NOW)
    r = _result(results, "currency_exposure")
    assert not r.passed and "no FX bar" in r.detail
    assert not _result(results, "max_position_pct").passed  # cannot value -> fail closed


def test_instrument_constraints_max_holding_and_session_window(db_session):
    w = _world(db_session, constraints={"leveraged": 3, "max_holding_days": 1})
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "instrument_constraints")
    assert r.passed and "max_holding_days 1 ok" in r.detail
    _hold(db_session, w, w.instrument, "10", "100", opened_at=NOW - timedelta(days=5))
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "instrument_constraints")
    assert not r.passed and "held 5 sessions" in r.detail
    r = _result(
        engine.evaluate(_proposal(w, "1000", side="sell"), now=NOW), "instrument_constraints"
    )
    assert r.passed and "closing" in r.detail

    windowed = _instrument(
        db_session,
        w.nonce + "W",
        constraints={
            "leveraged": 3,
            "session_window": {"open": "09:35", "close": "15:45", "tz": "America/New_York"},
        },
    )
    inside = datetime(2026, 9, 16, 18, 0, tzinfo=UTC)  # 14:00 ET
    outside = datetime(2026, 9, 16, 21, 0, tzinfo=UTC)  # 17:00 ET
    r = _result(
        engine.evaluate(_proposal(w, "1000", inst=windowed), now=inside), "instrument_constraints"
    )
    assert r.passed
    r = _result(
        engine.evaluate(_proposal(w, "1000", inst=windowed), now=outside), "instrument_constraints"
    )
    assert not r.passed and "outside the allowed session window" in r.detail

    plain = _instrument(db_session, w.nonce + "P")
    r = _result(
        engine.evaluate(_proposal(w, "1000", inst=plain), now=NOW), "instrument_constraints"
    )
    assert r.passed and "no structural constraints" in r.detail


def test_liquidity_vs_adv_and_fails_closed_without_volume(db_session):
    w = _world(db_session, bars=False)
    etf = _instrument(db_session, w.nonce + "A", asset_class="etf")  # % of ADV (crypto: B47)
    _bars(db_session, etf, volume="1000")
    engine = RiskEngine(db_session)
    r = _result(
        engine.evaluate(_proposal(w, "1000", inst=etf, quantity=Decimal("100")), now=NOW),
        "liquidity",
    )
    assert not r.passed and "10.00% of 20-day ADV 1000" in r.detail
    r = _result(
        engine.evaluate(_proposal(w, "1000", inst=etf, quantity=Decimal("10")), now=NOW),
        "liquidity",
    )
    assert r.passed
    # no quantity: derived from notional / latest close (100) -> 60 units = 6%
    r = _result(engine.evaluate(_proposal(w, "6000", inst=etf), now=NOW), "liquidity")
    assert not r.passed and "6.00%" in r.detail
    db_session.add(RiskLimit(portfolio_id=None, key="liquidity_pct_adv", value={"pct": 10}))
    db_session.flush()
    r = _result(engine.evaluate(_proposal(w, "6000", inst=etf), now=NOW), "liquidity")
    assert r.passed and "limit 10%" in r.detail

    novol = _instrument(db_session, w.nonce + "V", asset_class="etf")
    _bars(db_session, novol, volume=None)
    r = _result(engine.evaluate(_proposal(w, "10", inst=novol), now=NOW), "liquidity")
    assert not r.passed and "no volume data" in r.detail


def test_daily_loss_breaker_blocks_buys_not_sells(db_session):
    w = _world(db_session, bars=False)
    _bars(db_session, w.instrument, close="90")  # marked 90 today
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "daily_loss_breaker")
    assert r.passed and "+0.00" in r.detail
    _hold(db_session, w, w.instrument, "400", "100")  # opened today at 100 -> -4000 = -4%
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "TRIPPED" in r.detail and "-4.00% of capital" in r.detail
    r = _result(engine.evaluate(_proposal(w, "1000", side="sell"), now=NOW), "daily_loss_breaker")
    assert r.passed and "sells may reduce risk" in r.detail
    # realized losses closed today count too (bought and sold today: vs today's cost)
    w2 = _world(db_session)
    _hold(db_session, w2, w2.instrument, "100", "100", closed=True, realized="-3500")
    r = _result(engine.evaluate(_proposal(w2, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "realized -3500.00" in r.detail
    # a lot opened before today is measured against the previous close, not its cost
    w3 = _world(db_session, bars=False)
    _daily_bars(db_session, w3.instrument, ("96", "100", "100"))  # today, yesterday, ...
    _hold(db_session, w3, w3.instrument, "1000", "50", opened_at=NOW - timedelta(days=3))
    r = _result(engine.evaluate(_proposal(w3, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "unrealized -4000.00" in r.detail


def test_daily_loss_breaker_counts_only_todays_move_on_partial_and_full_closes(db_session):
    """A lot opened days ago at 50 and (partly) sold today at 96 has a large cumulative
    gain, but TODAY it lost 100 -> 96 per unit: only today's move counts (m10)."""
    engine = RiskEngine(db_session)
    # partial close: 400 of 1000 sold today -> realized 400 x (96-100), unrealized 600 x (96-100)
    w = _world(db_session, bars=False)
    _daily_bars(db_session, w.instrument, ("96", "100", "100"))
    lot = _hold(db_session, w, w.instrument, "1000", "50", opened_at=NOW - timedelta(days=3))
    realized_lifetime = _sell(db_session, w, w.instrument, "400", "96")
    assert realized_lifetime == Decimal("18400") and lot.quantity_remaining == 600
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "TRIPPED" in r.detail
    assert "realized -1600.00" in r.detail and "unrealized -2400.00" in r.detail
    assert "18400" not in r.detail  # the lot's cumulative gain is not today's P&L
    day = pf.daily_pnl(db_session, w.portfolio, NOW)
    assert (day.realized, day.unrealized, day.total) == (
        Decimal("-1600"),
        Decimal("-2400"),
        Decimal("-4000"),
    )
    # full close today of a lot opened earlier: -4000 vs previous close, not +46000 vs cost
    w2 = _world(db_session, bars=False)
    _daily_bars(db_session, w2.instrument, ("96", "100", "100"))
    _hold(db_session, w2, w2.instrument, "1000", "50", opened_at=NOW - timedelta(days=3))
    assert _sell(db_session, w2, w2.instrument, "1000", "96") == Decimal("46000")
    r = _result(engine.evaluate(_proposal(w2, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "realized -4000.00" in r.detail and "unrealized +0.00" in r.detail
    # today's P&L is exactly the equity move since the previous close
    equity_prev_close = Decimal("100000") - 1000 * Decimal("50") + 1000 * Decimal("100")
    assert pf.valuation(db_session, w2.portfolio, NOW).equity - equity_prev_close == Decimal(
        "-4000"
    )
    # a held name with no previous close cannot be measured -> fail closed
    w3 = _world(db_session, bars=False)
    _daily_bars(db_session, w3.instrument, ("96",))  # today only
    _hold(db_session, w3, w3.instrument, "10", "100", opened_at=NOW - timedelta(days=3))
    r = _result(engine.evaluate(_proposal(w3, "1000"), now=NOW), "daily_loss_breaker")
    assert not r.passed and "no previous close" in r.detail


def test_daily_loss_breaker_latches_for_the_session(db_session):
    w = _world(db_session, bars=False)
    _bars(db_session, w.instrument, close="90")
    _hold(db_session, w, w.instrument, "400", "100")  # -4% today
    engine = RiskEngine(db_session)
    buy, sell = _proposal(w, "1000"), _proposal(w, "1000", side="sell")

    # evaluate() is pure: tripped verdict, but nothing written
    results = engine.evaluate(buy, now=NOW)
    r = _result(results, "daily_loss_breaker")
    assert not r.passed and "TRIPPED" in r.detail and "LATCHED" not in r.detail
    assert r.side_effect["kind"] == "latch_daily_loss_breaker"
    assert engine.breaker_latch(w.portfolio.id, NOW) is None and not _breaker_rows(
        db_session, w.portfolio
    )

    # the execution engine applies the side effects after a real proposal -> latch row
    actions = engine.apply_side_effects(results, buy, now=NOW)
    assert actions == [f"daily_loss_breaker.latched:{NOW.date().isoformat()}"]
    rows = _breaker_rows(db_session, w.portfolio)
    assert len(rows) == 1 and rows[0].actor_kind == "risk_engine"
    assert rows[0].context["session_date"] == NOW.date().isoformat()
    assert rows[0].after["loss_pct"].startswith("4.0")
    assert engine.apply_side_effects(results, buy, now=NOW) == []  # idempotent
    assert len(_breaker_rows(db_session, w.portfolio)) == 1

    # prices recover to flat: without the latch the buy would pass; it stays blocked
    today_bar = db_session.execute(
        select(Bar).where(Bar.instrument_id == w.instrument.id, Bar.ts == TODAY0)
    ).scalar_one()
    today_bar.close = Decimal("100")
    db_session.flush()
    r = _result(engine.evaluate(buy, now=NOW), "daily_loss_breaker")
    assert not r.passed and "+0.00" in r.detail and "LATCHED" in r.detail and "TRIPPED" in r.detail
    assert r.side_effect is None  # already latched: nothing more to write
    r = _result(engine.evaluate(sell, now=NOW), "daily_loss_breaker")
    assert r.passed and "sells may reduce risk" in r.detail
    # the latch expires with the session: tomorrow the same portfolio is clean
    tomorrow = NOW + timedelta(days=1)
    assert engine.breaker_latch(w.portfolio.id, tomorrow) is None
    # approves(enforce=True) does evaluate + apply in one call
    w2 = _world(db_session, bars=False)
    _bars(db_session, w2.instrument, close="90")
    _hold(db_session, w2, w2.instrument, "400", "100")
    ok, _ = engine.approves(_proposal(w2, "1000", side="sell"), now=NOW, enforce=True)
    assert ok and len(_breaker_rows(db_session, w2.portfolio)) == 1  # sells pass but still latch


def test_strategy_loss_limit_flags_breach_and_pauses_only_when_enforced(db_session):
    w = _world(db_session, target="20", loss_limit="5")  # 5% of a 20k bucket = 1k
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "strategy_loss_limit")
    assert r.passed
    _hold(db_session, w, w.instrument, "100", "100", closed=True, realized="-2000")
    proposal = _proposal(w, "1000")
    results = engine.evaluate(proposal, now=NOW)
    r = _result(results, "strategy_loss_limit")
    assert not r.passed and "would be paused" in r.detail and "-10.00%" in r.detail
    assert r.side_effect["kind"] == "pause_strategy"
    # evaluate() is pure: the strategy is still live and nothing was audited
    db_session.refresh(w.strategy)
    assert w.strategy.status == "paper"
    assert _result(results, "strategy_status").passed
    paused_rows = select(AuditLog).where(
        AuditLog.action == "strategy.paused", AuditLog.object_id == str(w.strategy.id)
    )
    assert db_session.execute(paused_rows).scalars().all() == []

    # the execution engine applies the side effects after a real proposal
    assert engine.apply_side_effects(results, proposal, now=NOW) == [
        f"strategy.paused:{w.strategy.key}"
    ]
    db_session.refresh(w.strategy)
    assert w.strategy.status == "paused"
    entry = db_session.execute(paused_rows).scalar_one()
    assert entry.actor_kind == "risk_engine" and entry.after["status"] == "paused"
    assert (
        entry.before == {"status": "paper"}
        and entry.context["proposal_symbol"] == w.instrument.symbol
    )
    assert engine.apply_side_effects(results, proposal, now=NOW) == []  # idempotent
    results = engine.evaluate(proposal, now=NOW)
    r = _result(results, "strategy_loss_limit")
    assert not r.passed and "already paused" in r.detail and r.side_effect is None
    assert not _result(results, "strategy_status").passed

    # approves(enforce=True) pauses in one call
    w2 = _world(db_session, target="20", loss_limit="5")
    _hold(db_session, w2, w2.instrument, "100", "100", closed=True, realized="-2000")
    ok, _ = engine.approves(_proposal(w2, "1000"), now=NOW, enforce=True)
    db_session.refresh(w2.strategy)
    assert not ok and w2.strategy.status == "paused"
    # no limit configured is an owner choice, not missing data
    w3 = _world(db_session)
    r = _result(engine.evaluate(_proposal(w3, "1000"), now=NOW), "strategy_loss_limit")
    assert r.passed and "no loss_limit_pct" in r.detail


def test_strategy_status(db_session):
    w = _world(db_session, status="backtest")
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "strategy_status")
    assert not r.passed and "'backtest'" in r.detail
    for status in ("paper", "live"):
        w.strategy.status = status
        db_session.flush()
        assert _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "strategy_status").passed
    r = _result(
        engine.evaluate(_proposal(w, "1000", strategy_id=uuid.uuid4()), now=NOW), "strategy_status"
    )
    assert not r.passed and "not found" in r.detail
    r = _result(engine.evaluate(_proposal(w, "1000", strategy_id=None), now=NOW), "strategy_status")
    assert r.passed and "not applicable" in r.detail


def test_stale_data_session_aware_tolerance(db_session):
    w = _world(db_session, bars=False)
    _bars(db_session, w.instrument, end_days_ago=3)  # newest bar closed 48h before today 00:00
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "stale_data")
    assert not r.passed and "48.0h behind" in r.detail and "tolerance 30h" in r.detail
    w.strategy.config = {"stale_data_hours": 100}
    db_session.flush()
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "stale_data")
    assert r.passed and "tolerance 100h" in r.detail
    w.strategy.config = {}
    db_session.add(
        RiskLimit(portfolio_id=w.portfolio.id, key="stale_data_hours", value={"hours": 72})
    )
    db_session.flush()
    r = _result(engine.evaluate(_proposal(w, "1000"), now=NOW), "stale_data")
    assert r.passed and "tolerance 72h" in r.detail
    nobars = _instrument(db_session, w.nonce + "Q")
    r = _result(engine.evaluate(_proposal(w, "1000", inst=nobars), now=NOW), "stale_data")
    assert not r.passed and "no bars at all" in r.detail


def test_fail_closed_when_portfolio_or_instrument_missing(db_session):
    w = _world(db_session)
    engine = RiskEngine(db_session)
    ghost = ProposedTrade(
        portfolio_id=uuid.uuid4(),
        symbol=w.instrument.symbol,
        side="buy",
        notional=Decimal("1"),
        instrument_id=w.instrument.id,
        strategy_id=w.strategy.id,
    )
    ok, results = engine.approves(ghost, now=NOW)
    assert not ok
    for r in results:
        if r.check not in ("paper_mode", "strategy_status"):
            assert "portfolio not found" in r.detail, r
    unknown = ProposedTrade(
        portfolio_id=w.portfolio.id,
        symbol=f"NOPE{w.nonce}",
        side="buy",
        notional=Decimal("1"),
        strategy_id=w.strategy.id,
    )
    ok, results = engine.approves(unknown, now=NOW)
    assert not ok
    for check in (
        "instrument_exposure",
        "theme_exposure",
        "currency_exposure",
        "instrument_constraints",
        "liquidity",
        "stale_data",
        "strategy_bucket",
    ):
        assert "instrument not found" in _result(results, check).detail, check
    text = RiskEngine.explain(results)
    assert text.startswith("verdict: REJECTED") and "FAIL stale_data" in text


def test_liquidity_limit_applies_to_entries_not_closing_trades(db_session):
    """An exit must never be trapped by the ADV cap (crypto_momentum could not leave
    ETH/SOL for 25 days because Alpaca reports venue-only crypto volume; lessons/0020)."""
    w = _world(db_session, bars=False)
    etf = _instrument(db_session, w.nonce + "E", asset_class="etf")  # % of ADV applies
    _bars(db_session, etf, volume="1000")
    _hold(db_session, w, etf, "500", "100")  # 500 units held = 50% of ADV
    engine = RiskEngine(db_session)
    sell = _proposal(w, "50000", side="sell", inst=etf, quantity=Decimal("500"))
    r = _result(engine.evaluate(sell, now=NOW), "liquidity")
    assert r.passed and "closing trade" in r.detail
    buy = _proposal(w, "50000", inst=etf, quantity=Decimal("500"))
    r = _result(engine.evaluate(buy, now=NOW), "liquidity")
    assert not r.passed and "50.00% of 20-day ADV" in r.detail


def test_crypto_entries_use_a_notional_cap_not_venue_adv(db_session):
    """B47: Alpaca's crypto volume is venue-only, so % of ADV is noise for crypto. Entries
    are capped by notional (`liquidity_crypto_notional_usd`, default 5000); exits pass."""
    w = _world(db_session, bars=False)  # the world instrument is asset_class crypto
    _bars(db_session, w.instrument, volume="10")  # a 10-unit "ADV" would refuse everything
    engine = RiskEngine(db_session)
    r = _result(engine.evaluate(_proposal(w, "4000"), now=NOW), "liquidity")
    assert r.passed and "notional cap 5000" in r.detail
    r = _result(engine.evaluate(_proposal(w, "6000"), now=NOW), "liquidity")
    assert not r.passed and "6000.00" in r.detail
    db_session.add(
        RiskLimit(portfolio_id=None, key="liquidity_crypto_notional_usd", value={"usd": 8000})
    )
    db_session.flush()
    r = _result(engine.evaluate(_proposal(w, "6000"), now=NOW), "liquidity")
    assert r.passed and "cap 8000" in r.detail
    # quantity-only proposals derive the notional from the latest close (100)
    r = _result(engine.evaluate(_proposal(w, "0", quantity=Decimal("90")), now=NOW), "liquidity")
    assert not r.passed and "9000.00" in r.detail


def test_repeated_rejections_summary_groups_identical_refusals(db_session):
    """S4: the same decision refused again and again is surfaced once, loudly, by
    `sova worker status` / `sova doctor` instead of growing the decisions table silently."""
    from sova.models import Decision, Signal
    from sova.worker.status import render_repeated_rejections, repeated_rejections

    w = _world(db_session, bars=False)
    sig = Signal(
        strategy_id=w.strategy.id,
        instrument_id=w.instrument.id,
        action="close",
        strength=Decimal("1"),
        horizon="hours",
        rationale="test",
    )
    db_session.add(sig)
    db_session.flush()
    checks = [
        {"check": "sizing", "passed": True, "detail": "ok"},
        {"check": "liquidity", "passed": False, "detail": "6% of ADV"},
    ]
    for _ in range(3):
        db_session.add(
            Decision(
                portfolio_id=w.portfolio.id,
                signal_id=sig.id,
                instrument_id=w.instrument.id,
                decided_by_kind="system",
                decided_by_id="test",
                action="close",
                quantity=Decimal("1"),
                notional=Decimal("100"),
                reason="rejected by: liquidity",
                risk_checks=checks,
                status="rejected",
            )
        )
    db_session.flush()
    rows = [r for r in repeated_rejections(db_session) if r["symbol"] == w.instrument.symbol]
    assert rows == [
        {
            "strategy": w.strategy.key,
            "symbol": w.instrument.symbol,
            "action": "close",
            "checks": "liquidity",
            "count": 3,
        }
    ]
    text = "\n".join(render_repeated_rejections(rows))
    assert "WARN" in text and "3x rejected by liquidity" in text
    assert render_repeated_rejections([]) == []
