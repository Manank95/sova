"""Full audit-chain integration test against live Postgres:
event -> prediction -> signal -> decision -> order -> fill -> lot -> position,
plus the DB-level audit guarantees (append-only, prediction pre-registration).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from sova.models import (
    Agent,
    AuditLog,
    Decision,
    Edge,
    Entity,
    Event,
    EventEntity,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Position,
    Prediction,
    PredictionEvidence,
    Signal,
    Skill,
    SkillVersion,
    Strategy,
    User,
)
from sova.providers.base import LiveTradingLockedError
from sova.risk.engine import ProposedTrade, RiskEngine
from sova.services import audit
from tests.conftest import requires_db

pytestmark = requires_db

NOW = datetime.now(UTC)


def _build_chain(session):
    """Insert one complete traceable chain and return the key objects."""
    user = User(email="owner@example.com", display_name="Owner", role="owner")
    session.add(user)
    session.flush()

    portfolio = Portfolio(
        owner_id=user.id,
        name="Paper Main",
        mode="paper",
        initial_capital=Decimal("100000"),
    )
    entity = Entity(kind="commodity", name="Crude Oil (WTI)")
    session.add_all([portfolio, entity])
    session.flush()

    event = Event(
        title="Strait shipping disruption",
        event_type="geopolitics.conflict",
        occurred_at=NOW,
        geo={"country": "IR"},
        importance=Decimal("0.9"),
        created_by_kind="agent",
        created_by_id="research.geopolitics",
    )
    session.add(event)
    session.flush()
    session.add(EventEntity(event_id=event.id, entity_id=entity.id, role="subject"))
    session.add(
        Edge(
            src_type="event",
            src_id=event.id,
            dst_type="entity",
            dst_id=entity.id,
            relation="affects",
            weight=Decimal("0.8"),
            rationale="supply-route risk raises crude prices",
            created_by_kind="agent",
        )
    )

    agent = Agent(key="research.geopolitics", name="Geopolitics analyst", kind="research")
    strategy = Strategy(
        key="event.crude",
        name="Event-driven crude",
        family="ai",
        markets=["commodities"],
        status="paper",
    )
    session.add_all([agent, strategy])
    session.flush()

    skill = Skill(key="event.crude.playbook", name="Crude event playbook", strategy_id=strategy.id)
    session.add(skill)
    session.flush()
    skill_v1 = SkillVersion(
        skill_id=skill.id, version=1, content="# v1 playbook", status="active", promoted_at=NOW
    )
    session.add(skill_v1)

    instrument = Instrument(
        symbol="ZZUSO", exchange="TEST", asset_class="etf", currency="USD", entity_id=entity.id
    )
    session.add(instrument)
    session.flush()

    prediction = Prediction(
        agent_id=agent.id,
        strategy_id=strategy.id,
        skill_version_id=skill_v1.id,
        claim="WTI-tracking ETF rises on supply disruption",
        instrument_id=instrument.id,
        market="commodities",
        direction="up",
        magnitude_min_pct=Decimal("2"),
        magnitude_max_pct=Decimal("8"),
        horizon_end=NOW + timedelta(days=7),
        confidence=Decimal("0.7"),
        rationale="historical analog: 2019 tanker incidents",
    )
    session.add(prediction)
    session.flush()
    session.add(PredictionEvidence(prediction_id=prediction.id, event_id=event.id))

    signal = Signal(
        strategy_id=strategy.id,
        skill_version_id=skill_v1.id,
        prediction_id=prediction.id,
        instrument_id=instrument.id,
        action="buy",
        strength=Decimal("0.7"),
        horizon="days",
    )
    session.add(signal)
    session.flush()

    decision = Decision(
        portfolio_id=portfolio.id,
        signal_id=signal.id,
        instrument_id=instrument.id,
        decided_by_kind="agent",
        decided_by_id="event.crude",
        action="buy",
        notional=Decimal("5000"),
        reason="high-confidence supply-shock prediction within allocation",
        risk_checks=[{"check": "max_position_pct", "passed": True, "detail": "5%"}],
        status="approved",
        resolved_at=NOW,
    )
    session.add(decision)
    session.flush()

    order = Order(
        decision_id=decision.id,
        portfolio_id=portfolio.id,
        instrument_id=instrument.id,
        side="buy",
        quantity=Decimal("60"),
        mode="paper",
        broker="sim",
        status="filled",
    )
    session.add(order)
    session.flush()

    fill = Fill(order_id=order.id, quantity=Decimal("60"), price=Decimal("82.50"), fee=Decimal("0"))
    session.add(fill)
    session.flush()

    lot = Lot(
        portfolio_id=portfolio.id,
        instrument_id=instrument.id,
        open_fill_id=fill.id,
        quantity=Decimal("60"),
        quantity_remaining=Decimal("60"),
        cost_basis_per_unit=Decimal("82.50"),
        opened_at=NOW,
    )
    position = Position(
        portfolio_id=portfolio.id,
        instrument_id=instrument.id,
        quantity=Decimal("60"),
        avg_cost=Decimal("82.50"),
    )
    session.add_all([lot, position])

    audit.record(
        session,
        actor_kind="agent",
        actor_id="event.crude",
        action="order.filled",
        object_type="order",
        object_id=str(order.id),
    )
    session.flush()

    return {
        "event": event,
        "prediction": prediction,
        "fill": fill,
        "order": order,
        "portfolio": portfolio,
    }


def test_full_chain_is_traceable(db_session):
    chain = _build_chain(db_session)

    # Walk backwards: fill -> order -> decision -> signal -> prediction -> event
    fill = db_session.get(Fill, chain["fill"].id)
    order = db_session.get(Order, fill.order_id)
    decision = db_session.get(Decision, order.decision_id)
    signal = db_session.get(Signal, decision.signal_id)
    prediction = db_session.get(Prediction, signal.prediction_id)
    evidence = db_session.execute(
        select(PredictionEvidence).where(PredictionEvidence.prediction_id == prediction.id)
    ).scalar_one()
    assert evidence.event_id == chain["event"].id
    assert decision.reason  # every portfolio change records its reason


def test_fills_are_append_only(db_session):
    chain = _build_chain(db_session)
    with pytest.raises(DBAPIError, match="append-only"):
        with db_session.begin_nested():
            db_session.execute(
                update(Fill).where(Fill.id == chain["fill"].id).values(price=Decimal("1.00"))
            )


def test_audit_log_is_append_only(db_session):
    _build_chain(db_session)
    entry_id = db_session.execute(select(AuditLog.id).limit(1)).scalar_one()
    with pytest.raises(DBAPIError, match="append-only"):
        with db_session.begin_nested():
            db_session.execute(
                update(AuditLog).where(AuditLog.id == entry_id).values(action="tampered")
            )


def test_prediction_preregistration_is_immutable(db_session):
    chain = _build_chain(db_session)
    with pytest.raises(DBAPIError, match="immutable"):
        with db_session.begin_nested():
            db_session.execute(
                update(Prediction)
                .where(Prediction.id == chain["prediction"].id)
                .values(confidence=Decimal("0.99"))
            )
    # Rationale and attribution can't be retroactively rewritten either:
    with pytest.raises(DBAPIError, match="immutable"):
        with db_session.begin_nested():
            db_session.execute(
                update(Prediction)
                .where(Prediction.id == chain["prediction"].id)
                .values(rationale="polished after the fact")
            )
    with pytest.raises(DBAPIError, match="immutable"):
        with db_session.begin_nested():
            db_session.execute(
                update(Prediction)
                .where(Prediction.id == chain["prediction"].id)
                .values(agent_id=None)
            )
    # ...but outcome scoring IS allowed:
    db_session.execute(
        update(Prediction)
        .where(Prediction.id == chain["prediction"].id)
        .values(status="scored", brier=Decimal("0.09"))
    )


def test_prediction_evidence_is_append_only(db_session):
    chain = _build_chain(db_session)
    with pytest.raises(DBAPIError, match="append-only"):
        with db_session.begin_nested():
            db_session.execute(
                delete(PredictionEvidence).where(
                    PredictionEvidence.prediction_id == chain["prediction"].id
                )
            )


def test_db_rejects_live_orders(db_session):
    chain = _build_chain(db_session)
    with pytest.raises(IntegrityError, match="paper_only"):
        with db_session.begin_nested():
            db_session.add(
                Order(
                    decision_id=chain["order"].decision_id,
                    portfolio_id=chain["portfolio"].id,
                    instrument_id=chain["order"].instrument_id,
                    side="buy",
                    quantity=Decimal("1"),
                    mode="live",
                )
            )
            db_session.flush()


def _recent_session_bars(session, instrument, n=25, close="100"):
    """1d bars (with volume) for the last n completed US sessions, stamped at session
    start like the vendors do, so liquidity/stale_data checks see real-looking data
    regardless of the weekday the suite runs on (lessons/0008)."""
    from sova.knowledge import calendar as mcal
    from sova.models import Bar

    today = NOW.date()
    sessions = [
        d
        for d in mcal.sessions_between("US", today - timedelta(days=60), today)
        if mcal.next_close("US", datetime.combine(d, datetime.min.time(), tzinfo=UTC)) <= NOW
    ][-n:]
    px = Decimal(close)
    for d in sessions:
        session.add(
            Bar(
                instrument_id=instrument.id,
                ts=datetime.combine(d, datetime.min.time(), tzinfo=UTC) + timedelta(hours=4),
                timeframe="1d",
                open=px,
                high=px * Decimal("1.01"),
                low=px * Decimal("0.99"),
                close=px,
                volume=Decimal("5000000"),
                source="test",
            )
        )
    session.flush()


def test_risk_engine_checks(db_session):
    chain = _build_chain(db_session)
    instrument = db_session.get(Instrument, chain["order"].instrument_id)
    _recent_session_bars(db_session, instrument)
    engine = RiskEngine(db_session)

    # owner/manual proposal (no strategy): the P3 checks that need data (liquidity,
    # stale_data, exposure) run against the test instrument's own bars
    ok, results = engine.approves(
        ProposedTrade(
            portfolio_id=chain["portfolio"].id,
            symbol=instrument.symbol,
            side="buy",
            notional=Decimal("5000"),  # 5% of 100k, under the 10% default
            instrument_id=instrument.id,
        )
    )
    assert ok, [r for r in results if not r.passed]

    too_big, results = engine.approves(
        ProposedTrade(
            portfolio_id=chain["portfolio"].id,
            symbol=instrument.symbol,
            side="buy",
            notional=Decimal("20000"),  # 20% > 10% default limit
            instrument_id=instrument.id,
        )
    )
    assert not too_big
    assert any(r.check == "max_position_pct" and not r.passed for r in results)

    with pytest.raises(LiveTradingLockedError):
        engine.evaluate(
            ProposedTrade(
                portfolio_id=chain["portfolio"].id,
                symbol="USO",
                side="buy",
                notional=Decimal("1"),
                mode="live",
            )
        )
