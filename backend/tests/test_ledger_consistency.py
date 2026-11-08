"""One ledger (M2/m8): `sova.execution.portfolio` is the source of truth for cash,
equity, exposure and P&L; `sova.risk.allocation` and `sova.risk.engine` must agree
with it to the cent - with fees (crypto 25 bps), with a non-USD instrument converted
at the latest FX bar, and both must FAIL CLOSED when a foreign name has no FX bar.

Fixtures book trades exactly the way the execution engine does (decision -> order ->
fill -> pf.open_lot / pf.close_lots_fifo -> pf.apply_fill_to_position). The FX pair
uses a nonce currency (not a real `USDINR=X` row) because the dev DB may already hold
live FX bars for real pairs (lessons/0008)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from sova.execution import portfolio as pf
from sova.execution.fx import FxCache, FxRateMissing
from sova.models import (
    Allocation,
    Bar,
    Decision,
    Fill,
    Instrument,
    Order,
    Portfolio,
    Strategy,
    User,
)
from sova.risk import allocation
from sova.risk.allocation import Allocator
from sova.risk.engine import ProposedTrade, RiskEngine
from tests.conftest import requires_db

pytestmark = requires_db

_WALL = datetime.now(UTC).replace(microsecond=0)
# "today's" trades are stamped 30 min before NOW and must stay on NOW's UTC date: run just
# after midnight (2026-11-08 00:25Z) they landed on yesterday and two tests failed. Shift the
# whole fixture back an hour in that window; everything is relative to NOW, nothing to the
# wall clock (lessons/0008: tests must not depend on when they run).
NOW = _WALL - timedelta(hours=1) if _WALL.hour == 0 else _WALL
TODAY0 = NOW.replace(hour=0, minute=0, second=0)
D = Decimal


def _nonce() -> str:
    return uuid.uuid4().hex[:8].upper()


def _world(session, nonce, capital="100000", reserve="20000"):
    user = User(email=f"ledger-{nonce}@example.com", display_name=nonce, role="owner")
    session.add(user)
    session.flush()
    p = Portfolio(
        owner_id=user.id,
        name=f"ledger-{nonce}",
        mode="paper",
        base_currency="USD",
        initial_capital=D(capital),
        reserved_capital=D(reserve),
    )
    s = Strategy(
        key=f"test.ledger.{nonce}", name=nonce, family="quant", markets=["crypto"], status="paper"
    )
    session.add_all([p, s])
    session.flush()
    session.add(
        Allocation(
            portfolio_id=p.id,
            strategy_id=s.id,
            target_pct=D("20"),
            min_pct=D("10"),
            max_pct=D("30"),
            set_by_kind="user",
            set_by_id="owner",
            effective_from=NOW - timedelta(days=30),
        )
    )
    session.flush()
    return p, s


def _instrument(session, nonce, *, tag="", asset_class="crypto", currency="USD", closes=("100",)):
    """Daily bars for today, yesterday, ... (newest first) at 00:00 UTC."""
    inst = Instrument(
        symbol=f"ZL{tag}{nonce}", exchange=f"T{nonce}", asset_class=asset_class, currency=currency
    )
    session.add(inst)
    session.flush()
    for k, close in enumerate(closes):
        c = D(close)
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=TODAY0 - timedelta(days=k),
                timeframe="1d",
                open=c,
                high=c,
                low=c,
                close=c,
                volume=D(1e6),
                source="test",
            )
        )
    session.flush()
    return inst


def _fx_pair(session, nonce, ccy, per_usd, ts=None):
    """`USD<CCY>=X` daily bar: <per_usd> units of ccy per USD (yfinance convention)."""
    inst = Instrument(symbol=f"USD{ccy}=X", exchange=f"T{nonce}", asset_class="forex", currency=ccy)
    session.add(inst)
    session.flush()
    c = D(per_usd)
    session.add(
        Bar(
            instrument_id=inst.id,
            ts=ts or TODAY0,
            timeframe="1d",
            open=c,
            high=c,
            low=c,
            close=c,
            volume=D(0),
            source="test",
        )
    )
    session.flush()
    return inst


def _trade(session, p, s, inst, side, qty, price, fee="0", at=None):
    """Book a fill the way ExecutionEngine._submit does."""
    at = at or NOW - timedelta(minutes=30)
    qty, price = D(qty), D(price)
    decision = Decision(
        portfolio_id=p.id,
        instrument_id=inst.id,
        decided_by_kind="system",
        decided_by_id="test",
        action=side,
        quantity=qty,
        notional=qty * price,
        reason="ledger fixture",
        status="executed",
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=p.id,
        strategy_id=s.id,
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
    fill = Fill(order_id=order.id, quantity=qty, price=price, fee=D(fee), filled_at=at)
    session.add(fill)
    session.flush()
    if side == "buy":
        pf.open_lot(session, p, s.id, inst, fill, at)
    else:
        pf.close_lots_fifo(session, p, s.id, inst, fill, at)
    pf.apply_fill_to_position(session, p.id, s.id, inst.id, side, qty, price, at)
    return fill


def _agree(session, p, s, now=NOW):
    """Every money figure from portfolio.py, allocation.py and the Allocator, side by side."""
    val = pf.valuation(session, p, now)
    alloc = Allocator(session)
    a_cash, _ = allocation.portfolio_cash(session, p, now=now)
    a_equity, _ = allocation.portfolio_equity(session, p, now=now)
    a_exposure = alloc.strategy_exposure(p, s.id, now=now)
    a_real, a_unreal, _ = allocation.strategy_pnl(session, p, s.id, now=now)
    pnl = pf.strategy_pnl(session, p, s.id, now)
    assert pf.cash(session, p, now) == val.cash == a_cash
    assert val.equity == a_equity == alloc.equity(p, now)[0]
    assert pf.strategy_exposure(session, p, s.id, now) == a_exposure
    assert (pnl.realized_net, pnl.unrealized) == (a_real, a_unreal)
    assert pnl.total == a_real + a_unreal
    # the strategy is the only thing that ever traded: its P&L IS the equity change
    assert pnl.total == val.equity - D(p.initial_capital)
    return val, pnl


# ------------------------------------------------------------------------ fees (m8)
def test_fees_agree_to_the_cent_between_ledger_allocator_and_risk_engine(db_session):
    n = _nonce()
    p, s = _world(db_session, n)
    inst = _instrument(db_session, n)  # crypto, marked 100
    val, _ = _agree(db_session, p, s)
    assert (val.cash, val.equity) == (D("100000"), D("100000"))

    # buy 10 @ 100 with a 25 bps taker fee: cash -1002.50, equity -2.50 (the fee)
    _trade(db_session, p, s, inst, "buy", 10, 100, fee="2.5")
    val, pnl = _agree(db_session, p, s)
    assert val.cash == D("98997.50") and val.equity == D("99997.50")
    assert (pnl.realized, pnl.unrealized, pnl.buy_fees, pnl.total) == (0, 0, D("2.5"), D("-2.5"))
    assert val.exposure["by_symbol"][inst.symbol]["notional_base"] == "1000.0000"
    assert val.exposure["by_symbol"][inst.symbol]["currency"] == "USD"
    # the old allocation formula (initial - open lot cost + realized) would say 99000 here
    assert allocation.portfolio_cash(db_session, p)[0] != D("99000")

    # sell 4 @ 110 with a 25 bps fee (1.10): realized 40 - 1.10 = 38.90
    _trade(db_session, p, s, inst, "sell", 4, 110, fee="1.1")
    val, pnl = _agree(db_session, p, s)
    assert val.cash == D("98997.50") + D("440") - D("1.10") == D("99436.40")
    assert val.equity == D("99436.40") + 6 * D("100") == D("100036.40")
    assert (pnl.realized, pnl.unrealized, pnl.buy_fees) == (D("38.90"), 0, D("2.5"))
    assert pnl.total == D("36.40") == val.equity - D("100000")

    # the risk engine sees the same cash: reserve 20k, cash 99,436.40 -> a 79,437 buy dips in
    engine = RiskEngine(db_session)
    r = next(
        r
        for r in engine.evaluate(
            ProposedTrade(p.id, inst.symbol, "buy", D("79437"), strategy_id=s.id), now=NOW
        )
        if r.check == "reserved_capital"
    )
    assert not r.passed and "cash 99436.40" in r.detail
    # snapshot persists base-currency numbers with the fx rate used
    snap = pf.snapshot(db_session, p, NOW)
    assert (snap.cash, snap.equity) == (val.cash, val.equity)
    assert snap.exposure["by_currency"]["USD"]["fx_rate"] == "1"
    assert snap.positions[f"{s.key}:{inst.symbol}"]["fx_rate"] == "1"


# ---------------------------------------------------------------- non-USD (M2)
def test_foreign_instrument_is_converted_at_the_latest_fx_bar_everywhere(db_session):
    n = _nonce()
    p, s = _world(db_session, n)
    ccy = f"R{n[:5]}"  # INR-like; nonce so a live USDINR=X row cannot interfere
    fxinst = _fx_pair(db_session, n, ccy, "80")  # 80 units per USD
    nse = _instrument(db_session, n, tag="NSE", asset_class="equity", currency=ccy, closes=("100",))

    fx = FxCache(db_session, "USD", NOW)
    assert fx.rate(ccy) == (D("0.0125"), f"USD{ccy}=X@{TODAY0.date().isoformat()}")
    assert pf.sizing_price_base(db_session, p, nse.symbol, NOW) == D("1.25")  # 100 / 80

    # buy 51 @ 100 in ccy = 5100 ccy = 63.75 USD: cash moves by 63.75, not by 5100
    _trade(db_session, p, s, nse, "buy", 51, 100)
    val, pnl = _agree(db_session, p, s)
    assert val.cash == D("100000") - D("63.75") == D("99936.25")
    assert val.equity == D("100000") and pnl.total == 0
    assert pf.strategy_exposure(db_session, p, s.id, NOW) == D("63.75")
    sym = val.exposure["by_symbol"][nse.symbol]
    assert sym["currency"] == ccy and sym["fx_rate"] == "0.0125"
    assert (sym["notional_base"], sym["notional_ccy"]) == ("63.7500", "5100.0000")
    assert val.exposure["by_currency"][ccy]["exposure_base"] == "63.7500"
    assert f"USD{ccy}=X" in val.exposure["fx_rates"][ccy]
    assert val.marks[0]["notional"] == D("63.75") and val.marks[0]["mark"] == D("100")

    # the risk engine's context uses the same marks and the same rate
    engine = RiskEngine(db_session)
    results = engine.evaluate(
        ProposedTrade(p.id, nse.symbol, "buy", D("400000"), strategy_id=s.id, instrument_id=nse.id),
        now=NOW,
    )
    by = {r.check: r for r in results}
    assert by["max_position_pct"].passed and "5.00% of capital" in by["max_position_pct"].detail
    assert "63.75 -> 5063.75" in by["currency_exposure"].detail
    assert "cash 99936.25" in by["reserved_capital"].detail

    # a sized-in-base proposal declares its currency and is not converted twice
    r = next(
        r
        for r in engine.evaluate(
            ProposedTrade(
                p.id,
                nse.symbol,
                "buy",
                D("5000"),
                strategy_id=s.id,
                instrument_id=nse.id,
                notional_currency="USD",
            ),
            now=NOW,
        )
        if r.check == "max_position_pct"
    )
    assert r.passed and "5.00% of capital" in r.detail

    # a newer FX bar moves every figure together (constant-currency ledger)
    db_session.add(
        Bar(
            instrument_id=fxinst.id,
            ts=TODAY0 + timedelta(hours=1),
            timeframe="1d",
            open=D("85"),
            high=D("85"),
            low=D("85"),
            close=D("85"),
            volume=D(0),
        )
    )
    db_session.flush()
    later = TODAY0 + timedelta(hours=2)
    val, _ = _agree(db_session, p, s, now=later)
    assert val.cash == D("100000") - (D("5100") / D("85")).quantize(D("0.0001"))
    assert pf.strategy_exposure(db_session, p, s.id, later) == D("60")
    # ... while an as-of time before the new bar still sees 80
    assert pf.strategy_exposure(db_session, p, s.id, TODAY0 + timedelta(minutes=30)) == D("63.75")


def test_no_fx_bar_fails_closed_in_ledger_allocator_and_risk_engine(db_session):
    n = _nonce()
    p, s = _world(db_session, n)
    ccy = f"Q{n[:5]}"
    foreign = _instrument(db_session, n, tag="NOFX", asset_class="equity", currency=ccy)
    usd = _instrument(db_session, n, tag="USD")
    _trade(db_session, p, s, usd, "buy", 10, 100)
    before = pf.valuation(db_session, p, NOW)
    assert before.equity == D("100000")

    # sizing a foreign name without a rate is refused outright
    with pytest.raises(FxRateMissing, match="no FX bar"):
        pf.sizing_price_base(db_session, p, foreign.symbol, NOW)

    _trade(db_session, p, s, foreign, "buy", 1, 100)
    # the ledger raises rather than pretending 100 ccy is 100 USD
    for call in (
        lambda: pf.cash(db_session, p, NOW),
        lambda: pf.valuation(db_session, p, NOW),
        lambda: pf.strategy_exposure(db_session, p, s.id, NOW),
        lambda: pf.strategy_pnl(db_session, p, s.id, NOW),
        lambda: pf.snapshot(db_session, p, NOW),
        lambda: pf.daily_pnl(db_session, p, NOW),
    ):
        with pytest.raises(FxRateMissing, match=f"cannot convert {ccy} to USD"):
            call()
    # the allocator's tuple API reports None + reason, and deploys nothing
    cash, note = allocation.portfolio_cash(db_session, p, now=NOW)
    assert cash is None and "no FX bar" in note
    equity, note = allocation.portfolio_equity(db_session, p, now=NOW)
    assert equity is None and "no FX bar" in note
    assert allocation.strategy_pnl(db_session, p, s.id, now=NOW)[:2] == (None, None)
    alloc = Allocator(db_session)
    assert alloc.strategy_exposure(p, s.id, now=NOW) is None
    bucket = alloc.bucket(p, s.id, NOW)
    assert bucket.notional == 0 and bucket.equity is None and "equity unknown" in bucket.note
    # non-strict marks still describe the position so each risk check can explain itself
    marks = allocation.mark_positions(db_session, p, now=NOW)
    bad = next(m for m in marks if m.instrument.id == foreign.id)
    assert bad.fx is None and bad.exposure_base is None and "no FX bar" in bad.fx_note
    # the risk engine rejects a USD proposal too: the portfolio cannot be valued
    ok, results = RiskEngine(db_session).approves(
        ProposedTrade(p.id, usd.symbol, "buy", D("1000"), strategy_id=s.id), now=NOW
    )
    assert not ok
    by = {r.check: r for r in results}
    assert not by["reserved_capital"].passed and "cash unknown" in by["reserved_capital"].detail
    assert (
        not by["strategy_bucket"].passed and "no deployable bucket" in by["strategy_bucket"].detail
    )
    assert not by["daily_loss_breaker"].passed and "P&L unknown" in by["daily_loss_breaker"].detail
    # the moment a rate exists everything values again, consistently
    _fx_pair(db_session, n, ccy, "50")
    val, pnl = _agree(db_session, p, s)
    assert val.cash == D("100000") - D("1000") - D("2") and val.equity == D("100000")


# ------------------------------------------------------------ today's P&L (m10)
def test_daily_pnl_is_the_equity_move_since_the_previous_close(db_session):
    n = _nonce()
    p, s = _world(db_session, n)
    inst = _instrument(db_session, n, closes=("96", "100", "100"))  # today 96, yesterday 100
    two_days_ago = NOW - timedelta(days=2)
    _trade(db_session, p, s, inst, "buy", 100, 100, fee="1", at=two_days_ago)  # start of day: 100
    equity_prev_close = D("100000") - D("10001") + 100 * D("100")  # 99,999 at yesterday's close
    _trade(db_session, p, s, inst, "buy", 50, 95, fee="0.5")  # today
    _trade(db_session, p, s, inst, "sell", 80, 96, fee="0.8")  # today: 80 of the SOD units
    val, _ = _agree(db_session, p, s)
    assert val.cash == D("100000") - D("10001") - D("4750.5") + D("7679.2") == D("92927.70")
    assert val.equity == D("92927.70") + 70 * D("96") == D("99647.70")
    day = pf.daily_pnl(db_session, p, NOW)
    assert day.total == val.equity - equity_prev_close == D("-351.30")
    # sells consume start-of-day units first: 80 x (96 - 100) - 0.8 fee realized;
    # 20 SOD units x (96 - 100) + 50 new units x (96 - 95.01 all-in) unrealized
    assert day.realized == D("-320.80") and day.unrealized == D("-30.50")
    assert day.session_date == NOW.date()
    # lifetime strategy P&L is a different number: FIFO lots (20 @ 100 + 50 @ 95 open),
    # every fee paid - and yesterday's 1.00 buy fee is not part of today's P&L
    lifetime = pf.strategy_pnl(db_session, p, s.id, NOW)
    assert (lifetime.realized, lifetime.unrealized, lifetime.buy_fees) == (
        D("-320.80"),
        D("-30"),
        D("1.5"),
    )
    assert lifetime.total == val.equity - D("100000") == D("-352.30")
    assert lifetime.total == day.total - D("1")
