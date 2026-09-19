"""Execution engine against live Postgres: signal -> decision -> order -> fill ->
lot/position with audit rows; rejected proposals recorded; sizing respects the
bucket, the reserve and the broker's fees; FIFO lots; deferral while the market is
closed (including weekday holidays at fill time); asynchronous broker fills
reconciled idempotently (Alpaca paper through httpx.MockTransport); broker failures.

Every test builds its own portfolio/instrument/strategy under a nonce and runs
inside the rolled-back `db_session` (lessons/0008). Tests that pin the engine clock
build their bars relative to that clock (`as_of`), never to the wall clock, so they
stay deterministic forever."""

import json
import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import func, select

from sova.cli import main
from sova.execution import portfolio as pf
from sova.execution.engine import ExecutionEngine, make_proposal
from sova.execution.registry import ensure_strategy_row
from sova.execution.strategy import CodeStrategy, SignalSpec
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import (
    Allocation,
    AuditLog,
    Decision,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    PortfolioSnapshot,
    Position,
    Prediction,
    Signal,
)
from sova.providers.base import BarData, BrokerAdapter, OrderRequest, OrderResult
from sova.providers.broker.alpaca_paper import AlpacaPaperBroker
from sova.providers.broker.sim import SimulatedPaperBroker
from sova.risk.engine import CHECKS, RiskCheckResult, RiskEngine
from tests.conftest import requires_db

pytestmark = requires_db

NOW = datetime.now(UTC)
SATURDAY = datetime(2026, 9, 19, 21, 30, tzinfo=UTC)  # pinned clock: NYSE closed


class StubRisk:
    """Approves or rejects everything; records what it was asked."""

    def __init__(self, approve: bool = True):
        self.approve = approve
        self.proposals = []

    def approves(self, proposal, now=None):
        self.proposals.append(proposal)
        return self.approve, [RiskCheckResult("stub", self.approve, "stub verdict")]


class ExplodingBroker(BrokerAdapter):
    name = "boom"

    def submit_order(self, request: OrderRequest) -> OrderResult:
        raise RuntimeError("upstream 503")

    def get_positions(self):
        return {}


def _recent_sessions(n: int = 5, as_of: datetime = NOW) -> list:
    """The last `n` US sessions whose close is already known at `as_of`. Tests that
    pin the engine clock pass it, so their bars sit before the pinned time forever
    instead of drifting with the wall clock."""
    days = mcal.sessions_between("US", as_of.date() - timedelta(days=21), as_of.date())
    closed = [
        d
        for d in days
        if mcal.bar_close_time("US", datetime.combine(d, time(4), tzinfo=UTC)) <= as_of
    ]
    return closed[-n:]


def _setup(
    session,
    price="100",
    capital="100000",
    reserve="20000",
    status="paper",
    config=None,
    as_of: datetime = NOW,
    asset_class: str = "etf",
):
    nonce = uuid.uuid4().hex[:6].upper()
    portfolio = pf.ensure_default_portfolio(
        session,
        name=f"test:{nonce}",
        initial_capital=capital,
        reserved_capital=reserve,
        owner_email=f"{nonce.lower()}@test.local",
    )
    crypto = asset_class == "crypto"
    inst = Instrument(
        symbol=f"ZT{nonce}-USD" if crypto else f"ZT{nonce}",  # '-USD' classifies as crypto
        exchange="" if crypto else "TEST",
        asset_class=asset_class,
        currency="USD",
    )
    session.add(inst)
    session.flush()
    p = Decimal(price)
    if crypto:  # 24/7: one bar per calendar day, stamped at 00:00 UTC like vendors do
        stamps = [
            datetime.combine(as_of.date() - timedelta(days=k), time(0), tzinfo=UTC)
            for k in range(7, 0, -1)
        ]
    else:
        stamps = [datetime.combine(d, time(4), tzinfo=UTC) for d in _recent_sessions(as_of=as_of)]
    bars = [
        BarData(ts=ts, open=p, high=p, low=p, close=p, volume=Decimal("10000000")) for ts in stamps
    ]
    upsert_bars(session, inst, "1d", bars, "test")

    class TestStrategy(CodeStrategy):
        key = f"test_{nonce.lower()}"
        name = "engine test strategy"
        family = "quant"
        default_config = {
            "bucket_pct": 10,
            "default_size_pct": 50,
            "asset_class": asset_class,
            **(config or {}),
        }

    row = ensure_strategy_row(session, TestStrategy)
    row.status = status
    session.flush()
    return SimpleNamespace(nonce=nonce, portfolio=portfolio, inst=inst, row=row, price=p)


def _broker(price, slippage="0"):
    return SimulatedPaperBroker(
        price_fn=lambda sym, at=None: Decimal(price),
        slippage_bps=Decimal(slippage),
        allow_closed=True,
    )


def _engine(session, s, risk=None, broker=None, **kw):
    return ExecutionEngine(
        session,
        broker or _broker(s.price),
        risk_engine=risk,
        use_allocator=False,
        portfolio=s.portfolio,
        **kw,
    )


def _buy(symbol, pct=None, action="buy"):
    return SignalSpec(symbol, action, 0.8, "weeks", "test signal", size_pct_of_bucket=pct)


def _audit_actions(session, object_id) -> set[str]:
    return set(
        session.execute(
            select(AuditLog.action).where(AuditLog.object_id == str(object_id))
        ).scalars()
    )


def _audit_count(session, object_id, action) -> int:
    return session.execute(
        select(func.count(AuditLog.id)).where(
            AuditLog.object_id == str(object_id), AuditLog.action == action
        )
    ).scalar_one()


def _fills(session, order_id) -> list:
    return list(
        session.execute(select(Fill).where(Fill.order_id == order_id).order_by(Fill.filled_at))
        .scalars()
        .all()
    )


class AlpacaScript:
    """httpx.MockTransport handler standing in for paper-api.alpaca.markets: POST
    /v2/orders answers `accepted` (no fill — Alpaca fills asynchronously); GET
    /v2/orders/ord-1 replays a scripted sequence of order states, the last one
    repeating. No network is ever touched."""

    def __init__(self, states, order_id="ord-1"):
        self.states = list(states)
        self.order_id = order_id
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        if request.method == "POST" and request.url.path == "/v2/orders":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "id": self.order_id,
                    "status": "accepted",
                    "symbol": body["symbol"],
                    "qty": body["qty"],
                    "filled_qty": "0",
                    "filled_avg_price": None,
                    "filled_at": None,
                },
            )
        if request.method == "GET" and request.url.path == f"/v2/orders/{self.order_id}":
            state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            return httpx.Response(200, json={"id": self.order_id, **state})
        return httpx.Response(404, json={"message": "no route"})


def _alpaca(states):
    script = AlpacaScript(states)
    client = httpx.Client(transport=httpx.MockTransport(script))
    return AlpacaPaperBroker("PKTESTKEY", "test-secret", client=client), script


def _state(status, filled_qty="0", avg=None, at="2026-09-18T14:31:00Z"):
    return {
        "status": status,
        "filled_qty": filled_qty,
        "filled_avg_price": avg,
        "filled_at": at if avg is not None else None,
    }


def test_signal_to_position_chain_with_audit_rows(db_session):
    s = _setup(db_session)
    risk = StubRisk()
    rep = _engine(db_session, s, risk).process(s.row, [_buy(s.inst.symbol)])

    assert (rep.signals, rep.approved, rep.rejected, rep.filled) == (1, 1, 0, 1)
    signal = db_session.get(Signal, rep.signal_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])
    order = db_session.get(Order, rep.order_ids[0])
    fill = db_session.get(Fill, rep.fill_ids[0])
    assert signal.strategy_id == s.row.id and signal.action == "buy"
    assert decision.signal_id == signal.id and decision.status == "executed"
    assert decision.decided_by_kind == "system" and decision.decided_by_id == "execution.engine"
    assert {c["check"] for c in decision.risk_checks} >= {"price_available", "sizing", "stub"}
    # bucket 10% of 100k = 10k; 50% of it = 5k; 50 units at 100
    assert decision.quantity == Decimal("50") and decision.notional == Decimal("5000")
    assert order.decision_id == decision.id and order.mode == "paper" and order.broker == "sim"
    assert order.status == "filled" and order.strategy_id == s.row.id
    assert fill.order_id == order.id and fill.quantity == 50 and fill.price == Decimal("100")

    lot = db_session.execute(select(Lot).where(Lot.open_fill_id == fill.id)).scalar_one()
    assert lot.quantity_remaining == 50 and lot.cost_basis_per_unit == Decimal("100")
    assert lot.strategy_id == s.row.id
    pos = pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id)
    assert pos.quantity == 50 and pos.avg_cost == Decimal("100")

    # the proposal handed to the risk engine carried the sized trade
    prop = risk.proposals[0]
    assert (prop.symbol, prop.side, prop.notional, prop.mode) == (
        s.inst.symbol,
        "buy",
        Decimal("5000"),
        "paper",
    )

    assert "signal.created" in _audit_actions(db_session, signal.id)
    assert "decision.approved" in _audit_actions(db_session, decision.id)
    assert {"order.placed"} <= _audit_actions(db_session, order.id)
    assert "order.filled" in _audit_actions(db_session, fill.id)
    assert "lot.opened" in _audit_actions(db_session, lot.id)
    snap = db_session.get(PortfolioSnapshot, rep.snapshot_id)
    assert snap.cash == Decimal("95000") and snap.equity == Decimal("100000")
    assert "portfolio.snapshot" in _audit_actions(db_session, snap.id)


def test_rejected_proposal_is_recorded_not_dropped(db_session):
    s = _setup(db_session)
    rep = _engine(db_session, s, StubRisk(approve=False)).process(s.row, [_buy(s.inst.symbol)])
    assert (rep.signals, rep.approved, rep.rejected, rep.filled) == (1, 0, 1, 0)
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert decision.status == "rejected"
    assert any(c["check"] == "stub" and not c["passed"] for c in decision.risk_checks)
    assert "rejected by: stub" in decision.reason
    assert (
        not db_session.execute(select(Order).where(Order.decision_id == decision.id))
        .scalars()
        .all()
    )
    rows = (
        db_session.execute(
            select(AuditLog).where(
                AuditLog.object_id == str(decision.id), AuditLog.action == "decision.rejected"
            )
        )
        .scalars()
        .all()
    )
    assert rows and rows[0].actor_kind == "risk_engine"
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id) is None


def test_sizing_respects_bucket_headroom(db_session):
    s = _setup(db_session)
    engine = _engine(db_session, s, StubRisk())
    first = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    assert db_session.get(Decision, first.decision_ids[0]).notional == Decimal("5000")
    # asks for 100% of the bucket but only 5k headroom is left -> 50 units, not 100
    second = engine.process(s.row, [_buy(s.inst.symbol, 100)])
    d2 = db_session.get(Decision, second.decision_ids[0])
    assert d2.status == "executed" and d2.quantity == Decimal("50")
    assert pf.strategy_exposure(db_session, s.portfolio, s.row.id) == Decimal("10000")
    # bucket full: the proposal is recorded as rejected by the headroom check
    third = engine.process(s.row, [_buy(s.inst.symbol, 10)])
    d3 = db_session.get(Decision, third.decision_ids[0])
    assert d3.status == "rejected"
    assert any(c["check"] == "strategy_bucket_headroom" and not c["passed"] for c in d3.risk_checks)
    assert third.rejected == 1 and third.filled == 0


def test_buy_leaves_reserve_and_slippage_room(db_session):
    s = _setup(db_session, config={"bucket_pct": 100})
    engine = _engine(db_session, s, StubRisk(), broker=_broker("100", slippage="5"))
    rep = engine.process(s.row, [_buy(s.inst.symbol, 100)])
    d = db_session.get(Decision, rep.decision_ids[0])
    # 80k above the reserve, minus a 10 bps buffer -> 799 units, fill at 100.05
    assert d.quantity == Decimal("799")
    assert pf.cash(db_session, s.portfolio) >= Decimal(s.portfolio.reserved_capital)


def test_fifo_lots_realized_pnl(db_session):
    s = _setup(db_session)
    prices = {"px": Decimal("100")}
    broker = SimulatedPaperBroker(
        price_fn=lambda sym, at=None: prices["px"], slippage_bps=Decimal(0), allow_closed=True
    )
    clock = {"now": NOW - timedelta(hours=3)}
    engine = _engine(
        db_session,
        s,
        StubRisk(),
        broker=broker,
        now_fn=lambda: clock["now"],
        mark_fn=lambda sym: prices["px"],
    )
    engine.process(s.row, [_buy(s.inst.symbol, 10)])  # 10 units @100
    prices["px"] = Decimal("110")
    clock["now"] += timedelta(hours=1)
    engine.process(s.row, [_buy(s.inst.symbol, 11)])  # 10 units @110
    prices["px"] = Decimal("120")
    clock["now"] += timedelta(hours=1)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 18, action="sell")])  # 15 units @120

    fill = db_session.get(Fill, rep.fill_ids[0])
    assert fill.quantity == 15 and fill.filled_at == clock["now"]  # sim clock stamps fills
    lots = (
        db_session.execute(
            select(Lot)
            .where(Lot.portfolio_id == s.portfolio.id, Lot.instrument_id == s.inst.id)
            .order_by(Lot.opened_at)
        )
        .scalars()
        .all()
    )
    assert [lot.quantity_remaining for lot in lots] == [Decimal("0"), Decimal("5")]
    assert lots[0].closed_at is not None and lots[1].closed_at is None
    assert lots[0].realized_pnl == Decimal("200") and lots[1].realized_pnl == Decimal("50")
    assert lots[0].close_detail["method"] == "FIFO"
    assert str(fill.id) in lots[0].close_detail["close_fill_ids"]
    pos = pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id)
    assert pos.quantity == 5 and pos.avg_cost == Decimal("105")
    val = pf.valuation(db_session, s.portfolio, clock["now"], price_fn=lambda sym: Decimal("120"))
    assert val.cash == Decimal("99700") and val.equity == Decimal("100300")
    closed_audit = db_session.execute(
        select(AuditLog).where(AuditLog.object_id == str(fill.id), AuditLog.action == "lot.closed")
    ).scalar_one()
    assert closed_audit.after["realized_pnl"] == "250.0000"


def test_hold_and_impossible_close(db_session):
    s = _setup(db_session)
    engine = _engine(db_session, s, StubRisk())
    rep = engine.process(
        s.row,
        [
            SignalSpec(s.inst.symbol, "hold", 0.3, "days", "nothing to do"),
            SignalSpec(s.inst.symbol, "close", 0.3, "days", "flatten"),
        ],
    )
    assert rep.signals == 2 and rep.holds == 1 and len(rep.decision_ids) == 1
    d = db_session.get(Decision, rep.decision_ids[0])
    assert d.status == "rejected"
    assert any(c["check"] == "position_available" and not c["passed"] for c in d.risk_checks)


def test_orders_defer_while_market_closed_then_fill_pending(db_session):
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: saturday, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    assert rep.approved == 1 and rep.pending == 1 and rep.filled == 0
    order = db_session.get(Order, rep.order_ids[0])
    assert order.status == "new" and order.broker_order_id is None
    assert "order.deferred" in _audit_actions(db_session, order.id)
    assert db_session.get(Decision, rep.decision_ids[0]).status == "approved"

    monday_open = datetime(2026, 9, 21, 14, 0, tzinfo=UTC)
    later = _engine(db_session, s, StubRisk(), now_fn=lambda: monday_open, defer_when_closed=True)
    pend = later.fill_pending(s.row.key)
    assert pend.order_ids == [order.id] and pend.filled == 1
    db_session.refresh(order)
    assert order.status == "filled" and order.broker == "sim"
    assert db_session.get(Decision, rep.decision_ids[0]).status == "executed"
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id).quantity == 50


def test_broker_failure_marks_order_rejected_without_dangling_decision(db_session):
    s = _setup(db_session)
    rep = _engine(db_session, s, StubRisk(), broker=ExplodingBroker()).process(
        s.row, [_buy(s.inst.symbol)]
    )
    assert rep.approved == 1 and rep.unfilled == 1 and rep.filled == 0
    order = db_session.get(Order, rep.order_ids[0])
    assert order.status == "rejected" and order.broker == "boom"
    entry = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(order.id), AuditLog.action == "order.rejected"
        )
    ).scalar_one()
    assert "upstream 503" in entry.after["reason"]
    assert db_session.get(Decision, rep.decision_ids[0]).status == "approved"
    assert not db_session.execute(select(Fill).where(Fill.order_id == order.id)).scalars().all()


def test_make_proposal_only_passes_known_fields():
    prop = make_proposal(
        portfolio_id=uuid.uuid4(),
        symbol="SPY",
        side="buy",
        notional=Decimal("1"),
        mode="paper",
        not_a_field=123,
    )
    assert prop.symbol == "SPY" and not hasattr(prop, "not_a_field")


def test_real_risk_engine_and_allocator_integration(db_session):
    """The engine, the risk engine and the allocator agree end to end: an owner base
    target of 10% gives a 10k bucket; a 5k buy passes every §9 check; a 100%-of-capital
    buy is rejected by max_position_pct and recorded."""
    s = _setup(db_session, config={"bucket_pct": 100})
    db_session.add(
        Allocation(
            portfolio_id=s.portfolio.id,
            strategy_id=s.row.id,
            target_pct=Decimal("10"),
            min_pct=Decimal("0"),
            max_pct=Decimal("20"),
            set_by_kind="user",
            set_by_id="owner",
            rationale="test base target",
        )
    )
    db_session.flush()
    engine = ExecutionEngine(
        db_session, _broker(s.price), risk_engine=RiskEngine(db_session), portfolio=s.portfolio
    )
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    assert rep.bucket == Decimal("10000") and rep.bucket_source == "allocator"
    d = db_session.get(Decision, rep.decision_ids[0])
    names = {c["check"] for c in d.risk_checks}
    assert set(CHECKS) <= names
    assert d.status == "executed", [c for c in d.risk_checks if not c["passed"]]

    big = ExecutionEngine(
        db_session,
        _broker(s.price),
        risk_engine=RiskEngine(db_session),
        portfolio=s.portfolio,
        use_allocator=False,
    )
    rep2 = big.process(s.row, [_buy(s.inst.symbol, 100)])
    d2 = db_session.get(Decision, rep2.decision_ids[0])
    assert d2.status == "rejected"
    failed = {c["check"] for c in d2.risk_checks if not c["passed"]}
    assert "max_position_pct" in failed


def test_ensure_default_portfolio_is_idempotent_and_audited(db_session):
    name = f"test:{uuid.uuid4().hex[:8]}"
    a = pf.ensure_default_portfolio(db_session, name=name, owner_email=f"{name}@t.local")
    b = pf.ensure_default_portfolio(db_session, name=name)
    assert a.id == b.id and a.mode == "paper"
    assert a.initial_capital == Decimal("100000") and a.reserved_capital == Decimal("20000")
    assert "portfolio.created" in _audit_actions(db_session, a.id)
    assert db_session.get(Portfolio, a.id).owner_id is not None
    assert pf.cash(db_session, a) == Decimal("100000")
    assert pf.valuation(db_session, a).equity == Decimal("100000")
    assert pf.positions_by_symbol(db_session, a, None) == {}
    assert (
        db_session.execute(select(Position).where(Position.portfolio_id == a.id)).scalars().all()
        == []
    )


def test_pending_orders_count_as_committed_positions_and_exposure(db_session):
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: saturday, defer_when_closed=True)
    first = engine.process(s.row, [_buy(s.inst.symbol, 50)])  # 50 units, deferred
    assert first.pending == 1
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id) is None
    # the strategy sees what it has already been granted ...
    assert engine.build_context(s.row).positions() == {s.inst.symbol: Decimal("50")}
    # ... and the bucket headroom is reduced by the in-flight notional
    second = engine.process(s.row, [_buy(s.inst.symbol, 100)])
    assert db_session.get(Decision, second.decision_ids[0]).quantity == Decimal("50")
    assert pf.pending_orders_by_symbol(db_session, s.portfolio, s.row.id) == {
        s.inst.symbol: Decimal("100")
    }


def test_execution_jobs_register_fill_and_run_ticks():
    from sova.worker.execution_jobs import (
        job_paper_fill,
        job_paper_fill_nse,
        job_paper_run,
        register_execution_jobs,
    )

    class FakeScheduler:
        def __init__(self):
            self.jobs = {}

        def add_cron_job(self, key, cron, fn):
            self.jobs[key] = (cron, fn)

        def start(self):
            pass

        def shutdown(self):
            pass

    sched = FakeScheduler()
    register_execution_jobs(sched)
    assert sched.jobs["paper.run"] == ("30 21 * * 1-5", job_paper_run)  # after the 21:15 bars job
    assert sched.jobs["paper.fill"] == ("35 14 * * 1-5", job_paper_fill)  # inside the US session
    # NSE is closed at 14:35 UTC: without its own slot India orders never fill (lessons/0021)
    cron, fn = sched.jobs["paper.fill.nse"]
    # each market's deferred orders fill right after its daily bars are stored, at that
    # session's open (B60); NSE has its own slot (lessons/0021)
    assert (cron, fn) == ("19 10 * * 1-5", job_paper_fill_nse)
    assert sched.jobs["paper.fill.us"] == ("20 21 * * 1-5", job_paper_fill)


def test_stale_deferred_orders_expire_instead_of_filling(db_session):
    """B18: a deferred order older than the max age is cancelled (audited), never filled
    at a later price; a fresh one is left for `fill_pending`."""
    s = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert order.status == "new"

    monday = datetime(2026, 9, 21, 14, 0, tzinfo=UTC)
    fresh = _engine(db_session, s, StubRisk(), now_fn=lambda: monday)
    assert fresh.expire_stale_orders(timedelta(days=5)).cancelled == 0
    assert order.status == "new"

    late = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)  # nine days after placement
    eng = _engine(db_session, s, StubRisk(), now_fn=lambda: late)
    out = eng.expire_stale_orders(timedelta(days=5))
    assert out.cancelled == 1 and "expired unsubmitted" in out.notes[0]
    assert order.status == "cancelled" and decision.status == "approved"
    assert "expired unsubmitted" in decision.reason
    assert _audit_count(db_session, order.id, "order.cancelled") == 1
    pend = eng.fill_pending(s.row.key)
    assert pend.order_ids == [] and pend.filled == 0
    assert not db_session.execute(select(Fill).where(Fill.order_id == order.id)).scalars().all()


def test_expiry_spares_exits_and_the_nse_slot_leaves_other_markets_alone(db_session):
    """A deferred SELL is an exit: it is never expired, however old (a retired strategy
    would not re-emit it). And the NSE fill slot skips orders of other markets without
    writing a deferral audit row for them."""
    s = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    order.side = "sell"  # the same deferred order, as an exit
    db_session.flush()
    late = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)
    eng = _engine(db_session, s, StubRisk(), now_fn=lambda: late)
    assert eng.expire_stale_orders(timedelta(days=5)).cancelled == 0 and order.status == "new"

    before = _audit_count(db_session, order.id, "order.deferred")
    nse_slot = datetime(2026, 9, 21, 3, 50, tzinfo=UTC)  # US closed, NSE open
    eng2 = _engine(db_session, s, StubRisk(), now_fn=lambda: nse_slot)
    out = eng2.fill_pending(markets={"NSE"})
    assert out.order_ids == [] and out.pending == 0 and order.status == "new"
    assert _audit_count(db_session, order.id, "order.deferred") == before


def test_fill_job_expires_before_it_fills(monkeypatch):
    """The worker path: reconcile -> expire stale -> fill; `0` disables the expiry."""
    from sova.config import get_settings
    from sova.execution import engine as engine_mod
    from sova.worker import execution_jobs

    calls: list = []

    class FakeReport:
        cancelled, notes = 2, ["A: expired", "B: expired"]

        def as_dict(self):
            return dict.fromkeys(
                (
                    "order_ids",
                    "filled",
                    "partial",
                    "unfilled",
                    "pending",
                    "equity",
                    "cash",
                    "reconciled",
                    "cancelled",
                    "fill_ids",
                    "notes",
                ),
                0,
            )

    class FakeEngine:
        def __init__(self, *a, **k):
            pass

        def reconcile_submitted(self, now):
            calls.append("reconcile")
            return FakeReport()

        def expire_stale_orders(self, max_age):
            calls.append(("expire", max_age))
            return FakeReport()

        def fill_pending(self, markets=None, next_open=False):
            assert next_open is True  # the default fill model (B60)
            calls.append(("fill", markets))
            return FakeReport()

    monkeypatch.setattr(engine_mod, "ExecutionEngine", FakeEngine)
    monkeypatch.setattr(execution_jobs, "_broker", lambda *a: None)
    # independent of the developer's .env (a rollback there is SOVA_PAPER_DEFERRED_FILL)
    base = get_settings().model_copy(
        update={"paper_deferred_fill": "next_open", "paper_order_max_age_days": 5.0}
    )
    monkeypatch.setattr("sova.config.get_settings", lambda: base)
    out = execution_jobs.fill_pending_orders("S", markets={"NSE"})
    assert calls == ["reconcile", ("expire", timedelta(days=5)), ("fill", {"NSE"})]
    assert out["expired"] == 2 and out["expired_notes"] == ["A: expired", "B: expired"]

    calls.clear()
    off = base.model_copy(update={"paper_order_max_age_days": 0})
    monkeypatch.setattr("sova.config.get_settings", lambda: off)
    assert execution_jobs.fill_pending_orders("S")["expired"] == 0
    assert calls == ["reconcile", ("fill", None)]


# ------------------------------------------------------------ async reconciliation
def test_alpaca_accepted_order_is_reconciled_into_exactly_one_fill(db_session):
    """POST answers `accepted`; the fill lands later and is booked by the next
    reconcile — one Fill, one Lot, one Position, decision executed — and a further
    reconcile changes nothing."""
    s = _setup(db_session)
    broker, script = _alpaca(
        [_state("accepted"), _state("filled", "50", "100.2", "2026-09-18T14:31:00Z")]
    )
    engine = _engine(db_session, s, StubRisk(), broker=broker)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert (rep.approved, rep.filled, rep.unfilled) == (1, 0, 1)
    assert order.status == "submitted" and order.broker_order_id == "ord-1"
    assert order.broker == "alpaca_paper" and decision.status == "approved"
    assert _fills(db_session, order.id) == []
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id) is None
    assert "order.submitted" in _audit_actions(db_session, order.id)
    assert script.calls[-1].method == "POST"

    still_working = engine.reconcile_submitted()  # broker: still `accepted`
    assert still_working.reconciled == 1 and still_working.fill_ids == []
    assert order.status == "submitted" and decision.status == "approved"
    assert _audit_count(db_session, order.id, "order.reconciled") == 0  # no transition

    done = engine.reconcile_submitted()  # broker: filled 50 @ 100.2
    assert done.reconciled == 1 and done.filled == 1 and len(done.fill_ids) == 1
    (fill,) = _fills(db_session, order.id)
    assert fill.quantity == 50 and fill.price == Decimal("100.2") and fill.fee == 0
    assert fill.filled_at == datetime(2026, 9, 18, 14, 31, tzinfo=UTC)  # broker time
    assert order.status == "filled" and decision.status == "executed"
    lots = db_session.execute(select(Lot).where(Lot.open_fill_id == fill.id)).scalars().all()
    assert len(lots) == 1 and lots[0].quantity_remaining == 50
    pos = pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id)
    assert pos.quantity == 50 and pos.avg_cost == Decimal("100.2")
    assert pf.cash(db_session, s.portfolio) == Decimal("100000") - 50 * Decimal("100.2")
    assert _audit_count(db_session, order.id, "order.reconciled") == 1
    assert "order.filled" in _audit_actions(db_session, fill.id)
    assert done.snapshot_id is not None

    again = engine.reconcile_submitted()  # nothing in flight any more
    assert again.reconciled == 0 and again.fill_ids == []
    assert len(_fills(db_session, order.id)) == 1
    assert all(c.url.host == "paper-api.alpaca.markets" for c in script.calls)


def test_alpaca_partial_fill_then_completion_books_only_the_increment(db_session):
    s = _setup(db_session)
    broker, _ = _alpaca(
        [
            _state("partially_filled", "20", "100"),
            _state("partially_filled", "20", "100"),  # same state: nothing new to book
            _state("filled", "50", "100.6"),  # cumulative avg -> last 30 went at 101
        ]
    )
    engine = _engine(db_session, s, StubRisk(), broker=broker)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])

    first = engine.reconcile_submitted()
    assert first.partial == 1 and first.filled == 0 and len(first.fill_ids) == 1
    assert order.status == "partially_filled"
    assert decision.status == "approved"  # not executed until fully filled
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id).quantity == 20
    assert _audit_count(db_session, order.id, "order.reconciled") == 1

    same = engine.reconcile_submitted()
    assert same.reconciled == 1 and same.fill_ids == [] and same.partial == 1
    assert len(_fills(db_session, order.id)) == 1
    assert _audit_count(db_session, order.id, "order.reconciled") == 1  # idempotent

    done = engine.reconcile_submitted()
    assert done.filled == 1 and len(done.fill_ids) == 1
    fills = _fills(db_session, order.id)
    assert [(f.quantity, f.price) for f in fills] == [
        (Decimal("20"), Decimal("100")),
        (Decimal("30"), Decimal("101")),
    ]
    assert order.status == "filled" and decision.status == "executed"
    pos = pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id)
    assert pos.quantity == 50 and pos.avg_cost == Decimal("100.6")  # matches the broker
    assert (
        db_session.execute(
            select(func.count(Lot.id)).where(
                Lot.portfolio_id == s.portfolio.id, Lot.instrument_id == s.inst.id
            )
        ).scalar_one()
        == 2
    )


def test_alpaca_cancelled_at_broker_leaves_decision_approved_with_reason(db_session):
    s = _setup(db_session)
    broker, _ = _alpaca([_state("canceled")])
    engine = _engine(db_session, s, StubRisk(), broker=broker)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])
    before = decision.reason

    recon = engine.reconcile_submitted()
    assert recon.reconciled == 1 and recon.cancelled == 1 and recon.fill_ids == []
    assert order.status == "cancelled" and order.broker_order_id == "ord-1"
    assert decision.status == "approved"
    assert decision.reason.startswith(before) and "canceled" in decision.reason
    assert {"order.cancelled", "order.reconciled"} <= _audit_actions(db_session, order.id)
    assert _fills(db_session, order.id) == []
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id) is None
    # released: the strategy no longer sees it as committed
    assert engine.build_context(s.row).positions() == {}
    assert engine.reconcile_submitted().reconciled == 0


def test_reconcile_is_a_noop_for_the_sim_and_ignores_other_brokers_orders(db_session):
    s = _setup(db_session)
    sim_engine = _engine(db_session, s, StubRisk())
    assert sim_engine.reconcile_submitted().reconciled == 0  # sim fills synchronously

    broker, script = _alpaca([_state("accepted")])
    alpaca_engine = _engine(db_session, s, StubRisk(), broker=broker)
    alpaca_engine.process(s.row, [_buy(s.inst.symbol, 10)])
    # an engine on another broker never polls (or touches) alpaca's in-flight order
    assert sim_engine.reconcile_submitted().reconciled == 0
    assert alpaca_engine.reconcile_submitted().reconciled == 1
    assert sum(1 for c in script.calls if c.method == "GET") == 1


def test_fill_pending_only_submits_orders_placed_through_this_broker(db_session):
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: saturday, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    assert order.status == "new" and order.broker == "sim"

    monday_open = datetime(2026, 9, 21, 14, 0, tzinfo=UTC)
    other = _engine(db_session, s, StubRisk(), broker=ExplodingBroker(), now_fn=lambda: monday_open)
    skipped = other.fill_pending(s.row.key)
    assert skipped.order_ids == [] and order.status == "new"  # not its order

    mine = _engine(db_session, s, StubRisk(), now_fn=lambda: monday_open)
    assert mine.fill_pending(s.row.key).filled == 1 and order.status == "filled"


def test_fill_pending_on_a_weekday_holiday_keeps_the_order_pending(db_session):
    """Deferred Thursday after the close; Friday is a weekday holiday (Independence
    Day observed 2026-07-03): the strict sim would refuse, so the order stays 'new'
    with one re-deferral audit row, and fills on Monday."""
    thursday_close = datetime(2026, 7, 2, 21, 30, tzinfo=UTC)
    s = _setup(db_session, as_of=thursday_close)

    def strict_at(at):  # strict market hours, clock pinned like the engine's
        return SimulatedPaperBroker(
            price_fn=lambda sym, _at=None: Decimal("100"),
            slippage_bps=Decimal(0),
            now_fn=lambda: at,
        )

    engine = _engine(
        db_session,
        s,
        StubRisk(),
        broker=strict_at(thursday_close),
        now_fn=lambda: thursday_close,
        defer_when_closed=True,
    )
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert rep.pending == 1 and order.status == "new"

    holiday = datetime(2026, 7, 3, 14, 35, tzinfo=UTC)
    assert not mcal.is_open("US", holiday)
    hol = _engine(db_session, s, StubRisk(), broker=strict_at(holiday), now_fn=lambda: holiday)
    r1 = hol.fill_pending(s.row.key)
    assert r1.order_ids == [] and r1.pending == 1 and r1.unfilled == 0 and r1.filled == 0
    assert order.status == "new" and order.broker_order_id is None
    assert decision.status == "approved"
    assert _audit_count(db_session, order.id, "order.deferred") == 2  # placement + holiday
    r2 = hol.fill_pending(s.row.key)  # another tick on the same closed day
    assert r2.pending == 1 and order.status == "new"
    assert _audit_count(db_session, order.id, "order.deferred") == 2  # audited once
    assert "order.rejected" not in _audit_actions(db_session, order.id)

    monday = datetime(2026, 7, 6, 14, 35, tzinfo=UTC)
    mon = _engine(db_session, s, StubRisk(), broker=strict_at(monday), now_fn=lambda: monday)
    r3 = mon.fill_pending(s.row.key)
    assert r3.order_ids == [order.id] and r3.filled == 1
    assert order.status == "filled" and decision.status == "executed"

    # a broker that queues closed-market orders itself (allow_closed sim, Alpaca) is
    # still submitted to while closed
    s2 = _setup(db_session, as_of=thursday_close)
    eng2 = _engine(db_session, s2, StubRisk(), now_fn=lambda: thursday_close)
    eng2.defer_when_closed = True
    rep2 = eng2.process(s2.row, [_buy(s2.inst.symbol, 50)])
    assert rep2.pending == 1
    queued = _engine(db_session, s2, StubRisk(), broker=_broker("100"), now_fn=lambda: holiday)
    assert queued.fill_pending(s2.row.key).filled == 1


def test_partial_fill_leaves_decision_approved_until_complete(db_session):
    s = _setup(db_session)
    half = SimulatedPaperBroker(
        price_fn=lambda sym, at=None: Decimal("100"),
        slippage_bps=Decimal(0),
        allow_closed=True,
        partial_fill_ratio=Decimal("0.5"),
    )
    rep = _engine(db_session, s, StubRisk(), broker=half).process(s.row, [_buy(s.inst.symbol, 50)])
    assert (rep.approved, rep.filled, rep.partial, rep.unfilled) == (1, 0, 1, 0)
    order = db_session.get(Order, rep.order_ids[0])
    assert order.status == "partially_filled"
    assert db_session.get(Decision, rep.decision_ids[0]).status == "approved"
    (fill,) = _fills(db_session, order.id)
    assert fill.quantity == 25
    assert pf.get_position(db_session, s.portfolio.id, s.row.id, s.inst.id).quantity == 25


# ------------------------------------------------------------------ sizing / marks
def test_crypto_buy_sizes_for_fee_and_slippage_and_never_breaches_reserve(db_session):
    """100% of a 100% bucket on a 25 bps-fee crypto symbol: the fill (slippage + fee)
    must land above the owner's reserve, and the sizing must not be timid about it."""
    s = _setup(db_session, config={"bucket_pct": 100}, as_of=SATURDAY, asset_class="crypto")
    broker = SimulatedPaperBroker(  # strict hours (crypto is 24/7); default fee model
        price_fn=lambda sym, at=None: Decimal("100"),
        slippage_bps=Decimal("10"),
        now_fn=lambda: SATURDAY,
    )
    engine = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: SATURDAY)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 100)])
    assert rep.filled == 1
    fill = db_session.get(Fill, rep.fill_ids[0])
    assert fill.price == Decimal("100.1") and fill.fee > 0  # 25 bps really charged
    reserve = Decimal(s.portfolio.reserved_capital)
    cash = pf.cash(db_session, s.portfolio)
    assert cash >= reserve, f"reserve breached by {reserve - cash}"
    assert cash - reserve < 2 * fill.price  # within two units of the cap
    d = db_session.get(Decision, rep.decision_ids[0])
    assert d.quantity == Decimal("797")
    detail = next(c["detail"] for c in d.risk_checks if c["check"] == "cash_available")
    assert "est. fee" in detail

    # fee-free ETF sizing is unchanged: 80k above the reserve less the 10 bps buffer
    s2 = _setup(db_session, config={"bucket_pct": 100})
    rep2 = _engine(db_session, s2, StubRisk(), broker=_broker("100", slippage="5")).process(
        s2.row, [_buy(s2.inst.symbol, 100)]
    )
    assert db_session.get(Decision, rep2.decision_ids[0]).quantity == Decimal("799")


def test_mark_ignores_a_bar_whose_session_has_not_closed_yet(db_session):
    """Vendors stamp 1d bars at session start: at 14:00 UTC today's bar has Bar.ts <=
    now but its close is not known until 20:00 UTC. The engine's mark must not leak
    it (the naive `latest_close` would)."""
    friday_noon = datetime(2026, 9, 18, 14, 0, tzinfo=UTC)
    friday_close = datetime(2026, 9, 18, 21, 30, tzinfo=UTC)
    s = _setup(db_session, as_of=friday_noon)  # bars through Thursday at 100
    upsert_bars(
        db_session,
        s.inst,
        "1d",
        [
            BarData(
                ts=datetime(2026, 9, 18, 4, tzinfo=UTC),
                open=Decimal("150"),
                high=Decimal("150"),
                low=Decimal("150"),
                close=Decimal("150"),
                volume=Decimal("1"),
            )
        ],
        "test",
    )
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: friday_noon)
    assert pf.latest_close(db_session, s.inst, friday_noon) == Decimal("150")  # the trap
    assert engine.mark(s.inst.symbol, friday_noon) == Decimal("100")
    assert engine.mark(s.inst.symbol, friday_close) == Decimal("150")
    assert engine.mark(s.inst.symbol) == Decimal("100")  # defaults to the engine clock

    strict = _engine(
        db_session,
        s,
        StubRisk(),
        now_fn=lambda: friday_close,
        mark_fn=lambda sym: None,
        strict_marks=True,
    )
    assert strict.mark(s.inst.symbol) is None  # backtests: no injected mark -> no price
    rep = strict.process(s.row, [_buy(s.inst.symbol, 50)])
    assert rep.rejected == 1 and rep.filled == 0
    d = db_session.get(Decision, rep.decision_ids[0])
    assert any(c["check"] == "price_available" and not c["passed"] for c in d.risk_checks)


def test_context_predictions_are_as_of_now_not_todays_status(db_session):
    """Under a supplied clock a prediction is visible iff it was registered by `now`
    and its horizon had not ended — whatever its status is today (filtering on
    status=='open' would drop everything already scored: survivorship bias)."""
    s = _setup(db_session)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)

    def pred(registered_at, horizon_end, status, claim, confidence="0.70"):
        row = Prediction(
            claim=f"{claim} {s.nonce}",
            instrument_id=s.inst.id,
            direction="up",
            horizon_end=horizon_end,
            confidence=Decimal(confidence),
            registered_at=registered_at,
            status=status,
            rationale="test",
        )
        db_session.add(row)
        return row

    scored_since = pred(t0 - timedelta(days=2), t0 + timedelta(days=5), "scored", "open then")
    still_open = pred(t0 - timedelta(days=1), t0 + timedelta(days=1), "open", "open")
    weak = pred(t0 - timedelta(days=1), t0 + timedelta(days=1), "open", "weak", "0.20")
    pred(t0 + timedelta(hours=1), t0 + timedelta(days=5), "open", "registered later")
    pred(t0 - timedelta(days=10), t0 - timedelta(days=1), "scored", "horizon ended")
    pred(t0 - timedelta(days=10), t0, "open", "ends exactly now")
    db_session.flush()

    ctx = _engine(db_session, s, StubRisk(), now_fn=lambda: t0).build_context(s.row)
    assert {p.id for p in ctx.predictions(symbol=s.inst.symbol)} == {
        scored_since.id,
        still_open.id,
        weak.id,
    }
    assert {p.id for p in ctx.predictions(symbol=s.inst.symbol, min_confidence=0.5)} == {
        scored_since.id,
        still_open.id,
    }

    # under the wall clock the status filter still applies
    live_scored = pred(NOW - timedelta(hours=1), NOW + timedelta(days=1), "scored", "scored now")
    live_open = pred(NOW - timedelta(hours=1), NOW + timedelta(days=1), "open", "open now")
    db_session.flush()
    wall = _engine(db_session, s, StubRisk()).build_context(s.row)
    ids = {p.id for p in wall.predictions(symbol=s.inst.symbol)}
    assert live_open.id in ids and live_scored.id not in ids


def test_paper_run_broker_must_be_a_known_paper_broker():
    with pytest.raises(SystemExit) as excinfo:
        main(["paper", "run", "baseline_momentum", "--broker", "robinhood"])
    assert excinfo.value.code == 2


# ------------------------------------------------- structural closes vs pending buys
class RecordingBroker(SimulatedPaperBroker):
    """Sim broker that keeps every order request it was asked to fill."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.requests: list[OrderRequest] = []

    def submit_order(self, request: OrderRequest) -> OrderResult:
        self.requests.append(request)
        return super().submit_order(request)


def test_flatten_sells_only_what_is_held_and_cancels_the_pending_buy(db_session):
    """Verifier M5: held 10 with a buy of 4 deferred to the next open. A structural
    close must sell exactly 10 (never the committed 14: the broker would take the
    oversized sell before the ledger raised, and with the sim the raise rolled the
    savepoint back and left the position overnight) and cancel the pending buy so
    nothing re-enters at the open."""
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    friday = datetime(2026, 9, 18, 15, 0, tzinfo=UTC)  # inside the US session
    broker = RecordingBroker(
        price_fn=lambda sym, at=None: s.price, slippage_bps=Decimal(0), allow_closed=True
    )
    live = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: friday)
    assert live.process(s.row, [_buy(s.inst.symbol, 10)]).filled == 1  # 10% of 10k -> 10 units
    deferred = _engine(
        db_session, s, StubRisk(), broker=broker, now_fn=lambda: saturday, defer_when_closed=True
    )
    rep = deferred.process(s.row, [_buy(s.inst.symbol, 4)])
    assert rep.pending == 1
    pending_id = rep.order_ids[0]
    sym = s.inst.symbol
    assert pf.positions_by_symbol(db_session, s.portfolio, s.row.id) == {sym: Decimal(10)}
    assert pf.committed_positions_by_symbol(db_session, s.portfolio, s.row.id) == {sym: Decimal(14)}
    # the broker filter: another broker's engine does not count the sim's pending buy
    assert pf.pending_orders_by_symbol(db_session, s.portfolio, s.row.id, broker="sim") == {
        sym: Decimal(4)
    }
    assert pf.pending_orders_by_symbol(db_session, s.portfolio, s.row.id, broker="alpaca") == {}
    assert pf.committed_positions_by_symbol(db_session, s.portfolio, s.row.id, broker="alpaca") == {
        sym: Decimal(10)
    }
    # the strategy still sees what it was granted (buy sizing never re-asks for it)
    assert deferred.build_context(s.row).positions() == {sym: Decimal(14)}

    monday = datetime(2026, 9, 21, 19, 50, tzinfo=UTC)  # 15:50 ET
    flat = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: monday)
    rep = flat.flatten(s.row, now=monday, reason="test flatten")
    assert rep.signals == 1 and rep.approved == 1 and rep.filled == 1 and rep.cancelled == 1
    sells = [r for r in broker.requests if r.side == "sell"]
    assert [r.quantity for r in sells] == [Decimal(10)]  # the sim never saw a 14-unit sell
    assert pf.positions_by_symbol(db_session, s.portfolio, s.row.id) == {}
    assert pf.committed_positions_by_symbol(db_session, s.portfolio, s.row.id) == {}
    sell = db_session.get(Order, rep.order_ids[0])
    assert sell.side == "sell" and sell.quantity == Decimal(10) and sell.status == "filled"
    decision = db_session.get(Decision, sell.decision_id)
    avail = next(c for c in decision.risk_checks if c["check"] == "position_available")
    assert avail["passed"] and avail["detail"].startswith("held 10")  # pending buy already gone
    pending = db_session.get(Order, pending_id)
    assert pending.status == "cancelled" and pending.broker_order_id is None
    assert _audit_count(db_session, pending_id, "order.cancelled") == 1
    cancelled = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(pending_id), AuditLog.action == "order.cancelled"
        )
    ).scalar_one()
    assert cancelled.after["reason"] == "flatten: test flatten" and cancelled.after["filled"] == "0"
    pending_decision = db_session.get(Decision, pending.decision_id)
    assert pending_decision.status == "approved"
    assert "cancelled by engine flatten (test flatten)" in pending_decision.reason
    assert "cancelled 1 pending buy order(s)" in " ".join(rep.notes)
    # nothing left for the next `paper.fill` to submit
    assert flat.fill_pending(s.row.key).order_ids == []


def test_strategy_close_with_a_pending_buy_sells_only_the_position(db_session):
    """A strategy-issued close (not a flatten) leaves the deferred buy alone but is
    still sized off what is held, never off the committed total."""
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    friday = datetime(2026, 9, 18, 15, 0, tzinfo=UTC)
    broker = RecordingBroker(
        price_fn=lambda sym, at=None: s.price, slippage_bps=Decimal(0), allow_closed=True
    )
    live = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: friday)
    assert live.process(s.row, [_buy(s.inst.symbol, 10)]).filled == 1
    deferred = _engine(
        db_session, s, StubRisk(), broker=broker, now_fn=lambda: saturday, defer_when_closed=True
    )
    assert deferred.process(s.row, [_buy(s.inst.symbol, 4)]).pending == 1
    monday = datetime(2026, 9, 21, 15, 0, tzinfo=UTC)
    engine = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: monday)
    rep = engine.process(s.row, [_buy(s.inst.symbol, action="close")])
    assert rep.filled == 1 and rep.cancelled == 0
    assert [r.quantity for r in broker.requests if r.side == "sell"] == [Decimal(10)]
    decision = db_session.get(Decision, rep.decision_ids[0])
    avail = next(c for c in decision.risk_checks if c["check"] == "position_available")
    assert avail["detail"] == "held 10.00000000 (committed 14.00000000)"
    assert pf.positions_by_symbol(db_session, s.portfolio, s.row.id) == {}
    # the deferred buy is still the strategy's (it asked for it) and fills at the open
    assert pf.committed_positions_by_symbol(db_session, s.portfolio, s.row.id) == {
        s.inst.symbol: Decimal(4)
    }
    assert engine.fill_pending(s.row.key).filled == 1


def test_a_pending_sell_is_not_sold_twice_by_a_close(db_session):
    """Committed = held - pending sell: a close sizes off min(held, committed) so the
    deferred sell plus the close never exceed the position."""
    saturday = SATURDAY
    s = _setup(db_session, as_of=saturday)
    friday = datetime(2026, 9, 18, 15, 0, tzinfo=UTC)
    broker = RecordingBroker(
        price_fn=lambda sym, at=None: s.price, slippage_bps=Decimal(0), allow_closed=True
    )
    live = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: friday)
    assert live.process(s.row, [_buy(s.inst.symbol, 10)]).filled == 1
    deferred = _engine(
        db_session, s, StubRisk(), broker=broker, now_fn=lambda: saturday, defer_when_closed=True
    )
    rep = deferred.process(s.row, [_buy(s.inst.symbol, 4, action="sell")])  # sell 4, deferred
    assert rep.pending == 1
    monday = datetime(2026, 9, 21, 19, 50, tzinfo=UTC)
    flat = _engine(db_session, s, StubRisk(), broker=broker, now_fn=lambda: monday)
    rep = flat.flatten(s.row, now=monday, reason="test")
    assert rep.filled == 1 and rep.cancelled == 0  # pending SELLS are left alone
    assert [r.quantity for r in broker.requests if r.side == "sell"] == [Decimal(6)]
    assert pf.positions_by_symbol(db_session, s.portfolio, s.row.id) == {s.inst.symbol: Decimal(4)}
    assert flat.fill_pending(s.row.key).filled == 1  # the deferred sell closes the rest
    assert pf.positions_by_symbol(db_session, s.portfolio, s.row.id) == {}


# --------------------------------------------------------------- clocks
def test_pinned_clock_moves_only_the_clock(db_session):
    """Verifier m1: `_pinned` (intraday bars, flatten) must not turn a real-clock engine
    into a simulated one — live paper would drop the status=='open' prediction filter
    and stamp Alpaca fills at the bar close instead of the broker's fill time."""
    s = _setup(db_session)
    broker = _broker(s.price)  # wall-clock sim
    real = _engine(db_session, s, StubRisk(), broker=broker)
    assert real._sim_clock is False
    at = NOW - timedelta(hours=1)
    with real._pinned(at):
        assert real.now() == at and real._sim_clock is False
        rep = real.process(s.row, [_buy(s.inst.symbol, 10)], now=at)
    assert real.now() > at and real._sim_clock is False
    order = db_session.get(Order, rep.order_ids[0])
    fill = _fills(db_session, order.id)[0]
    assert order.placed_at == at  # rows are stamped with the pinned clock ...
    assert fill.filled_at >= NOW  # ... but the fill keeps the broker's time
    # a supplied clock or an explicit flag is what makes time simulated
    sim = _engine(db_session, s, StubRisk(), now_fn=lambda: NOW)
    assert sim._sim_clock is True
    with sim._pinned(at):
        assert sim._sim_clock is True and sim.now() == at
    assert sim._sim_clock is True
    assert _engine(db_session, s, StubRisk(), sim_clock=True)._sim_clock is True
    assert (
        _engine(db_session, s, StubRisk(), now_fn=lambda: NOW, sim_clock=False)._sim_clock is False
    )


def test_retrodictions_are_known_from_as_of_under_a_simulated_clock_only(db_session):
    """Verifier M3: `sova retrodict` stamps registered_at at INSERT time, so filtering
    registered_at <= now hid every retrodiction from `sova backtest event_crude`.
    Under a supplied clock a prediction is known from coalesce(as_of, registered_at);
    under the real clock only live predictions count, whatever their horizon."""
    s = _setup(db_session)
    t0 = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)

    def pred(claim, registered_at, horizon_end, mode="live", as_of=None, status="open"):
        row = Prediction(
            claim=f"{claim} {s.nonce}",
            instrument_id=s.inst.id,
            direction="up",
            horizon_end=horizon_end,
            confidence=Decimal("0.70"),
            registered_at=registered_at,
            mode=mode,
            as_of=as_of,
            status=status,
            rationale="test",
        )
        db_session.add(row)
        return row

    retro = pred(
        "retro", NOW, t0 + timedelta(days=5), "retrodiction", t0 - timedelta(days=1), "scored"
    )
    retro_later = pred(
        "retro later", NOW, t0 + timedelta(days=5), "retrodiction", t0 + timedelta(hours=1)
    )
    live = pred("live", t0 - timedelta(days=2), t0 + timedelta(days=5))
    live_later = pred("live later", t0 + timedelta(hours=1), t0 + timedelta(days=5))
    db_session.flush()
    sim = _engine(db_session, s, StubRisk(), now_fn=lambda: t0).build_context(s.row)
    seen = sim.predictions(symbol=s.inst.symbol)
    assert {p.id for p in seen} == {retro.id, live.id}
    assert [p.id for p in seen] == [
        retro.id,
        live.id,
    ]  # newest known first (as_of, then registered)
    assert {p.id for p in sim.predictions(symbol=s.inst.symbol, min_confidence=0.8)} == set()
    assert retro_later.id not in {p.id for p in seen} and live_later.id not in {p.id for p in seen}

    # real clock: a retrodiction whose horizon is still running is hidden from live paper
    retro_live = pred(
        "retro live horizon", NOW - timedelta(hours=1), NOW + timedelta(days=3),
        "retrodiction", NOW - timedelta(days=2),
    )  # fmt: skip
    live_now = pred("live now", NOW - timedelta(hours=1), NOW + timedelta(days=3))
    db_session.flush()
    wall = _engine(db_session, s, StubRisk()).build_context(s.row)
    ids = {p.id for p in wall.predictions(symbol=s.inst.symbol)}
    assert live_now.id in ids and retro_live.id not in ids
    with_pin = _engine(db_session, s, StubRisk())
    with with_pin._pinned(NOW):  # pinning the real clock changes nothing here
        ids = {p.id for p in with_pin.build_context(s.row).predictions(symbol=s.inst.symbol)}
    assert live_now.id in ids and retro_live.id not in ids


def test_deferred_order_fills_at_the_next_session_open_not_the_stale_close(db_session):
    """B60: a decision made after Friday's close can only be executed at Monday's open.
    The old model filled it at Friday's close - the price from before the decision - so
    the weekend gap was credited to the trade. The fill waits until Monday's daily bar is
    stored and is stamped at Monday's open."""
    from sova.models import Bar

    s = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 50)])
    order = db_session.get(Order, rep.order_ids[0])
    assert order.status == "new"

    monday_slot = datetime(2026, 9, 21, 14, 35, tzinfo=UTC)  # market open, bar not stored
    early = _engine(db_session, s, StubRisk(), now_fn=lambda: monday_slot)
    waiting = early.fill_pending(next_open=True)
    assert waiting.order_ids == [] and waiting.pending == 1 and order.status == "new"
    assert _audit_count(db_session, order.id, "order.deferred") == 1  # no new audit noise

    # Monday's bar arrives after the close: gap up from 100 to 104 at the open
    db_session.add(
        Bar(
            instrument_id=s.inst.id,
            ts=datetime(2026, 9, 21, 4, 0, tzinfo=UTC),
            timeframe="1d",
            open=Decimal("104"),
            high=Decimal("106"),
            low=Decimal("103"),
            close=Decimal("105"),
        )
    )
    db_session.flush()
    after_bars = datetime(2026, 9, 21, 21, 20, tzinfo=UTC)  # market closed again
    late = _engine(db_session, s, StubRisk(), now_fn=lambda: after_bars)
    done = late.fill_pending(next_open=True)
    assert done.order_ids == [order.id] and done.filled == 1 and order.status == "filled"
    fill = db_session.execute(select(Fill).where(Fill.order_id == order.id)).scalar_one()
    assert fill.price == Decimal("104")  # Monday's open, not Friday's close or Monday's close
    assert fill.filled_at == datetime(2026, 9, 21, 13, 30, tzinfo=UTC)  # 09:30 ET
    # the old model is still available and fills at the latest stored close
    s2 = _setup(db_session, as_of=SATURDAY)
    e2 = _engine(db_session, s2, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    o2 = db_session.get(Order, e2.process(s2.row, [_buy(s2.inst.symbol, 10)]).order_ids[0])
    monday_open = datetime(2026, 9, 21, 14, 0, tzinfo=UTC)
    old = _engine(db_session, s2, StubRisk(), now_fn=lambda: monday_open)
    assert old.fill_pending().filled == 1 and o2.status == "filled"


def _bar(session, inst, ts, o, c=None, volume=1000, flat=False):
    from sova.models import Bar

    c = o if c is None else c
    hi, lo = (o, o) if flat else (max(o, c) + 1, min(o, c) - 1)
    session.add(
        Bar(
            instrument_id=inst.id,
            ts=ts,
            timeframe="1d",
            open=Decimal(str(o)),
            high=Decimal(str(hi)),
            low=Decimal(str(lo)),
            close=Decimal(str(c)),
            volume=Decimal(volume),
        )
    )


def test_next_open_skips_a_vendor_placeholder_on_an_nse_holiday(db_session):
    """yfinance stores a flat zero-volume bar on some NSE holidays. Mapped by its close
    time it looked like the NEXT day's bar and the pre-holiday close was returned as that
    session's open (found by review, RELIANCE.NS around the 2026-09-14 holiday). The
    session is the local date of the bar's own stamp; a day without a session is skipped."""
    from types import SimpleNamespace

    s = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY)
    assert not mcal.is_open("NSE", datetime(2026, 9, 14, 5, 0, tzinfo=UTC))  # the holiday
    order = SimpleNamespace(placed_at=datetime(2026, 9, 11, 21, 30, tzinfo=UTC))
    # NSE daily bars are stamped 18:30 UTC the day before (00:00 IST of the session)
    _bar(db_session, s.inst, datetime(2026, 9, 10, 18, 30, tzinfo=UTC), 1250, 1257.5)  # Fri
    _bar(db_session, s.inst, datetime(2026, 9, 13, 18, 30, tzinfo=UTC), 1257.5, flat=True, volume=0)
    _bar(db_session, s.inst, datetime(2026, 9, 14, 18, 30, tzinfo=UTC), 1252.5, 1260)  # Tue
    db_session.flush()
    after = datetime(2026, 9, 15, 10, 19, tzinfo=UTC)
    px, opened = engine.next_open_reference(order, s.inst, "NSE", after)
    assert px == Decimal("1252.5") and opened == datetime(2026, 9, 15, 3, 45, tzinfo=UTC)
    # on the holiday itself nothing is known yet
    assert engine.next_open_reference(order, s.inst, "NSE", after - timedelta(days=1)) is None


def test_next_open_skips_an_unusable_open_and_leaves_futures_on_the_old_path(db_session):
    from types import SimpleNamespace

    from sova.execution.engine import NEXT_OPEN_MARKETS

    s = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY)
    order = SimpleNamespace(placed_at=SATURDAY)
    _bar(db_session, s.inst, datetime(2026, 9, 21, 4, 0, tzinfo=UTC), 100, flat=True, volume=0)
    _bar(db_session, s.inst, datetime(2026, 9, 22, 4, 0, tzinfo=UTC), 103, 104)
    db_session.flush()
    late = datetime(2026, 9, 22, 21, 20, tzinfo=UTC)
    px, opened = engine.next_open_reference(order, s.inst, "US", late)
    assert px == Decimal("103") and opened == datetime(2026, 9, 22, 13, 30, tzinfo=UTC)
    assert "CME_ENERGY" not in NEXT_OPEN_MARKETS and "CRYPTO" not in NEXT_OPEN_MARKETS


def test_a_gap_at_the_open_cannot_spend_the_owners_reserve(db_session):
    """A buy sized to the cash limit at 100 would cost more at an open of 110. It is
    trimmed to what fits above the reserve (audited); a deferred sell fills in full."""
    s = _setup(db_session, as_of=SATURDAY, config={"bucket_pct": 100})
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    rep = engine.process(s.row, [_buy(s.inst.symbol, 100)])  # the whole bucket
    order = db_session.get(Order, rep.order_ids[0])
    sized = Decimal(order.quantity)
    _bar(db_session, s.inst, datetime(2026, 9, 21, 4, 0, tzinfo=UTC), 110, 111)
    db_session.flush()
    late = datetime(2026, 9, 21, 21, 20, tzinfo=UTC)
    eng = _engine(db_session, s, StubRisk(), now_fn=lambda: late)
    done = eng.fill_pending(next_open=True)
    assert done.filled == 1 and Decimal(order.quantity) < sized
    assert "order.trimmed" in _audit_actions(db_session, order.id)
    cash = pf.cash(db_session, s.portfolio, late)
    assert cash >= Decimal(s.portfolio.reserved_capital)
    # the exit, decided after Monday's close, fills at Tuesday's open in full
    close_rep = _engine(
        db_session, s, StubRisk(), now_fn=lambda: late, defer_when_closed=True
    ).process(s.row, [_buy(s.inst.symbol, action="close")])
    sell = db_session.get(Order, close_rep.order_ids[0])
    assert sell.side == "sell" and sell.status == "new"
    _bar(db_session, s.inst, datetime(2026, 9, 22, 4, 0, tzinfo=UTC), 108, 109)
    db_session.flush()
    tue = datetime(2026, 9, 22, 21, 20, tzinfo=UTC)
    out = _engine(db_session, s, StubRisk(), now_fn=lambda: tue).fill_pending(next_open=True)
    assert out.filled == 1 and sell.status == "filled"
    fill = db_session.execute(select(Fill).where(Fill.order_id == sell.id)).scalar_one()
    assert fill.price == Decimal("108") and not pf.positions_by_symbol(
        db_session, s.portfolio, s.row.id
    )


def test_owner_allocation_change_keeps_limits_and_replaces_the_base(db_session):
    from sova.cli import set_owner_allocation

    s = _setup(db_session)
    first = Allocation(
        portfolio_id=s.portfolio.id,
        strategy_id=s.row.id,
        target_pct=Decimal("10"),
        min_pct=Decimal("0"),
        max_pct=Decimal("20"),
        loss_limit_pct=Decimal("15"),
        is_user_reserved=True,
        set_by_kind="user",
        set_by_id="owner",
    )
    db_session.add(first)
    db_session.flush()
    before, alloc = set_owner_allocation(db_session, s.portfolio, s.row, 5)
    assert (
        Decimal(before) == 10
        and alloc.target_pct == Decimal("5")
        and alloc.max_pct == Decimal("10")
    )
    assert alloc.loss_limit_pct == Decimal("15") and alloc.is_user_reserved is True
    assert first.effective_to is not None and alloc.set_by_kind == "user"
    assert "allocation.changed" in _audit_actions(db_session, alloc.id)
    with pytest.raises(ValueError):
        set_owner_allocation(db_session, s.portfolio, s.row, 140)
