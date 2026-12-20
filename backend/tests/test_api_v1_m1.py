"""`/api/v1` (P5 M1): the fund views, the audit chain, search and the fund controls.

HTTP tests only read (or fail before anything is written). Everything that writes runs at
the function level on the rolled-back `db_session`, against a portfolio, an instrument and
a strategy the test makes for itself (`tests.test_execution._setup`), so the dev database
shared with the live worker is never changed and no live row is locked (lessons/0008)."""

import uuid
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select

from sova import cli
from sova.api.main import app
from sova.api.v1 import access, audit_chain, controls, history, rows, search, strategies, users
from sova.api.v1 import portfolio as views
from sova.api.v1.schemas import (
    AccessPatch,
    BoundsBody,
    BoundsValues,
    ReasonBody,
    RiskLimitBody,
    TargetBody,
    UserCreate,
)
from sova.config import get_settings
from sova.execution import portfolio as ledger
from sova.execution.strategy import SignalSpec
from sova.ingestion.marketdata.service import upsert_bars
from sova.models import (
    Allocation,
    AuditLog,
    Event,
    IdempotencyKey,
    Instrument,
    Order,
    Prediction,
    PredictionEvidence,
    RiskLimit,
)
from sova.providers.base import BarData
from sova.risk.engine import DEFAULTS, RiskEngine
from tests.conftest import requires_db
from tests.test_execution import SATURDAY, StubRisk, _buy, _engine, _setup

pytestmark = requires_db
client = TestClient(app)
FRIDAY = datetime(2026, 9, 18, 15, 0, tzinfo=UTC)  # inside the US session before SATURDAY


def _owner_of(session, portfolio):
    """The admin principal, reading the test's own portfolio instead of the live book."""
    owner = access.resolve(session, None)
    return access.Principal(**{**owner.__dict__, "portfolio_ids": (portfolio.id,)})


def _family(session, portfolio, sections, hide_amounts=True):
    owner = access.resolve(session, None)
    created = users.create_user(
        session,
        owner,
        UserCreate(
            email=f"fam-{uuid.uuid4().hex[:8]}@example.test", display_name="Fam", reason="test"
        ),
    )
    users.update_access(
        session,
        owner,
        created.detail,
        AccessPatch(sections=list(sections), hide_amounts=hide_amounts, reason="grant"),
    )
    family = access.resolve(session, created.detail)
    return access.Principal(**{**family.__dict__, "portfolio_ids": (portfolio.id,)})


def _book(session, **kw):
    """A private portfolio holding 10 units bought on FRIDAY (clock pinned to SATURDAY)."""
    s = _setup(session, as_of=SATURDAY, **kw)
    engine = _engine(session, s, StubRisk(), now_fn=lambda: FRIDAY)
    report = engine.process(s.row, [_buy(s.inst.symbol, 10)])
    assert report.filled == 1
    s.report = report
    return s


def _key() -> str:
    return f"test-{uuid.uuid4().hex}"


def _status(exc) -> int:
    return exc.value.status_code


# ------------------------------------------------------------------------ HTTP reads
def test_fund_reads_answer_over_http_and_refuse_bad_input():
    for path in (
        "/api/v1/portfolio/summary",
        "/api/v1/portfolio/equity?range=1m",
        "/api/v1/portfolio/positions?group=market",
        "/api/v1/portfolio/exposure?by=currency",
        "/api/v1/portfolio/exposure?by=theme",
        "/api/v1/portfolio/orders?limit=3",
        "/api/v1/portfolio/fills?limit=3",
        "/api/v1/portfolio/lots?status=open&limit=3",
        "/api/v1/portfolio/allocations",
        "/api/v1/portfolio/allocations/history",
        "/api/v1/portfolio/treemap",
        "/api/v1/risk-limits",
        "/api/v1/search?q=spy",
    ):
        assert client.get(path).status_code == 200, path
    board = client.get("/api/v1/strategies").json()
    for row in board:
        assert {"day_pnl", "sparkline", "next_run"} <= set(row)
        detail = client.get(f"/api/v1/strategies/{row['key']}")
        assert detail.status_code == 200, row["key"]
        assert detail.json()["controls"] is not None  # the owner sees what they may do
    assert client.get("/api/v1/portfolio/equity?range=5y").status_code == 422
    assert client.get("/api/v1/portfolio/positions?group=colour").status_code == 422
    assert client.get("/api/v1/portfolio/fills?cursor=nonsense").status_code == 400
    assert client.get("/api/v1/strategies/no_such_strategy").status_code == 404
    assert client.get("/api/v1/instruments/NO-SUCH-SYMBOL-ZZ").status_code == 404
    assert client.get("/api/v1/audit-chain/order/not-a-uuid").status_code == 400
    assert client.get(f"/api/v1/audit-chain/widget/{uuid.uuid4()}").status_code == 400
    assert client.get(f"/api/v1/audit-chain/fill/{uuid.uuid4()}").status_code == 404
    # Path traversal: the key must be a strategies row before any file is looked at.
    for key in ("..%2F..%2FCLAUDE", "..%2F..%2F..%2Fetc%2Fpasswd", "%2e%2e", "intake%2FREADME"):
        assert client.get(f"/api/v1/strategies/{key}/spec").status_code == 404, key


def test_mutations_fail_before_writing_anything_over_http():
    """Each of these is refused before the handler changes a row."""
    body = {"reason": "a test that must not write"}
    path = "/api/v1/strategies/no_such_strategy/pause"
    assert client.post(path, json=body).status_code == 400  # no Idempotency-Key
    headers = {"Idempotency-Key": _key()}
    assert client.post(path, json={}, headers=headers).status_code == 422  # no reason
    assert client.post(path, json={"reason": "  "}, headers=headers).status_code == 422
    assert client.post(path, json=body, headers={"Idempotency-Key": "short"}).status_code == 400
    assert client.post(path, json=body, headers=headers).status_code == 404  # unknown strategy
    preview = {**headers, "X-Sova-View-As": str(uuid.uuid4())}
    assert client.post(path, json=body, headers=preview).status_code == 404  # no such user
    for method, url in (
        ("post", "/api/v1/strategies/x/promote"),
        ("post", "/api/v1/orders"),
        ("post", "/api/v1/portfolio/orders"),
        ("put", "/api/v1/portfolio/reserve"),
    ):
        assert getattr(client, method)(url, json=body, headers=headers).status_code in (404, 405)


# ----------------------------------------------------------------- pause and resume
def test_pause_and_resume_round_trip_with_idempotency(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    body = ReasonBody(reason="pause while the feed is checked")

    idem, route = _key(), f"POST /strategies/{key}/pause"
    first = controls.idempotent(
        db_session, owner, idem, route, body, lambda: controls.pause(db_session, owner, key, body)
    )
    assert first.ok and not first.replayed and s.row.status == "paused"
    assert first.before == {"status": "paper"} and first.after["status"] == "paused"
    assert first.after["buys_cancelled"] == 0 and first.after["sells_queued"] == 0
    entry = db_session.get(AuditLog, first.audit_id)
    assert entry.action == "strategy.status_changed" and entry.actor_id == owner.actor.id
    assert entry.actor_kind == "user" and entry.context["reason"] == body.reason

    def must_not_run():
        raise AssertionError("a repeated Idempotency-Key ran the mutation again")

    again = controls.idempotent(db_session, owner, idem, route, body, must_not_run)
    assert again.replayed and again.audit_id == first.audit_id
    other = ReasonBody(reason="a different request")
    with pytest.raises(HTTPException) as reused:
        controls.idempotent(db_session, owner, idem, route, other, must_not_run)
    assert _status(reused) == 422
    with pytest.raises(HTTPException) as missing:
        controls.idempotent(db_session, owner, None, route, body, must_not_run)
    assert _status(missing) == 400

    with pytest.raises(HTTPException) as twice:
        controls.pause(db_session, owner, key, body)
    assert _status(twice) == 409  # already paused
    detail = strategies.detail(db_session, owner, s.portfolio, key, get_settings())
    assert detail.controls.can_resume and detail.controls.paused_from == "paper"
    assert "paused" in detail.flags and not detail.controls.can_pause

    resumed = controls.resume(db_session, owner, key, ReasonBody(reason="feed is fine"))
    assert s.row.status == "paper" and resumed.after == {"status": "paper"}
    with pytest.raises(HTTPException) as not_paused:
        controls.resume(db_session, owner, key, ReasonBody(reason="again"))
    assert _status(not_paused) == 409


def test_a_failed_mutation_leaves_no_key_and_no_effect(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    idem, body = _key(), ReasonBody(reason="resume something not paused")
    with pytest.raises(HTTPException):
        controls.idempotent(
            db_session,
            owner,
            idem,
            "POST /x",
            body,
            lambda: controls.resume(db_session, owner, s.row.key, body),
        )
    assert db_session.get(IdempotencyKey, idem) is None and s.row.status == "paper"


@pytest.mark.parametrize("status", ["draft", "staged", "backtest", "retired"])
def test_a_non_trading_status_is_never_moved_into_trading(db_session, status):
    """Pause and resume cannot be used as a promotion: nothing here sets paper or live
    on a strategy that was not paused from paper."""
    s = _setup(db_session, as_of=SATURDAY, status=status)
    owner = _owner_of(db_session, s.portfolio)
    body = ReasonBody(reason="trying to promote through the back door")
    for action in (controls.pause, controls.resume):
        with pytest.raises(HTTPException) as refused:
            action(db_session, owner, s.row.key, body)
        assert _status(refused) == 409
    assert s.row.status == status

    # Paused by hand from a non-trading status (no audited pause from paper): no resume.
    s.row.status = "paused"
    db_session.flush()
    with pytest.raises(HTTPException) as refused:
        controls.resume(db_session, owner, s.row.key, body)
    assert _status(refused) == 409 and s.row.status == "paused"
    with pytest.raises(HTTPException) as live:
        controls._set_status(db_session, owner, s.row, "live", "never")
    assert _status(live) == 422 and s.row.status == "paused"


def test_only_an_admin_acting_as_themselves_may_change_anything(db_session):
    s = _book(db_session)
    family = _family(db_session, s.portfolio, ("performance", "positions", "portfolio"))
    assert family.viewing_as and not family.is_admin
    with pytest.raises(HTTPException) as preview:
        access.require_admin_write(family)  # the owner previewing: "exit view as"
    assert _status(preview) == 403 and "view as" in preview.value.detail
    not_admin = access.Principal(**{**family.__dict__, "viewing_as": False})
    with pytest.raises(HTTPException) as denied:
        access.require_admin_write(not_admin)
    assert _status(denied) == 403
    with pytest.raises(HTTPException):
        access.require_admin(family)  # GET /risk-limits is admin only
    detail = strategies.detail(db_session, family, s.portfolio, s.row.key, get_settings())
    assert detail.controls is None


# --------------------------------------------------------------------------- flatten
def test_flatten_queues_closes_through_the_engine_and_never_opens(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    result = controls.flatten(
        db_session, owner, s.portfolio, key, ReasonBody(reason="retiring this one"), now=SATURDAY
    )
    # Saturday: the sim broker defers the close to the next open, as `sova paper flatten`.
    assert result.after["positions"] == 1 and result.after["refused"] == 0
    assert result.after["queued"] + result.after["closed"] == 1
    orders = [db_session.get(Order, uuid.UUID(x)) for x in result.after["order_ids"]]
    assert orders and all(o.side == "sell" and o.mode == "paper" for o in orders)
    entry = db_session.get(AuditLog, result.audit_id)
    assert entry.action == "strategy.flattened" and entry.context["reason"] == "retiring this one"
    assert s.row.status == "paper"  # flatten is not a status change

    empty = _setup(db_session, as_of=SATURDAY)
    with pytest.raises(HTTPException) as nothing:
        controls.flatten(
            db_session,
            _owner_of(db_session, empty.portfolio),
            empty.portfolio,
            empty.row.key,
            ReasonBody(reason="nothing held"),
            now=SATURDAY,
        )
    assert _status(nothing) == 409 and "no open positions" in nothing.value.detail

    # Nit: a second flatten while the close is queued is refused, not recorded as a
    # rejected decision.
    decisions = len(rows.decisions_page(db_session, owner).items)
    with pytest.raises(HTTPException) as again:
        controls.flatten(
            db_session, owner, s.portfolio, key, ReasonBody(reason="double click"), now=SATURDAY
        )
    assert _status(again) == 409 and "already flattening" in again.value.detail
    assert len(rows.decisions_page(db_session, owner).items) == decisions


def _second_instrument(session, s):
    """Another priced instrument for the same test portfolio (not held)."""
    other = Instrument(symbol=f"ZU{s.nonce}", exchange="TEST", asset_class="etf", currency="USD")
    session.add(other)
    session.flush()
    stamps = db_bar_stamps(session, s.inst)
    upsert_bars(
        session,
        other,
        "1d",
        [
            BarData(
                ts=t, open=s.price, high=s.price, low=s.price, close=s.price, volume=Decimal(10**7)
            )
            for t in stamps
        ],
        "test",
    )
    return other


def db_bar_stamps(session, inst):
    from sova.models import Bar

    return list(session.execute(select(Bar.ts).where(Bar.instrument_id == inst.id)).scalars())


def test_flatten_cancels_every_queued_buy_even_in_symbols_not_held(db_session):
    """Verifier 1: holds ZT, buys queued in ZT and in ZU (not held). Flat means no buy is
    left to fill at the next open, in any symbol; a strategy with only queued buys can be
    flattened too."""
    s = _book(db_session)
    other = _second_instrument(db_session, s)
    owner = _owner_of(db_session, s.portfolio)
    deferred = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    queued = deferred.process(s.row, [_buy(s.inst.symbol, 4), _buy(other.symbol, 4)])
    assert queued.pending == 2
    result = controls.flatten(
        db_session, owner, s.portfolio, s.row.key, ReasonBody(reason="be flat"), now=SATURDAY
    )
    assert result.after["buys_cancelled"] == 2 and result.after["buys_left"] == 0
    assert result.after["positions"] == 1 and result.after["queued"] + result.after["closed"] == 1
    assert "2 queued buy(s) cancelled" in result.detail
    for order_id in queued.order_ids:
        assert db_session.get(Order, order_id).status == "cancelled"
    cancelled = set(result.after["cancelled_order_ids"])
    assert cancelled == {str(x) for x in queued.order_ids}
    audited = db_session.execute(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "order.cancelled", AuditLog.object_id.in_(cancelled))
    ).scalar_one()
    assert audited == 2  # each cancellation audited by the engine's own path
    assert controls._pending_buys(db_session, s.portfolio, s.row) == []

    # Only queued buys, nothing held: allowed, and it cancels them.
    lone = _setup(db_session, as_of=SATURDAY)
    lone_owner = _owner_of(db_session, lone.portfolio)
    engine = _engine(db_session, lone, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    assert engine.process(lone.row, [_buy(lone.inst.symbol, 4)]).pending == 1
    only = controls.flatten(
        db_session,
        lone_owner,
        lone.portfolio,
        lone.row.key,
        ReasonBody(reason="stop it"),
        now=SATURDAY,
    )
    assert only.after["buys_cancelled"] == 1 and only.after["positions"] == 0
    assert (
        only.after["order_ids"] == []
        and controls._pending_buys(db_session, lone.portfolio, lone.row) == []
    )


# ----------------------------------------------------------------------- allocations
def test_allocation_target_stays_inside_bounds_and_the_reserve(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)  # bounds 0..20
    db_session.flush()

    done = controls.set_target(
        db_session, owner, s.portfolio, key, TargetBody(target_pct=12, reason="more room")
    )
    assert done.before["target_pct"] == "10.000" and done.after["target_pct"] == "12.000"
    # The stored bounds survive (the CLI would have reset them to 0..24).
    assert done.after["min_pct"] == "0.000" and done.after["max_pct"] == "20.000"
    entry = db_session.get(AuditLog, done.audit_id)
    # Verifier 10: ONE audit row, the CLI function's own, with the admin as the actor.
    assert entry.action == "allocation.changed" and entry.actor_id == owner.actor.id
    assert entry.context == {"via": "api", "reason": "more room"}
    assert Decimal(entry.after["target_pct"]) == 12 and entry.after["via"] == "api"
    written = (
        db_session.execute(
            select(AuditLog.actor_id).where(
                AuditLog.action.like("allocation.%"),
                AuditLog.ts >= entry.ts,
                AuditLog.context["via"].as_string() == "api",
            )
        )
        .scalars()
        .all()
    )
    assert written == [owner.actor.id]
    assert (
        db_session.execute(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == "allocation.changed", AuditLog.object_id == entry.object_id)
        ).scalar_one()
        == 1
    )
    in_force = db_session.execute(
        select(Allocation).where(
            Allocation.strategy_id == s.row.id, Allocation.effective_to.is_(None)
        )
    ).scalars()
    assert [(a.target_pct, a.set_by_kind) for a in in_force] == [(Decimal("12.000"), "user")]

    for bad, code in ((25, 422), (12, 409)):  # outside the bounds; unchanged
        with pytest.raises(HTTPException) as refused:
            controls.set_target(
                db_session, owner, s.portfolio, key, TargetBody(target_pct=bad, reason="nope")
            )
        assert _status(refused) == code
    with pytest.raises(ValidationError):
        TargetBody(target_pct=101, reason="over 100")
    with pytest.raises(ValidationError):
        TargetBody(target_pct=5, reason="x")  # reason too short

    # Bounds (admin-guarded): confirm, expected, then the reserve arithmetic on the target.
    now_is = BoundsValues(min_pct=0, max_pct=20, loss_limit_pct=None, profit_limit_pct=None)

    def bounds(**kw):
        args = {"min_pct": 0, "max_pct": 100, "expected": now_is, "confirm": key, "reason": "wide"}
        return BoundsBody(**{**args, **kw})

    with pytest.raises(HTTPException) as unconfirmed:
        controls.set_bounds(db_session, owner, s.portfolio, key, bounds(confirm="yes"))
    assert _status(unconfirmed) == 422
    stale = BoundsValues(min_pct=0, max_pct=30, loss_limit_pct=None, profit_limit_pct=None)
    with pytest.raises(HTTPException) as overwritten:
        controls.set_bounds(db_session, owner, s.portfolio, key, bounds(expected=stale))
    assert _status(overwritten) == 409
    for lo, hi in ((15, 100), (0, 5), (60, 40)):  # target outside; min above max
        with pytest.raises(HTTPException) as bad_range:
            controls.set_bounds(db_session, owner, s.portfolio, key, bounds(min_pct=lo, max_pct=hi))
        assert _status(bad_range) == 422
    widened = controls.set_bounds(
        db_session, owner, s.portfolio, key, bounds(loss_limit_pct=15, reason="wider, with a stop")
    )
    assert widened.before["max_pct"] == "20.000" and widened.after["max_pct"] == "100.000"
    assert widened.after["loss_limit_pct"] == "15.000" and widened.after["target_pct"] == "12.000"
    entry = db_session.get(AuditLog, widened.audit_id)
    assert entry.action == "allocation.bounds_changed" and entry.context["guarded"] is True
    assert entry.before["max_pct"] == "20.000" and entry.after["max_pct"] == "100.000"

    with pytest.raises(HTTPException) as reserve:  # 90 % > the 80 % outside the reserve
        controls.set_target(
            db_session, owner, s.portfolio, key, TargetBody(target_pct=90, reason="all in")
        )
    assert _status(reserve) == 422 and "reserve" in reserve.value.detail
    view = views.allocations(db_session, owner, s.portfolio)
    row = next(r for r in view.rows if r.strategy == key)
    assert row.allocation.target_pct == 12 and row.allocation.loss_limit_pct == 15
    history_rows = views.allocations_history(db_session, owner, s.portfolio)
    assert len(history_rows) == 3 and sum(r.in_force for r in history_rows) == 1


# ----------------------------------------------------------------------- risk limits
def test_risk_limit_specs_cover_exactly_what_the_engine_reads():
    assert set(controls.LIMIT_SPECS) == set(DEFAULTS)
    for key, (_, field, _, lo, hi) in controls.LIMIT_SPECS.items():
        assert lo <= float(DEFAULTS[key]) <= hi, key
        assert field in ("pct", "usd", "hours")


def test_risk_limit_change_is_guarded_and_read_back_by_the_engine(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = "max_position_pct"

    def body(**kw):
        args = {
            "value": 7,
            "portfolio_scope": "portfolio",
            "expected": None,
            "confirm": key,
            "reason": "tighter while testing",
        }
        return RiskLimitBody(**{**args, **kw})

    before = controls.risk_limits(db_session, s.portfolio)
    start = next(x for x in before.limits if x.key == key)
    assert start.portfolio_row is None and start.default == float(DEFAULTS[key])
    assert any("paper_mode" in line for line in before.not_editable)

    for name, payload, code in (
        ("paper_mode", body(confirm="paper_mode"), 422),  # not a limit (ADR-0005)
        ("no_such_limit", body(confirm="no_such_limit"), 422),
        (key, body(confirm="yes"), 422),  # the name was not typed
        (key, body(value=140), 422),  # outside 0..100
        (key, body(value={"usd": 7}), 422),  # a field the engine would ignore
        (key, body(value={"pct": 7, "extra": 1}), 422),
        (key, body(expected=3), 409),  # a stale screen
        ("news_theme_count_affected", body(value=0.5, confirm="news_theme_count_affected"), 422),
    ):
        with pytest.raises(HTTPException) as refused:
            controls.set_risk_limit(db_session, owner, s.portfolio, name, payload)
        assert _status(refused) == code, (name, payload.value)
    with pytest.raises(ValidationError):
        body(value=True)  # a boolean is not a number
    with pytest.raises(ValidationError):
        body(portfolio_scope="everyone")
    if start.global_row is not None:  # a stale `expected` on the global scope is refused too
        wrong = (start.global_row.value or 0) + 1
        with pytest.raises(HTTPException) as stale:
            controls.set_risk_limit(
                db_session, owner, s.portfolio, key, body(portfolio_scope="global", expected=wrong)
            )
        assert _status(stale) == 409
    assert (
        db_session.execute(
            select(func.count())
            .select_from(RiskLimit)
            .where(RiskLimit.portfolio_id == s.portfolio.id)
        ).scalar_one()
        == 0
    )

    first = controls.set_risk_limit(db_session, owner, s.portfolio, key, body())
    assert first.before["value"] is None and first.after["value"] == {"pct": 7}
    assert RiskEngine(db_session)._limit(s.portfolio.id, key) == Decimal("7")
    entry = db_session.get(AuditLog, first.audit_id)
    assert entry.action == "risk_limit.changed" and entry.object_id == key
    assert entry.before["value"] is None and entry.after["value"] == {"pct": 7}
    assert entry.context["guarded"] is True and entry.actor_id == owner.actor.id

    with pytest.raises(HTTPException) as stale:  # the screen still thinks nothing is set
        controls.set_risk_limit(db_session, owner, s.portfolio, key, body(value=9))
    assert _status(stale) == 409
    second = controls.set_risk_limit(
        db_session, owner, s.portfolio, key, body(value={"pct": 9.5}, expected=7)
    )
    assert second.before["value"] == {"pct": 7} and second.after["value"] == {"pct": 9.5}
    assert RiskEngine(db_session)._limit(s.portfolio.id, key) == Decimal("9.5")
    after = controls.risk_limits(db_session, s.portfolio)
    now_row = next(x for x in after.limits if x.key == key)
    assert now_row.effective == 9.5 and now_row.source == "portfolio"
    assert now_row.portfolio_row.set_by == owner.actor.id
    assert [c.audit_id for c in after.history[:2]] == [second.audit_id, first.audit_id]
    assert after.history[0].reason == "tighter while testing"


# -------------------------------------------------------- scoping and hidden amounts
def test_trading_rows_follow_the_portfolio_grant(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    fill_id = str(s.report.fill_ids[0])
    assert len(rows.fills_page(db_session, owner).items) == 1
    assert len(rows.lots_page(db_session, owner, status="open").items) == 1
    assert len(rows.decisions_page(db_session, owner).items) == 1

    ungranted = access.Principal(**{**owner.__dict__, "portfolio_ids": ()})
    for page in (rows.orders_page, rows.fills_page, rows.lots_page, rows.decisions_page):
        assert page(db_session, ungranted).items == []
    with pytest.raises(HTTPException) as hidden:
        audit_chain.chain(db_session, ungranted, "fill", fill_id)
    assert _status(hidden) == 404  # not "forbidden": the row's existence is not confirmed
    with pytest.raises(HTTPException) as none:
        access.portfolio_for(db_session, ungranted)
    assert _status(none) == 404
    bars = views.bars(db_session, ungranted, s.inst.symbol, "TEST", "1d", "all", now=SATURDAY)
    assert bars.bars and bars.markers == []
    assert views.instrument(db_session, ungranted, s.inst.symbol, now=SATURDAY).holdings == []

    # Another portfolio's principal cannot reach this one's rows either.
    other = _book(db_session)
    stranger = _owner_of(db_session, other.portfolio)
    with pytest.raises(HTTPException):
        audit_chain.chain(db_session, stranger, "fill", fill_id)
    assert all(f.symbol == other.inst.symbol for f in rows.fills_page(db_session, stranger).items)


def test_hide_amounts_blanks_sizes_and_prose_but_keeps_percentages(db_session):
    s = _book(db_session)
    family = _family(db_session, s.portfolio, ("performance", "positions", "portfolio"))
    owner = _owner_of(db_session, s.portfolio)

    out = views.positions(db_session, family, s.portfolio, "strategy", now=SATURDAY)
    row = out.groups[0].rows[0]
    assert row.quantity is None and row.value.amount is None and row.value_base.amount is None
    assert row.unrealized.amount is None and row.fees.amount is None
    assert out.equity.amount is None and out.groups[0].value_base.amount is None
    assert row.weight_pct is not None and row.return_pct is not None
    assert row.mark.amount == "100.00"  # a price is market data, not the size of the book
    seen = views.positions(db_session, owner, s.portfolio, "strategy", now=SATURDAY)
    assert seen.groups[0].rows[0].quantity == "10" and seen.equity.amount is not None

    lot = rows.lots_page(db_session, family).items[0]
    fill = rows.fills_page(db_session, family).items[0]
    order = rows.orders_page(db_session, family).items[0]
    decision = rows.decisions_page(db_session, family).items[0]
    assert lot.quantity is None and lot.quantity_remaining is None
    assert fill.quantity is None and fill.notional.amount is None and fill.fee.amount is None
    assert order.quantity is None and order.filled_quantity is None
    assert decision.quantity is None and decision.notional.amount is None
    assert decision.reason == "" and all(c.detail == "" for c in decision.risk_checks)
    assert rows.decisions_page(db_session, owner).items[0].reason != ""

    summary = views.summary(db_session, family, s.portfolio, now=SATURDAY)
    assert summary.equity.amount is None and summary.deployed_pct is not None
    tree = views.treemap(db_session, family, s.portfolio, now=SATURDAY)
    assert tree.value.amount is None and abs(sum(c.weight_pct for c in tree.children) - 100) < 0.1
    bars = views.bars(db_session, family, s.inst.symbol, "TEST", "1d", "all", now=SATURDAY)
    assert bars.markers and bars.markers[0].quantity is None
    chain = audit_chain.chain(db_session, family, "fill", str(s.report.fill_ids[0]))
    assert chain.fills[0].quantity is None and chain.signals[0].rationale == ""

    no_positions = _family(db_session, s.portfolio, ("performance", "portfolio"))
    tree = views.treemap(db_session, no_positions, s.portfolio, now=SATURDAY)
    strategy_node = next(c for c in tree.children if c.kind == "strategy")
    assert all(not market.children for market in strategy_node.children)  # no symbols
    assert views.summary(db_session, no_positions, s.portfolio, now=SATURDAY).positions_open is None
    detail = strategies.detail(db_session, no_positions, s.portfolio, s.row.key, get_settings())
    assert detail.positions_open is None and detail.evidence.paper_trades is None
    assert detail.evidence.scored_calls is None and detail.last_decision is None


# ---------------------------------------------------------------- the INR position
def _usd_per_inr(session, at: datetime) -> None:
    """An FX bar for INR, only if the database has none (the dev database does)."""
    from sova.execution.fx import usd_per_unit

    if usd_per_unit(session, "INR", at) is not None:
        return
    inst = Instrument(symbol="USDINR=X", exchange="", asset_class="forex", currency="INR")
    session.add(inst)
    session.flush()
    stamp = datetime.combine(at.date() - timedelta(days=1), time(0), tzinfo=UTC)
    rate = Decimal("90")
    upsert_bars(
        session,
        inst,
        "1d",
        [BarData(ts=stamp, open=rate, high=rate, low=rate, close=rate, volume=None)],
        "test",
    )


def test_an_inr_position_reads_native_first_with_the_base_value_beside_it(db_session):
    """Plan §7.3: price, cost, fees and return in rupees; value in both; no FX P&L."""
    _usd_per_inr(db_session, SATURDAY)
    s = _setup(db_session, price="900", as_of=SATURDAY)
    s.inst.currency, s.inst.exchange, s.inst.name = "INR", "NSE", "Test India Ltd"
    db_session.flush()
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY)
    assert engine.process(s.row, [_buy(s.inst.symbol, 10)]).filled == 1
    owner = _owner_of(db_session, s.portfolio)

    out = views.positions(db_session, owner, s.portfolio, "market", now=SATURDAY)
    group = out.groups[0]
    row = group.rows[0]
    assert (group.key, group.currency, row.market, row.exchange) == ("NSE", "INR", "NSE", "NSE")
    assert row.currency == "INR" and row.name == "Test India Ltd"
    for native in (row.avg_cost, row.mark, row.value, row.unrealized, row.fees):
        assert native.currency == "INR"
    assert row.value_base.currency == "USD" and row.unrealized_base.currency == "USD"
    rate = Decimal(row.fx_rate)
    assert 0 < rate < 1 and "INR" in row.fx_note
    quantity, value = Decimal(row.quantity), Decimal(row.value.amount)
    assert value == quantity * Decimal(row.mark.amount)
    assert abs(Decimal(row.value_base.amount) - value * rate) <= Decimal("0.01")
    assert row.return_pct == 0.0 and row.weight_pct is not None and row.opened_at is not None
    # No FX-effect P&L column exists (the ledger is constant-currency, B13).
    assert {f for f in type(row).model_fields if "fx" in f} == {"fx_rate", "fx_note"}
    # Subtotals: native where one currency applies, base always.
    assert group.value.currency == "INR" and group.value.amount == row.value.amount
    assert group.value_base.amount == row.value_base.amount
    assert any("constant-currency" in note for note in out.notes)

    by_currency = views.exposure(db_session, owner, s.portfolio, "currency", now=SATURDAY)
    inr = next(b for b in by_currency.bars if b.key == "INR")
    assert inr.cap_key == "currency_exposure_pct" and inr.cap_pct == float(
        DEFAULTS["currency_exposure_pct"]
    )
    assert inr.cap_basis == "capital" and not inr.over
    by_strategy = views.exposure(db_session, owner, s.portfolio, "strategy", now=SATURDAY)
    assert by_strategy.bars[0].key == s.row.key


# ------------------------------------------------------ curves, paging, the ledger
def test_strategy_curve_ends_on_the_ledgers_own_number(db_session):
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    now = SATURDAY
    perf = history.strategy_performance(
        db_session, owner, s.portfolio, s.row, Decimal("10000"), "all", now
    )
    exact = ledger.strategy_pnl(db_session, s.portfolio, s.row.id, now).total
    assert perf.value_kind == "pnl" and "snapshot" in perf.basis
    assert Decimal(perf.points[-1].value.amount) == exact.quantize(Decimal("0.01"))
    assert perf.stats.trades == 1 and perf.stats.sharpe is None and perf.stats.sharpe_n < 20
    assert any("Sharpe not shown" in note for note in perf.notes)
    # The stored snapshot point reconciles with the ledger too (value minus net cash).
    curve = history.strategy_curves(db_session, s.portfolio, None, now)[s.row.id]
    assert curve and abs(curve[-1][1] - exact) <= Decimal("0.01")

    equity = history.portfolio_equity(db_session, owner, s.portfolio, "all", now)
    assert equity.value_kind == "equity" and len(equity.points) >= 2
    assert all(p.drawdown_pct <= 0 for p in equity.points)
    with pytest.raises(history.BadRange):
        history.range_start("5y", now)

    by_strategy = ledger.daily_pnl_by_strategy(db_session, s.portfolio, now)
    total = ledger.daily_pnl(db_session, s.portfolio, now).total
    assert abs(sum((d.total for d in by_strategy.values()), Decimal(0)) - total) <= Decimal("0.01")


def test_blotter_pages_to_the_end_one_row_at_a_time(db_session):
    s = _book(db_session)
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY + timedelta(minutes=5))
    for _ in range(2):
        assert engine.process(s.row, [_buy(s.inst.symbol, 5)]).filled == 1
    owner = _owner_of(db_session, s.portfolio)
    everything = [f.id for f in rows.fills_page(db_session, owner, limit=50).items]
    assert len(everything) == 3
    seen, cursor = [], None
    for _ in range(10):
        page = rows.fills_page(db_session, owner, cursor=cursor, limit=1)
        seen += [f.id for f in page.items]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == everything  # same order, nothing repeated, nothing skipped
    assert len(rows.fills_page(db_session, owner, symbol="NOPE").items) == 0
    assert len(rows.fills_page(db_session, owner, strategy_id=s.row.id).items) == 3
    with pytest.raises(rows.BadCursor):
        rows.fills_page(db_session, owner, cursor="2026-12-20T00:00:00 00:00~x")


# ----------------------------------------------------------------------- audit chain
def test_audit_chain_from_a_fill_and_from_a_prediction(db_session):
    s = _setup(db_session, as_of=SATURDAY)
    nonce = s.nonce
    event = Event(title=f"Chain test event {nonce}", event_type="test.chain", occurred_at=FRIDAY)
    prediction = Prediction(
        claim=f"{s.inst.symbol} up {nonce}",
        instrument_id=s.inst.id,
        strategy_id=s.row.id,
        direction="up",
        horizon_end=FRIDAY + timedelta(days=5),
        confidence=Decimal("0.70"),
    )
    db_session.add_all([event, prediction])
    db_session.flush()
    db_session.add(PredictionEvidence(prediction_id=prediction.id, event_id=event.id))
    db_session.flush()
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY)
    signal = SignalSpec(s.inst.symbol, "buy", 0.8, "weeks", "follows the call", prediction.id, 10)
    report = engine.process(s.row, [signal])
    assert report.filled == 1
    owner = _owner_of(db_session, s.portfolio)
    fill_id, order_id = str(report.fill_ids[0]), str(report.order_ids[0])

    up = audit_chain.chain(db_session, owner, "fill", fill_id)
    assert [f.id for f in up.fills] == [fill_id] and [o.id for o in up.orders] == [order_id]
    assert [d.id for d in up.decisions] == [str(report.decision_ids[0])]
    assert "stub" in [c.check for c in up.decisions[0].risk_checks] and up.decisions[0].reason
    assert [x.id for x in up.signals] == [str(report.signal_ids[0])]
    assert [x.id for x in up.predictions] == [str(prediction.id)]
    assert [e.title for e in up.events] == [event.title]
    assert len(up.lots) == 1 and up.lots[0].open_fill_id == fill_id
    assert up.positions[0].symbol == s.inst.symbol and up.positions[0].quantity == "10"
    assert up.documents == [] and up.claims == []  # hops that do not exist are just absent

    down = audit_chain.chain(db_session, owner, "prediction", str(prediction.id))
    assert [e.id for e in down.events] == [str(event.id)]
    assert [f.id for f in down.fills] == [fill_id] and len(down.lots) == 1
    position_id = down.positions[0].id
    from_position = audit_chain.chain(db_session, owner, "position", position_id)
    assert [f.id for f in from_position.fills] == [fill_id]
    assert [x.id for x in from_position.predictions] == [str(prediction.id)]
    from_event = audit_chain.chain(db_session, owner, "event", str(event.id))
    assert [o.id for o in from_event.orders] == [order_id]

    # Sections: a positions-only viewer gets the trading hops and is told what is withheld.
    family = _family(db_session, s.portfolio, ("positions",), hide_amounts=False)
    partial = audit_chain.chain(db_session, family, "fill", fill_id)
    assert partial.fills and partial.predictions == [] and partial.events == []
    assert len(partial.withheld) == 2 and partial.signals[0].prediction_id is None
    for kind, ident in (("prediction", prediction.id), ("event", event.id)):
        with pytest.raises(HTTPException) as refused:
            audit_chain.chain(db_session, family, kind, str(ident))
        assert _status(refused) == 403


# ---------------------------------------------------------------------------- search
def test_search_finds_by_kind_and_only_inside_the_callers_sections(db_session):
    s = _book(db_session)
    settings = get_settings()
    owner = _owner_of(db_session, s.portfolio)
    title = f"Zq{s.nonce} refinery outage 100% of_capacity"
    db_session.add(Event(title=title, event_type="test.search", occurred_at=FRIDAY))
    db_session.flush()

    found = search.search(db_session, owner, settings, s.inst.symbol[:6])
    assert set(found.searched) == set(search.KINDS)
    instruments = next(g for g in found.groups if g.kind == "instrument")
    assert instruments.hits[0].label == s.inst.symbol
    assert instruments.hits[0].ref.kind == "instrument" and instruments.hits[0].ref.id == str(
        s.inst.id
    )
    by_key = search.search(db_session, owner, settings, s.row.key, kinds=("strategy",))
    assert [g.kind for g in by_key.groups] == ["strategy"]
    assert by_key.groups[0].hits[0].ref.id == s.row.key

    events = search.search(db_session, owner, settings, f"zq{s.nonce.lower()} refinery")
    assert [h.label for g in events.groups if g.kind == "event" for h in g.hits] == [title]
    # The query is a literal: % and _ are not wildcards.
    assert search.search(db_session, owner, settings, f"Zq{s.nonce}%outage").groups == []
    literal = search.search(db_session, owner, settings, "100% of_capacity", kinds=("event",))
    assert title in [h.label for g in literal.groups for h in g.hits]
    assert search.search(db_session, owner, settings, "zq", kinds=("event",)).notes  # too short
    assert search.search(db_session, owner, settings, "   ").groups == []

    calls_only = _family(db_session, s.portfolio, ("calls",))
    limited = search.search(db_session, calls_only, settings, s.inst.symbol[:6])
    assert limited.searched == ["prediction"]
    assert all(g.kind == "prediction" for g in limited.groups)
    news_only = _family(db_session, s.portfolio, ("news",))
    assert search.search(db_session, news_only, settings, s.row.key).groups == []
    assert "agent" not in search.allowed_kinds(news_only)
    assert "job" not in search.allowed_kinds(_family(db_session, s.portfolio, ("performance",)))


# ------------------------------------------------------------------------------ spec
def test_spec_is_picked_from_the_docs_listing_never_from_request_text(db_session):
    s = _setup(db_session, as_of=SATURDAY)
    for hostile in ("../../CLAUDE", "..", "intake/README", "/etc/passwd", "call-follower"):
        with pytest.raises(HTTPException) as refused:
            strategies.spec(db_session, hostile)  # not a strategies row
        assert _status(refused) == 404
    with pytest.raises(HTTPException) as none:
        strategies.spec(db_session, s.row.key)  # a real row with no document
    assert _status(none) == 404

    # A stored path cannot walk out of docs/strategies: only its file name is used.
    s.row.config = {**s.row.config, "spec_path": "../../CLAUDE.md"}
    db_session.flush()
    with pytest.raises(HTTPException):
        strategies.spec(db_session, s.row.key)
    s.row.config = {
        **s.row.config,
        "spec_path": "../../docs/strategies/macro-event.md",
    }
    db_session.flush()
    doc = strategies.spec(db_session, s.row.key)
    assert doc.path == "docs/strategies/macro-event.md" and doc.markdown.startswith("#")
    shown = strategies.config(db_session, _owner_of(db_session, s.portfolio), s.row.key)
    assert shown.config["spec_path"].endswith(".md")
    assert strategies.backtests(db_session, _owner_of(db_session, s.portfolio), s.row.key) == []
    assert strategies.calls(db_session, s.row.key).items == []


# ------------------------------------------------------------ verifier round, M1
def test_exposure_does_not_name_holdings_or_themes_without_the_section(db_session):
    """Verifier 2: `portfolio` alone must not list holdings (by=instrument, entity themes)
    or intelligence themes; what is left out is summed into one "other" bar."""
    from sova.models import Entity, Theme

    s = _setup(db_session, as_of=SATURDAY)
    entity = Entity(kind="company", name=f"Test Co {s.nonce}", tags=["energy"])
    theme = Theme(
        title=f"Test theme {s.nonce}", status="active", first_seen_at=FRIDAY, last_event_at=FRIDAY
    )
    db_session.add_all([entity, theme])
    db_session.flush()
    s.inst.entity_id = entity.id
    call = Prediction(
        claim=f"{s.inst.symbol} up",
        instrument_id=s.inst.id,
        direction="up",
        horizon_end=FRIDAY + timedelta(days=5),
        confidence=Decimal("0.70"),
        attrs={"theme_id": str(theme.id)},
    )
    db_session.add(call)
    db_session.flush()
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY)
    spec = SignalSpec(s.inst.symbol, "buy", 0.8, "weeks", "theme call", call.id, 10)
    assert engine.process(s.row, [spec]).filled == 1

    owner = _owner_of(db_session, s.portfolio)
    full = views.exposure(db_session, owner, s.portfolio, "theme", now=SATURDAY)
    keys = {b.key for b in full.bars}
    assert f"entity:company:{entity.name}" in keys and f"news:{theme.id}" in keys
    assert "tag:energy" in keys and "other" not in keys
    assert views.exposure(db_session, owner, s.portfolio, "instrument", now=SATURDAY).bars

    viewer = _family(db_session, s.portfolio, ("portfolio",), hide_amounts=False)
    with pytest.raises(HTTPException) as refused:
        views.exposure(db_session, viewer, s.portfolio, "instrument", now=SATURDAY)
    assert _status(refused) == 403 and "positions" in refused.value.detail
    limited = views.exposure(db_session, viewer, s.portfolio, "theme", now=SATURDAY)
    shown = {b.key: b for b in limited.bars}
    assert "tag:energy" in shown and "other" in shown
    assert not any(k.startswith(("entity:", "instrument:", "news:")) for k in shown)
    assert all(entity.name not in b.label and theme.title not in b.label for b in limited.bars)
    dropped = sum(
        Decimal(b.exposure.amount) for b in full.bars if b.key.startswith(("entity:", "news:"))
    )
    assert Decimal(shown["other"].exposure.amount) == dropped  # totals still add up
    assert any("Other" in n and "positions" in n and "themes" in n for n in limited.notes)
    # Each section brings back its own bars.
    with_themes = _family(db_session, s.portfolio, ("portfolio", "themes"), hide_amounts=False)
    partly = {b.key for b in views.exposure(db_session, with_themes, s.portfolio, "theme").bars}
    assert f"news:{theme.id}" in partly and not any(k.startswith("entity:") for k in partly)


def test_config_hides_amounts_and_never_shows_host_paths(db_session):
    """Verifier 3."""
    from sova.config import REPO_ROOT
    from sova.services import audit

    s = _setup(db_session, as_of=SATURDAY)
    home = f"{REPO_ROOT}/docs/strategies/intake/my-strategy.md"
    s.row.config = {
        **s.row.config,
        "notional_per_call": 1000.0,
        "volume_dollar_min": 1e6,
        "elicited_from": home,
        "report_dir": "/var/lib/elsewhere/reports",
        "min_confidence": 0.6,
        "default_size_pct": 5,
        "nested": {"max_cash_usd": 500, "top_n": 3},
    }
    audit.record(
        db_session,
        "user",
        "strategy.config_changed",
        actor_id="owner",
        object_type="strategy",
        object_id=str(s.row.id),
        before={"notional_per_call": 500.0, "min_confidence": 0.5, "path": home},
        after={"notional_per_call": 1000.0, "min_confidence": 0.6},
        context={"reason": f"raise per-call notional to 1000 USD; see {home}"},
    )
    db_session.flush()

    owner = _owner_of(db_session, s.portfolio)
    seen = strategies.config(db_session, owner, s.row.key)
    assert seen.config["notional_per_call"] == 1000.0 and seen.config["nested"]["top_n"] == 3
    assert seen.config["elicited_from"] == "docs/strategies/intake/my-strategy.md"
    assert "report_dir" not in seen.config  # an absolute path outside the repository: dropped
    assert seen.history[0].before["path"] == "docs/strategies/intake/my-strategy.md"
    assert seen.history[0].reason.startswith("raise per-call notional")
    dumped = seen.model_dump_json()
    assert str(REPO_ROOT) not in dumped and "/home/" not in dumped and "/var/lib" not in dumped

    family = _family(db_session, s.portfolio, ("performance",))
    hidden = strategies.config(db_session, family, s.row.key)
    for key in ("notional_per_call", "volume_dollar_min"):
        assert key not in hidden.config
    assert "max_cash_usd" not in hidden.config["nested"] and hidden.config["nested"]["top_n"] == 3
    assert hidden.config["min_confidence"] == 0.6 and hidden.config["default_size_pct"] == 5
    change = hidden.history[0]
    assert change.reason == "" and "notional_per_call" not in change.before
    assert "notional_per_call" not in change.after and change.after["min_confidence"] == 0.6
    assert "1000" not in hidden.model_dump_json()


def test_resume_reads_only_the_newest_status_change(db_session):
    """Verifier 4: an old audited pause from paper must not license a resume after the
    status moved on and the row was set to 'paused' some other way."""
    from sova.services import audit

    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    controls.pause(db_session, owner, s.row.key, ReasonBody(reason="first pause"))
    assert strategies.paused_from(db_session, s.row) == "paper"
    later = datetime.now(UTC) + timedelta(seconds=5)
    entry = audit.record(
        db_session,
        "user",
        "strategy.status_changed",
        actor_id="owner",
        object_type="strategy",
        object_id=str(s.row.id),
        before={"status": "paused"},
        after={"status": "backtest"},
        context={"via": "cli"},
    )
    entry.ts = later
    s.row.status = "paused"  # by hand: no audit row says what it was paused from
    db_session.flush()
    assert strategies.paused_from(db_session, s.row) is None
    with pytest.raises(HTTPException) as refused:
        controls.resume(db_session, owner, s.row.key, ReasonBody(reason="sneak back"))
    assert _status(refused) == 409 and s.row.status == "paused"
    detail = strategies.detail(db_session, owner, s.portfolio, s.row.key, get_settings())
    assert not detail.controls.can_resume and detail.controls.resume_blocked


def test_a_global_limit_shadowed_by_a_portfolio_row_says_so(db_session):
    """Verifier 5 and 6."""
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = "max_position_pct"

    def body(**kw):
        args = {"value": 7, "portfolio_scope": "portfolio", "expected": None, "confirm": key}
        return RiskLimitBody(**{**args, "reason": "shadow test", **kw})

    controls.set_risk_limit(db_session, owner, s.portfolio, key, body())
    start = next(x for x in controls.risk_limits(db_session, s.portfolio).limits if x.key == key)
    in_force = start.global_row.value if start.global_row else None
    result = controls.set_risk_limit(
        db_session,
        owner,
        s.portfolio,
        key,
        body(value=12, portfolio_scope="global", expected=in_force),
    )
    assert result.after["shadowed"] is True and result.after["effective"] == 7.0
    assert "shadowed by the portfolio row" in result.detail and "7" in result.detail
    assert db_session.get(AuditLog, result.audit_id).after["shadowed"] is True
    row = next(x for x in controls.risk_limits(db_session, s.portfolio).limits if x.key == key)
    assert row.effective == 7.0 and row.source == "portfolio" and row.global_shadowed
    assert row.global_row.value == 12.0 and row.portfolio_row.value == 7.0
    # Another portfolio has no row of its own: there the global value is what applies.
    other = _setup(db_session, as_of=SATURDAY)
    there = next(
        x for x in controls.risk_limits(db_session, other.portfolio).limits if x.key == key
    )
    assert there.effective == 12.0 and there.source == "global" and not there.global_shadowed
    unshadowed = controls.set_risk_limit(
        db_session,
        _owner_of(db_session, other.portfolio),
        other.portfolio,
        key,
        body(value=11, portfolio_scope="global", expected=12),
    )
    assert unshadowed.after["shadowed"] is False and unshadowed.after["effective"] == 11.0

    # 6: a strategy whose config carries its own stale_data_hours is listed on the limit.
    s.row.config = {**s.row.config, "stale_data_hours": 48}
    db_session.flush()
    stale = next(
        x
        for x in controls.risk_limits(db_session, s.portfolio).limits
        if x.key == "stale_data_hours"
    )
    assert {"strategy": s.row.key, "value": 48.0} in [o.model_dump() for o in stale.overridden_by]
    assert row.overridden_by == []


def test_limit_bands_refuse_values_that_switch_a_check_off_or_block_trading(db_session):
    """Verifier 7: a band around the engine default, never 0, never a value at which the
    check cannot fail; the band is in the 422 and in RiskLimitOut."""
    s = _setup(db_session, as_of=SATURDAY)
    owner = _owner_of(db_session, s.portfolio)
    shown = {x.key: x for x in controls.risk_limits(db_session, s.portfolio).limits}
    for key, (_, _field, unit, lo, hi) in controls.LIMIT_SPECS.items():
        assert (shown[key].min, shown[key].max) == (lo, hi)
        if unit == "flag":
            continue
        assert lo > 0 and hi <= 5 * float(DEFAULTS[key]), key  # about 4x, never unbounded
        assert lo < float(DEFAULTS[key]) < hi, key
        if unit == "pct":
            assert hi < 100, key
        for bad in (0, 1e-12, lo / 2, hi * 1.01, 100 if unit == "pct" else hi * 50):
            with pytest.raises(HTTPException) as refused:
                controls.set_risk_limit(
                    db_session,
                    owner,
                    s.portfolio,
                    key,
                    RiskLimitBody(
                        value=bad,
                        portfolio_scope="portfolio",
                        expected=None,
                        confirm=key,
                        reason="outside the band",
                    ),
                )
            assert _status(refused) == 422, (key, bad)
            assert f"between {lo:g} and {hi:g}" in refused.value.detail
    specs = controls.LIMIT_SPECS
    assert specs["daily_loss_breaker_pct"][4] <= 20 and specs["stale_data_hours"][4] <= 168
    assert specs["liquidity_crypto_notional_usd"][4] <= 25_000


def test_loss_and_profit_limits_are_checked_at_the_stored_scale(db_session):
    """Verifier 8."""
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    key = s.row.key
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)  # bounds 0..20
    db_session.flush()

    def bounds(expected, **kw):
        args = {"min_pct": 0, "max_pct": 20, "confirm": key, "reason": "limits at scale"}
        return BoundsBody(expected=BoundsValues(**expected), **{**args, **kw})

    unset = {"min_pct": 0, "max_pct": 20, "loss_limit_pct": None, "profit_limit_pct": None}
    for field in ("loss_limit_pct", "profit_limit_pct"):
        with pytest.raises(HTTPException) as tiny:  # rounds to 0.000: a limit of nothing
            controls.set_bounds(
                db_session, owner, s.portfolio, key, bounds(unset, **{field: 0.0004})
            )
        assert _status(tiny) == 422 and "0.001" in tiny.value.detail
    with pytest.raises(ValidationError):
        bounds(unset, loss_limit_pct=0)
    # `expected` is compared on quantized values: 20.0004 is the stored 20.000.
    nearly = {**unset, "max_pct": 20.0004}
    done = controls.set_bounds(
        db_session, owner, s.portfolio, key, bounds(nearly, loss_limit_pct=15.0004, max_pct=30.0006)
    )
    assert done.after["loss_limit_pct"] == "15.000" and done.after["max_pct"] == "30.001"
    stored = {"min_pct": 0, "max_pct": 30.001, "loss_limit_pct": 15, "profit_limit_pct": None}
    with pytest.raises(HTTPException) as stale:
        controls.set_bounds(
            db_session, owner, s.portfolio, key, bounds({**stored, "loss_limit_pct": 15.002})
        )
    assert _status(stale) == 409
    cleared = controls.set_bounds(
        db_session, owner, s.portfolio, key, bounds(stored, max_pct=30.001, loss_limit_pct=None)
    )
    assert cleared.after["loss_limit_pct"] is None


def test_event_search_returns_the_newest_of_thousands_of_matches(db_session):
    """Verifier 9: more than 2,000 titles match; the hits are the newest ones, even
    though they were inserted last."""
    nonce = uuid.uuid4().hex[:8]
    start = datetime(2026, 1, 1, tzinfo=UTC)
    db_session.add_all(
        [
            Event(
                title=f"zq{nonce} flood item {i:04d}",
                event_type="test.search",
                occurred_at=start + timedelta(minutes=i),
            )
            for i in range(2300)
        ]
    )
    db_session.flush()
    owner = access.resolve(db_session, None)
    out = search.search(db_session, owner, get_settings(), f"zq{nonce} flood", ("event",), 5)
    labels = [h.label for g in out.groups for h in g.hits]
    assert labels == [f"zq{nonce} flood item {i:04d}" for i in range(2299, 2294, -1)]


def test_a_signal_is_reachable_only_through_the_callers_own_decisions(db_session):
    """Verifier 11."""
    s = _book(db_session)
    signal_id = str(s.report.signal_ids[0])
    owner = _owner_of(db_session, s.portfolio)
    assert [x.id for x in audit_chain.chain(db_session, owner, "signal", signal_id).signals] == [
        signal_id
    ]
    stranger = _owner_of(db_session, _book(db_session).portfolio)
    ungranted = access.Principal(**{**owner.__dict__, "portfolio_ids": ()})
    for who in (stranger, ungranted):
        with pytest.raises(HTTPException) as hidden:
            audit_chain.chain(db_session, who, "signal", signal_id)
        assert _status(hidden) == 404


def test_migration_0011_can_be_run_again_after_a_failed_index_build():
    """Verifier 12: rendered offline (the dev database is not touched). Every step before
    the concurrent build tolerates having been done, and an INVALID leftover index is
    dropped before building."""
    import io
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    backend = Path(__file__).resolve().parents[1]
    out = io.StringIO()
    # No ini file: env.py would hand it to logging.fileConfig, which switches off every
    # logger already created and blinds `caplog` in the tests that run after this one.
    cfg = Config(output_buffer=out)
    cfg.set_main_option("script_location", str(backend / "migrations"))
    command.upgrade(cfg, "0010_access_plans:0011_idempotency_search", sql=True)
    sql = out.getvalue()
    steps = [
        "CREATE EXTENSION IF NOT EXISTS pg_trgm",
        "CREATE TABLE IF NOT EXISTS idempotency_keys",
        "CREATE INDEX IF NOT EXISTS ix_idempotency_keys_created_at",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_events_title_trgm",
    ]
    at = [sql.index(step) for step in steps]
    assert at == sorted(at)
    assert "COMMIT" in sql[at[2] : at[3]]  # the build runs outside the transaction
    source = (backend / "migrations/versions/0011_idempotency_search.py").read_text()
    assert "indisvalid" in source and "DROP INDEX CONCURRENTLY IF EXISTS" in source
    assert source.index("indisvalid") < source.index("postgresql_concurrently=True")


def test_small_guards_from_the_review(db_session):
    # Keys and limits: bad input is a 4xx, never a 500 (HTTP, nothing is written).
    long_key = "k" * 300
    headers = {"Idempotency-Key": _key()}
    body = {"reason": "a test that must not write"}
    assert client.get(f"/api/v1/strategies/{long_key}").status_code == 404
    assert (
        client.post(f"/api/v1/strategies/{long_key}/pause", json=body, headers=headers).status_code
        == 404
    )
    assert client.put(
        f"/api/v1/risk-limits/{long_key}",
        json={**body, "value": 5, "portfolio_scope": "portfolio", "expected": None, "confirm": "x"},
        headers=headers,
    ).status_code in (404, 422)
    too_long = {"Idempotency-Key": "a" * 201}
    assert client.post("/api/v1/strategies/x/pause", json=body, headers=too_long).status_code == 400
    assert not controls.KEY_PATTERN.fullmatch("abcdefgh\n")
    for path in (
        "/api/v1/portfolio/fills?limit=0",
        "/api/v1/portfolio/orders?limit=-1",
        "/api/v1/portfolio/lots?limit=201",
        "/api/v1/portfolio/allocations/history?limit=0",
        "/api/v1/search?q=spy&limit=0",
    ):
        assert client.get(path).status_code == 422, path

    # A reason is stripped first: three real characters.
    assert ReasonBody(reason="  abc  ").reason == "abc"
    for bad in ("  ab  ", " \t ", "x"):
        with pytest.raises(ValidationError):
            ReasonBody(reason=bad)

    # Never "-0.0"; ledger errors are generic for a hide-amounts viewer.
    assert str(views._pct(Decimal("-0.00001"), Decimal("100"))) == "0.0"
    assert str(history._pct(Decimal("-0.00001"), Decimal("100"))) == "0.0"
    s = _book(db_session)
    family = _family(db_session, s.portfolio, ("performance", "positions", "portfolio"))
    owner = _owner_of(db_session, s.portfolio)
    error = ledger.LedgerInconsistent("ZT: fills today (bought 12, sold 3) exceed the position")
    assert access.ledger_text(owner, error) == str(error)
    assert "12" not in access.ledger_text(family, error)

    # Subtotals come from the unrounded parts, and add up to the book total.
    engine = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY + timedelta(minutes=1))
    assert engine.process(s.row, [_buy(s.inst.symbol, 3)]).filled == 1
    out = views.positions(db_session, owner, s.portfolio, "strategy", now=SATURDAY)
    assert sum(Decimal(g.value_base.amount) for g in out.groups) == Decimal(out.value_base.amount)

    # Entity search matches canonical VALUES, not JSON key names.
    from sova.models import Entity

    tag = uuid.uuid4().hex[:8]
    db_session.add(
        Entity(kind="company", name=f"Plain Name {tag}", canonical={f"key{tag}": f"val{tag}"})
    )
    db_session.flush()
    admin = access.resolve(db_session, None)
    by_value = search.search(db_session, admin, get_settings(), f"val{tag}", ("entity",))
    assert [h.label for g in by_value.groups for h in g.hits] == [f"Plain Name {tag}"]
    assert search.search(db_session, admin, get_settings(), f"key{tag}", ("entity",)).groups == []

    # Old idempotency keys are pruned at the start of a mutation.
    old = _key()
    db_session.add(
        IdempotencyKey(
            key=old,
            actor=owner.actor.id,
            route="POST /x",
            response={},
            created_at=datetime.now(UTC) - timedelta(days=8),
        )
    )
    db_session.flush()
    reason = ReasonBody(reason="prune check")
    controls.idempotent(
        db_session,
        owner,
        _key(),
        f"POST /strategies/{s.row.key}/pause",
        reason,
        lambda: controls.pause(db_session, owner, s.row.key, reason),
    )
    db_session.expire_all()
    assert db_session.get(IdempotencyKey, old) is None


# ------------------------------------------------------- frontend verifier round, M1
def test_pause_cancels_queued_buys_and_leaves_queued_sells(db_session):
    """1 and 2: a paused strategy's queued entries must not fill at the next open; an exit
    already queued should complete. The controls say what a pause / flatten will touch."""
    s = _book(db_session)
    other = _second_instrument(db_session, s)
    owner = _owner_of(db_session, s.portfolio)
    deferred = _engine(db_session, s, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    buys = deferred.process(s.row, [_buy(s.inst.symbol, 4), _buy(other.symbol, 4)])
    assert buys.pending == 2
    settings = get_settings()
    before = strategies.detail(db_session, owner, s.portfolio, s.row.key, settings).controls
    assert (before.pending_buys, before.pending_sells, before.can_flatten) == (2, 0, True)

    result = controls.pause(
        db_session, owner, s.row.key, ReasonBody(reason="stop entering"), s.portfolio, SATURDAY
    )
    assert s.row.status == "paused" and result.after["status"] == "paused"
    assert result.after["buys_cancelled"] == 2 and result.after["buys_left"] == 0
    assert result.after["sells_queued"] == 0
    assert set(result.after["cancelled_order_ids"]) == {str(x) for x in buys.order_ids}
    assert "2 queued buy(s) cancelled" in result.detail
    for order_id in buys.order_ids:
        assert db_session.get(Order, order_id).status == "cancelled"
    audited = (
        db_session.execute(
            select(AuditLog.after).where(
                AuditLog.action == "order.cancelled",
                AuditLog.object_id.in_(result.after["cancelled_order_ids"]),
            )
        )
        .scalars()
        .all()
    )
    assert len(audited) == 2 and all(a["reason"].startswith("pause:") for a in audited)
    entry = db_session.get(AuditLog, result.audit_id)
    assert entry.after["status"] == "paused" and entry.after["buys_cancelled"] == 2
    assert strategies.paused_from(db_session, s.row) == "paper"  # resume still works
    # Nothing is left for fill_pending to submit for this strategy; the position is kept.
    assert ledger.pending_orders_by_symbol(db_session, s.portfolio, s.row.id) == {}
    assert ledger.positions_by_symbol(db_session, s.portfolio, s.row.id) == {
        s.inst.symbol: Decimal(10)
    }

    # A queued SELL survives a pause. Resume, queue a close (flatten on a Saturday), pause.
    controls.resume(db_session, owner, s.row.key, ReasonBody(reason="back on"))
    flat = controls.flatten(
        db_session, owner, s.portfolio, s.row.key, ReasonBody(reason="queue the exit"), now=SATURDAY
    )
    assert flat.after["queued"] == 1  # deferred: the market is closed on SATURDAY
    again = controls.pause(
        db_session, owner, s.row.key, ReasonBody(reason="pause again"), s.portfolio, SATURDAY
    )
    assert again.after["sells_queued"] == 1 and again.after["buys_cancelled"] == 0
    assert "1 queued sell(s) left to fill" in again.detail
    sell_order = db_session.get(Order, uuid.UUID(flat.after["order_ids"][0]))
    assert sell_order.status == "new" and sell_order.side == "sell"
    shown = strategies.detail(db_session, owner, s.portfolio, s.row.key, settings).controls
    assert shown.pending_sells == 1 and shown.pending_buys == 0

    # 2: buys only, nothing held: flatten is offered.
    lone = _setup(db_session, as_of=SATURDAY)
    engine = _engine(db_session, lone, StubRisk(), now_fn=lambda: SATURDAY, defer_when_closed=True)
    assert engine.process(lone.row, [_buy(lone.inst.symbol, 4)]).pending == 1
    lone_owner = _owner_of(db_session, lone.portfolio)
    offered = strategies.detail(db_session, lone_owner, lone.portfolio, lone.row.key, settings)
    assert offered.positions_open == 0 and offered.controls.can_flatten
    assert offered.controls.pending_buys == 1


def test_curves_carry_a_range_rebased_series_on_the_benchmarks_base(db_session):
    """3: `rebased_pct` starts at 0 with the benchmark and ends on `stats.return_pct`;
    `return_pct` stays since inception."""
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    later = _engine(db_session, s, StubRisk(), now_fn=lambda: FRIDAY + timedelta(hours=1))
    assert later.process(s.row, [_buy(s.inst.symbol, 5)]).filled == 1
    s.row.config = {**s.row.config, "benchmark": s.inst.symbol}  # a benchmark with bars
    db_session.flush()
    now = SATURDAY
    for perf in (
        history.portfolio_equity(db_session, owner, s.portfolio, "1m", now),
        history.portfolio_equity(db_session, owner, s.portfolio, "all", now),
        history.strategy_performance(
            db_session, owner, s.portfolio, s.row, Decimal("10000"), "1m", now
        ),
        history.strategy_performance(
            db_session, owner, s.portfolio, s.row, Decimal("10000"), "all", now
        ),
    ):
        assert len(perf.points) >= 2, perf.scope
        assert perf.points[0].rebased_pct == 0
        assert perf.points[-1].rebased_pct == perf.stats.return_pct
        assert "first point of the range" in perf.basis and "since inception" in perf.basis
        if perf.benchmark is not None:
            assert perf.points[0].benchmark_pct == 0
    strategy = history.strategy_performance(
        db_session, owner, s.portfolio, s.row, Decimal("10000"), "all", now
    )
    assert strategy.benchmark == s.inst.symbol and strategy.points[0].benchmark_pct == 0
    # The two bases differ by the first point's since-inception return, as they should.
    first, last = strategy.points[0], strategy.points[-1]
    assert abs((last.return_pct - first.return_pct) - last.rebased_pct) < 0.011


def test_rows_say_which_market_and_timezone_and_summary_names_both_cash_figures(db_session):
    """4, 6 and 7."""
    from sova.knowledge import calendar

    assert calendar.timezone_of("US") == "America/New_York"
    assert calendar.timezone_of("NSE") == "Asia/Kolkata"
    assert calendar.timezone_of("CME_ENERGY") == "America/Chicago"  # not ET equities
    assert calendar.timezone_of("CRYPTO") is None and calendar.timezone_of("FX") is None
    assert calendar.timezone_of("NOPE") is None

    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    venue = ("US", "America/New_York")
    fill = rows.fills_page(db_session, owner).items[0]
    order = rows.orders_page(db_session, owner).items[0]
    lot = rows.lots_page(db_session, owner).items[0]
    decision = rows.decisions_page(db_session, owner).items[0]
    position = views.positions(db_session, owner, s.portfolio, now=SATURDAY).groups[0].rows[0]
    bars = views.bars(db_session, owner, s.inst.symbol, "TEST", "1d", "all", now=SATURDAY)
    detail = views.instrument(db_session, owner, s.inst.symbol, now=SATURDAY)
    for row in (fill, order, lot, decision, position, bars, detail):
        assert (row.market, row.exchange_tz) == venue, type(row).__name__
    s.inst.asset_class = "future"
    db_session.flush()
    energy = rows.fills_page(db_session, owner).items[0]
    assert (energy.market, energy.exchange_tz) == ("CME_ENERGY", "America/Chicago")
    s.inst.asset_class = "etf"
    db_session.flush()

    # 6: ledger cash and free cash are two named figures.
    summary = views.summary(db_session, owner, s.portfolio, now=SATURDAY)
    cash, free = Decimal(summary.cash.amount), Decimal(summary.cash_free.amount)
    assert cash - free == Decimal(summary.reserve.amount) == Decimal("20000.00")
    tree = views.treemap(db_session, owner, s.portfolio, now=SATURDAY)
    cash_node = next(c for c in tree.children if c.kind == "cash")
    assert cash_node.label == "Free cash (after the reserve)"
    assert Decimal(cash_node.value.amount) == free
    s.portfolio.reserved_capital = Decimal("999999")  # a reserve larger than the cash
    db_session.flush()
    assert views.summary(db_session, owner, s.portfolio, now=SATURDAY).cash_free.amount == "0.00"
    s.portfolio.reserved_capital = Decimal("20000")
    db_session.flush()

    # 7: the form limits come from the API and match what the body accepts.
    cli._ensure_base_allocation(db_session, s.portfolio, s.row, 10)
    db_session.flush()
    limits = views.allocations(db_session, owner, s.portfolio).bounds_limits
    assert (limits.profit_limit_pct.min, limits.profit_limit_pct.max) == (0.001, 999)
    assert (limits.loss_limit_pct.min, limits.loss_limit_pct.max) == (0.001, 100)
    assert (limits.min_pct.min, limits.max_pct.max, limits.step) == (0, 100, 0.001)
    expected = BoundsValues(min_pct=0, max_pct=20, loss_limit_pct=None, profit_limit_pct=None)

    def body(**kw):
        return BoundsBody(
            min_pct=0, max_pct=20, expected=expected, confirm=s.row.key, reason="edge", **kw
        )

    assert body(profit_limit_pct=limits.profit_limit_pct.max).profit_limit_pct == 999
    for over in ({"profit_limit_pct": 999.5}, {"loss_limit_pct": 100.5}):
        with pytest.raises(ValidationError):
            body(**over)


def test_prediction_activity_names_the_strategy_and_scored_calls_touch_the_desk(db_session):
    """5."""
    from sova.api.v1 import activity

    s = _setup(db_session, as_of=SATURDAY)
    now = datetime.now(UTC)
    mine = Prediction(
        claim=f"own call {s.nonce}",
        instrument_id=s.inst.id,
        strategy_id=s.row.id,
        direction="up",
        horizon_end=now + timedelta(days=1),
        confidence=Decimal("0.60"),
    )
    loose = Prediction(
        claim=f"agent call {s.nonce}",
        instrument_id=s.inst.id,
        direction="down",
        horizon_end=now + timedelta(days=1),
        confidence=Decimal("0.60"),
    )
    db_session.add_all([mine, loose])
    db_session.flush()
    mine.status, mine.scored_at = "scored", now + timedelta(seconds=1)
    mine.outcome, mine.brier = {"hit": True}, Decimal("0.16")
    db_session.flush()
    owner = access.resolve(db_session, None)
    items = {
        i.id: i
        for i in activity.collect(db_session, owner, now - timedelta(minutes=5))
        if i.refs.get("prediction") in (str(mine.id), str(loose.id))
    }
    registered = items[f"prediction.registered:{mine.id}"]
    assert registered.topics == ["calls", f"strategy:{s.row.key}"]
    assert registered.strategy == s.row.key
    assert items[f"prediction.registered:{loose.id}"].topics == ["calls"]
    scored = items[f"prediction.scored:{mine.id}"]
    assert scored.topics == ["calls", "desk", f"strategy:{s.row.key}"]


def test_a_reused_idempotency_key_is_refused_with_a_stable_prefix(db_session):
    """8."""
    s = _book(db_session)
    owner = _owner_of(db_session, s.portfolio)
    idem, route = _key(), f"POST /strategies/{s.row.key}/pause"
    body = ReasonBody(reason="first request")
    controls.idempotent(
        db_session,
        owner,
        idem,
        route,
        body,
        lambda: controls.pause(db_session, owner, s.row.key, body),
    )
    with pytest.raises(HTTPException) as reused:
        controls.idempotent(
            db_session, owner, idem, route, ReasonBody(reason="another one"), lambda: None
        )
    assert _status(reused) == 422
    assert reused.value.detail.startswith("idempotency_key_reused: ")
    assert "may have been applied" in reused.value.detail and "reload" in reused.value.detail
    assert controls.KEY_REUSED == "idempotency_key_reused"
