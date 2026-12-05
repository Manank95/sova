"""A split must leave the bars and the paper ledger on one share basis (B65, lessons/0025):
TECHM.NS split 2-for-1 on 2026-11-30, the held 31 shares stayed 31 and were valued at half."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from sova.execution import corporate_actions as ca
from sova.execution import portfolio as pf
from sova.models import Bar, Decision, Instrument, Order
from tests.conftest import requires_db
from tests.test_ledger_consistency import NOW, TODAY0, _nonce, _trade, _world

pytestmark = requires_db
D = Decimal


def _order(session, p, s, inst, qty, placed_at):
    decision = Decision(
        portfolio_id=p.id,
        instrument_id=inst.id,
        decided_by_kind="system",
        decided_by_id="test",
        action="buy",
        quantity=D(qty),
        notional=D(qty) * 900,
        reason="split fixture",
        status="approved",
    )
    session.add(decision)
    session.flush()
    order = Order(
        decision_id=decision.id,
        portfolio_id=p.id,
        strategy_id=s.id,
        instrument_id=inst.id,
        side="buy",
        quantity=D(qty),
        status="new",
        placed_at=placed_at,
    )
    session.add(order)
    session.flush()
    return order


def test_split_rescales_bars_lots_position_and_pending_orders_once(db_session):
    nonce = _nonce()
    p, s = _world(db_session, nonce)
    inst = Instrument(symbol=f"ZS{nonce}", exchange=f"T{nonce}", asset_class="equity")
    db_session.add(inst)
    db_session.flush()
    ex_date = (TODAY0 - timedelta(days=2)).date()
    # the refresh rewrote the last 4 days at the new scale; older bars are still pre-split
    for k in range(9):
        c = D("900") if k < 4 else D("1800")
        db_session.add(
            Bar(
                instrument_id=inst.id,
                ts=TODAY0 - timedelta(days=k),
                timeframe="1d",
                open=c,
                high=c,
                low=c,
                close=c,
                volume=D(1000),
                source="test",
            )
        )
    _trade(db_session, p, s, inst, "buy", "31", "1801.20", at=NOW - timedelta(days=5))
    before = _order(db_session, p, s, inst, "10", NOW - timedelta(days=4))
    after = _order(db_session, p, s, inst, "31", NOW - timedelta(hours=2))

    def fetch(symbol):
        return [(ex_date, D(2))] if symbol == inst.symbol else []

    out = ca.sync(db_session, fetch=fetch, now=NOW)
    db_session.flush()
    db_session.expire_all()

    assert [a["symbol"] for a in out["applied"]] == [inst.symbol]
    lot = pf.open_lots(db_session, p, s.id, inst)[0]
    assert (lot.quantity_remaining, lot.cost_basis_per_unit) == (D(62), D("900.6"))
    pos = pf.get_position(db_session, p.id, s.id, inst.id)
    assert (pos.quantity, pos.avg_cost) == (D(62), D("900.6"))
    closes = db_session.execute(select(Bar.close).where(Bar.instrument_id == inst.id)).scalars()
    assert set(closes) == {D(900)}
    assert (before.status, before.quantity) == ("new", D(20))
    assert after.status == "cancelled"
    assert ca.sync(db_session, fetch=fetch, now=NOW)["applied"] == []
