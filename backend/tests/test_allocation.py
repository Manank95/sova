"""Allocator (design §5 layers 1-4, 7; §9 arithmetic "No"): bounds/clamp/renormalise,
reserve protection, tilt from realized metrics only, dry-run vs apply, rejection logging."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from sova.models import (
    Allocation,
    AuditLog,
    Bar,
    Decision,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Position,
    Prediction,
    Strategy,
    User,
)
from sova.risk.allocation import Allocator
from tests.conftest import requires_db

pytestmark = requires_db

NOW = datetime.now(UTC).replace(microsecond=0)
D = Decimal


def _nonce() -> str:
    return uuid.uuid4().hex[:8].upper()


def _portfolio(session, nonce, capital="100000", reserve="20000"):
    user = User(email=f"alloc-{nonce}@example.com", display_name=f"Alloc {nonce}", role="owner")
    session.add(user)
    session.flush()
    p = Portfolio(
        owner_id=user.id,
        name=f"alloc-{nonce}",
        mode="paper",
        initial_capital=D(capital),
        reserved_capital=D(reserve),
    )
    session.add(p)
    session.flush()
    return p


def _strategy(session, nonce, tag, status="paper"):
    s = Strategy(
        key=f"test.alloc.{nonce}.{tag}", name=tag, family="quant", markets=["crypto"], status=status
    )
    session.add(s)
    session.flush()
    return s


def _allocation(session, portfolio, strategy, target, lo=None, hi=None, **kw):
    row = Allocation(
        portfolio_id=portfolio.id,
        strategy_id=strategy.id if strategy is not None else None,
        target_pct=D(target),
        min_pct=D(lo) if lo is not None else None,
        max_pct=D(hi) if hi is not None else None,
        set_by_kind=kw.pop("set_by_kind", "user"),
        set_by_id=kw.pop("set_by_id", "owner"),
        effective_from=kw.pop("effective_from", NOW - timedelta(days=30)),
        **kw,
    )
    session.add(row)
    session.flush()
    return row


def _instrument(session, nonce):
    inst = Instrument(
        symbol=f"ZA{nonce}", exchange=f"T{nonce}", asset_class="crypto", currency="USD"
    )
    session.add(inst)
    session.flush()
    c = D("100")
    for k in range(3):
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=NOW.replace(hour=0, minute=0, second=0) - timedelta(days=k),
                timeframe="1d",
                open=c,
                high=c,
                low=c,
                close=c,
                volume=D(1e6),
            )
        )
    session.flush()
    return inst


def _fill(session, portfolio, strategy, inst, side, qty, price, at) -> Fill:
    decision = Decision(
        portfolio_id=portfolio.id,
        instrument_id=inst.id,
        decided_by_kind="system",
        action=side,
        reason="fixture",
        status="executed",
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=portfolio.id,
        strategy_id=strategy.id,
        instrument_id=inst.id,
        side=side,
        quantity=D(qty),
        status="filled",
        placed_at=at,
    )
    session.add(order)
    session.flush()
    fill = Fill(order_id=order.id, quantity=D(qty), price=D(price), filled_at=at)
    session.add(fill)
    session.flush()
    return fill


def _closed_lots(session, portfolio, strategy, inst, pnls, days_ago_start=40):
    """One closed lot (10 units bought at 100, sold at 100 + pnl/10) per pnl, one per
    day, oldest first - with both fills, so the ledger's cash reflects the P&L."""
    for i, pnl in enumerate(pnls):
        closed_at = NOW - timedelta(days=days_ago_start - i)
        opened_at = closed_at - timedelta(hours=6)
        fill = _fill(session, portfolio, strategy, inst, "buy", 10, 100, opened_at)
        _fill(session, portfolio, strategy, inst, "sell", 10, D(100) + D(pnl) / 10, closed_at)
        session.add(
            Lot(
                portfolio_id=portfolio.id,
                strategy_id=strategy.id,
                instrument_id=inst.id,
                open_fill_id=fill.id,
                quantity=D(10),
                quantity_remaining=D(0),
                cost_basis_per_unit=D(100),
                opened_at=opened_at,
                closed_at=closed_at,
                realized_pnl=D(pnl),
            )
        )
    session.flush()


def _scored_predictions(session, strategy, inst, n, brier, hit=True, status="scored", mode="live"):
    for _ in range(n):
        session.add(
            Prediction(
                strategy_id=strategy.id,
                claim=f"fixture {strategy.key}",
                instrument_id=inst.id,
                direction="up",
                horizon_end=NOW - timedelta(days=1),
                confidence=D("0.7"),
                mode=mode,
                status=status,
                outcome={"hit": hit} if status == "scored" else {},
                brier=D(str(brier)) if status == "scored" else None,
            )
        )
    session.flush()


def _rows_for(session, strategy):
    return (
        session.execute(
            select(Allocation)
            .where(Allocation.strategy_id == strategy.id)
            .order_by(Allocation.effective_from)
        )
        .scalars()
        .all()
    )


# ----------------------------------------------------------------- targets
def test_effective_targets_without_metrics_equal_base_and_incubating_is_virtual(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)  # reserve 20% -> budget 80
    a, b, c = (
        _strategy(db_session, n, "a"),
        _strategy(db_session, n, "b"),
        _strategy(db_session, n, "c", "backtest"),
    )
    _allocation(db_session, p, a, "10", "5", "15")
    _allocation(db_session, p, b, "10", "0", "15")
    _allocation(db_session, p, c, "10", "0", "15")
    alloc = Allocator(db_session)
    assert alloc.reserve_pct(p) == D("20") and alloc.budget_pct(p, NOW) == D("80")
    targets = alloc.effective_targets(p, NOW)
    assert targets == {a.id: D("10.000"), b.id: D("10.000"), c.id: D("0")}
    report = {r.strategy_id: r for r in alloc.target_report(p, NOW)}
    assert report[c.id].virtual and report[c.id].effective_pct == D("10.000")
    assert "virtual" in report[c.id].rationale
    assert "no tilt" in report[a.id].rationale and report[a.id].tilt_pts == 0
    assert alloc.bucket_notional(p, a.id, NOW) == D("10000")  # 10% of 100k equity
    assert alloc.bucket_notional(p, c.id, NOW) == 0
    assert alloc.strategy_exposure(p, a.id) == 0


def test_tilt_uses_realized_metrics_only_and_is_clamped(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)
    inst = _instrument(db_session, n)
    a = _strategy(db_session, n, "a")
    _allocation(db_session, p, a, "10", "5", "15")
    alloc = Allocator(db_session)

    # self-reported confidence on OPEN predictions must not move anything
    _scored_predictions(db_session, a, inst, 12, brier=0.0, status="open")
    assert alloc.effective_targets(p, NOW)[a.id] == D("10.000")

    # realized calibration does: Brier 0.09 over 12 scored -> +2, clamped bucket 10 -> 12
    _scored_predictions(db_session, a, inst, 12, brier=0.09)
    row = {r.strategy_id: r for r in alloc.target_report(p, NOW)}[a.id]
    assert row.metrics["scored_predictions"] == 12 and row.tilt_pts == D("2.00")
    assert row.effective_pct == D("12.000") and "Brier 0.090" in row.rationale

    # strong realized hit rate adds +1; total +3 is the ceiling and max_pct clamps to 15
    _closed_lots(db_session, p, a, inst, ["50"] * 12)
    row = {r.strategy_id: r for r in alloc.target_report(p, NOW)}[a.id]
    assert row.tilt_pts == D("3.00") and row.effective_pct == D("13.000")
    row_hi = _allocation(db_session, p, a, "14", "5", "15", effective_from=NOW - timedelta(days=1))
    assert row_hi is not None
    assert alloc.effective_targets(p, NOW)[a.id] == D("15.000")  # 14 + 3 clamped to max 15

    # retrodiction-mode predictions never count (calibration_table mode='live')
    b = _strategy(db_session, n, "b")
    _allocation(db_session, p, b, "10", "5", "15")
    _scored_predictions(db_session, b, inst, 12, brier=0.0, mode="retrodiction")
    assert alloc.effective_targets(p, NOW)[b.id] == D("10.000")


def test_negative_tilt_from_losses_and_drawdown_respects_min_pct(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)
    inst = _instrument(db_session, n)
    a = _strategy(db_session, n, "a")
    _allocation(db_session, p, a, "10", "8", "15")
    _closed_lots(db_session, p, a, inst, ["-100"] * 12)  # hit 0% (-1), drawdown ~12% (-2)
    alloc = Allocator(db_session)
    row = {r.strategy_id: r for r in alloc.target_report(p, NOW)}[a.id]
    # the 1,200 loss is 12.15% of the bucket, which is 10% of CURRENT equity (98,800)
    assert alloc.equity(p, NOW)[0] == D("98800")
    assert row.metrics["hit_rate"] == 0 and round(row.metrics["drawdown_pct"], 2) == 12.15
    assert row.tilt_pts == D("-3.00")
    assert row.effective_pct == D("8.000")  # 10 - 3 = 7 clamped up to min_pct 8


def test_no_bounds_means_no_tilt(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)
    inst = _instrument(db_session, n)
    a = _strategy(db_session, n, "a")
    _allocation(db_session, p, a, "10")  # owner set no min/max
    _scored_predictions(db_session, a, inst, 12, brier=0.05)
    row = Allocator(db_session).target_report(p, NOW)[0]
    assert (
        row.tilt_pts == 0
        and row.effective_pct == D("10.000")
        and "no owner bounds" in row.rationale
    )


def test_renormalise_keeps_sum_within_budget(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)  # budget 80
    a, b = _strategy(db_session, n, "a"), _strategy(db_session, n, "b")
    _allocation(db_session, p, a, "50", "10", "60")
    _allocation(db_session, p, b, "50", "10", "60")
    targets = Allocator(db_session).effective_targets(p, NOW)
    assert targets == {a.id: D("40.000"), b.id: D("40.000")}
    assert sum(targets.values()) <= D("80")
    # owner-reserved no-strategy bucket shrinks the budget further
    _allocation(db_session, p, None, "30", is_user_reserved=True)
    alloc = Allocator(db_session)
    assert alloc.budget_pct(p, NOW) == D("50")
    assert sum(alloc.effective_targets(p, NOW).values()) == D("50")


# --------------------------------------------------------------- rebalance
def test_propose_rebalance_dry_run_then_apply(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)
    inst = _instrument(db_session, n)
    a, c = _strategy(db_session, n, "a"), _strategy(db_session, n, "c", "backtest")
    base = _allocation(db_session, p, a, "10", "5", "15")
    _allocation(db_session, p, c, "10", "0", "15")
    _scored_predictions(db_session, a, inst, 12, brier=0.09)  # -> 12%
    alloc = Allocator(db_session)

    dry = alloc.propose_rebalance(p, NOW)
    assert dry.dry_run and len(dry.proposals) == 1 and not dry.rejected
    prop = dry.proposals[0]
    assert prop.strategy_id == a.id and prop.target_pct == D("12.000")
    assert prop.set_by_kind == "system" and prop.set_by_id == "risk.allocator"
    assert "base 10% +2.00 pts -> 12.000%" in prop.rationale
    assert any("virtual" in note for note in dry.notes)  # incubating strategy stays virtual
    assert len(_rows_for(db_session, a)) == 1 and base.effective_to is None  # nothing written

    applied = alloc.propose_rebalance(p, NOW, dry_run=False)
    assert not applied.dry_run and len(applied.proposals) == 1
    rows = _rows_for(db_session, a)
    assert len(rows) == 2
    assert rows[0].id == base.id and rows[0].effective_to == NOW
    new = rows[1]
    assert new.set_by_kind == "system" and new.set_by_id == "risk.allocator"
    assert new.target_pct == D("12.000") and new.effective_from == NOW
    assert new.min_pct == D("5") and new.max_pct == D("15") and new.rationale
    assert len(_rows_for(db_session, c)) == 1  # virtual strategy untouched
    entry = db_session.execute(
        select(AuditLog).where(
            AuditLog.action == "allocation.rebalanced", AuditLog.object_id == str(new.id)
        )
    ).scalar_one()
    assert entry.actor_id == "risk.allocator" and entry.after["target_pct"] == "12.000"

    # the tilt does not compound: base stays the owner's 10, effective stays 12
    later = NOW + timedelta(seconds=1)
    report = {r.strategy_id: r for r in alloc.target_report(p, later)}[a.id]
    assert report.base_pct == D("10") and report.current_pct == D("12.000")
    assert report.effective_pct == D("12.000")
    again = alloc.propose_rebalance(p, later, dry_run=False)
    assert not again.proposals and again.unchanged == [a.id]


def test_rejections_are_logged_and_never_written(db_session):
    n = _nonce()
    p = _portfolio(db_session, n)  # budget 80
    a, b = _strategy(db_session, n, "a"), _strategy(db_session, n, "b")
    c = _strategy(db_session, n, "c", "backtest")
    r = _strategy(db_session, n, "r")
    _allocation(db_session, p, a, "10", "5", "15")
    _allocation(db_session, p, b, "10", "0", "15")
    _allocation(db_session, p, c, "10", "0", "15")
    _allocation(db_session, p, r, "10", "0", "20", is_user_reserved=True)
    alloc = Allocator(db_session)

    def rejected_reasons(targets):
        rep = alloc.apply_targets(p, targets, NOW, dry_run=False)
        assert not rep.proposals
        return [x["reason"] for x in rep.rejected]

    assert any("above owner max_pct 15" in x for x in rejected_reasons({a.id: D("20")}))
    assert any("below owner min_pct 5" in x for x in rejected_reasons({a.id: D("3")}))
    assert any("virtual" in x for x in rejected_reasons({c.id: D("12")}))
    assert any("owner-reserved" in x for x in rejected_reasons({r.id: D("15")}))
    assert any("no allocation row" in x for x in rejected_reasons({uuid.uuid4(): D("5")}))

    # over budget: a=15 + b=15 fine (30 <= 80), but with reserve raised to 90% budget is 10
    p.reserved_capital = D("90000")
    db_session.flush()
    reasons = rejected_reasons({a.id: D("15"), b.id: D("15")})
    assert len(reasons) == 2 and all("exceed budget 10" in x for x in reasons)

    for s in (a, b, c, r):
        assert len(_rows_for(db_session, s)) == 1  # nothing written
    logged = (
        db_session.execute(
            select(AuditLog).where(
                AuditLog.action == "allocation.rejected",
                AuditLog.context["portfolio_id"].astext == str(p.id),
            )
        )
        .scalars()
        .all()
    )
    assert len(logged) == 7 and all(e.actor_id == "risk.allocator" for e in logged)


def _buy_and_hold(session, p, strategy, inst, qty, price, at=None):
    """Buy fill -> lot -> position, the way the execution engine books it."""
    at = at or NOW - timedelta(hours=1)
    fill = _fill(session, p, strategy, inst, "buy", qty, price, at)
    session.add(
        Lot(
            portfolio_id=p.id,
            strategy_id=strategy.id,
            instrument_id=inst.id,
            open_fill_id=fill.id,
            quantity=D(qty),
            quantity_remaining=D(qty),
            cost_basis_per_unit=D(price),
            opened_at=at,
        )
    )
    session.add(
        Position(
            portfolio_id=p.id,
            strategy_id=strategy.id,
            instrument_id=inst.id,
            quantity=D(qty),
            avg_cost=D(price),
        )
    )
    session.flush()


def test_bucket_and_exposure_use_own_ledger(db_session):
    """Sizing comes from initial_capital + fills + positions + bars, never a broker account."""
    n = _nonce()
    p = _portfolio(db_session, n)
    inst = _instrument(db_session, n)
    a = _strategy(db_session, n, "a")
    _allocation(db_session, p, a, "10", "5", "15")
    # buy 50 @ 100 (cash 100k -> 95k), marked at 100 -> equity 100k; exposure 5k
    _buy_and_hold(db_session, p, a, inst, 50, 100)
    alloc = Allocator(db_session)
    equity, _ = alloc.equity(p)
    assert equity == D("100000")
    bucket = alloc.bucket(p, a.id, NOW)
    assert bucket.notional == D("10000") and bucket.pct == D("10.000")
    assert alloc.strategy_exposure(p, a.id) == D("5000")


def test_budget_and_buckets_scale_with_current_equity(db_session):
    """Reserve % and buckets use the SAME base (current equity), so after a loss
    sum(buckets) <= equity - reserved_capital (m17); with initial_capital as the reserve
    base the buckets would have overshot by 2,000."""
    n = _nonce()
    p = _portfolio(db_session, n)  # 100k, reserve 20k
    inst = _instrument(db_session, n)  # marked 100
    a, b = _strategy(db_session, n, "a"), _strategy(db_session, n, "b")
    _allocation(db_session, p, a, "50", "10", "60")
    _allocation(db_session, p, b, "50", "10", "60")
    alloc = Allocator(db_session)
    _buy_and_hold(db_session, p, a, inst, 100, 200)  # paid 20k for what marks at 10k
    equity, _ = alloc.equity(p, NOW)
    assert equity == D("90000")
    reserve = D(p.reserved_capital)
    assert (
        alloc.reserve_pct(p, now=NOW) > D("20")
        and alloc.reserve_pct(p, equity) == D("20000") / D("90000") * 100
    )
    budget = alloc.budget_pct(p, NOW)
    assert budget == D("77.777")  # rounded DOWN from 77.7777...
    targets = alloc.effective_targets(p, NOW)
    assert sum(targets.values()) <= budget
    buckets = {sid: alloc.bucket(p, sid, NOW) for sid in (a.id, b.id)}
    total = sum(bk.notional for bk in buckets.values())
    assert all(bk.equity == equity for bk in buckets.values())
    assert equity - reserve - D("5") <= total <= equity - reserve
    # with no loss the historical numbers hold (reserve 20% of 100k, budget 80)
    p2 = _portfolio(db_session, n + "B")
    assert alloc.reserve_pct(p2) == D("20") and alloc.budget_pct(p2, NOW) == D("80")
    # unvaluable portfolio (no FX bar for a held name) -> nothing deployable, fail closed
    ccy = f"Q{n[:5]}"
    foreign = Instrument(symbol=f"ZF{n}", exchange=f"T{n}", asset_class="equity", currency=ccy)
    db_session.add(foreign)
    db_session.flush()
    _buy_and_hold(db_session, p, a, foreign, 1, 100)
    eq, note = alloc.equity(p, NOW)
    assert eq is None and "no FX bar" in note
    assert alloc.reserve_pct(p, now=NOW) == D("100") and alloc.budget_pct(p, NOW) == 0
    bucket = alloc.bucket(p, a.id, NOW)
    assert bucket.notional == 0 and bucket.equity is None and "equity unknown" in bucket.note
