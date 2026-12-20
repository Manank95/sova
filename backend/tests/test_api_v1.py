"""`/api/v1` (P5 M0): principal and sections, amount redaction, the desk reads and the
activity feed. HTTP tests only read; everything that writes runs on the rolled-back
`db_session` at the function level, so the shared dev database is never changed."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from sova.api.main import app
from sova.api.v1 import access, activity, desk, users
from sova.api.v1.schemas import AccessPatch, UserCreate
from sova.config import get_settings
from sova.models import UserAccess
from tests.conftest import requires_db

client = TestClient(app)


def _invite(session, owner, sections=()):
    email = f"family-{uuid.uuid4().hex[:8]}@example.test"
    result = users.create_user(
        session, owner, UserCreate(email=email, display_name="Family", reason="test invite")
    )
    if sections:
        users.update_access(
            session, owner, result.detail, AccessPatch(sections=list(sections), reason="grant")
        )
    return result.detail


@requires_db
def test_owner_reads_the_desk_over_http():
    me = client.get("/api/v1/me").json()
    assert me["is_admin"] and me["plan"] == "owner" and not me["hide_amounts"]
    assert {"performance", "controls", "access"} <= set(me["sections"])
    assert me["capabilities"]["chat"]["enabled"] is True

    summary = client.get("/api/v1/desk/summary")
    assert summary.status_code == 200
    assert summary.json()["equity"]["amount"] is not None

    board = client.get("/api/v1/strategies")
    assert board.status_code == 200 and all("key" in row for row in board.json())
    for path in ("/api/v1/desk/attention", "/api/v1/desk/timeline", "/api/v1/markets/sessions"):
        assert client.get(path).status_code == 200, path
    health = client.get("/api/v1/ops/health").json()
    assert {"worker", "llm", "running"} <= set(health)
    assert client.get("/api/v1/desk/timeline?date=nope").status_code == 400
    assert (
        client.get("/api/v1/me", headers={"X-Sova-View-As": str(uuid.uuid4())}).status_code == 404
    )
    assert client.get("/api/v1/me", headers={"X-Sova-View-As": "x"}).status_code == 400


@requires_db
def test_invited_user_sees_only_granted_sections_and_no_amounts(db_session):
    owner = access.resolve(db_session, None)
    user_id = _invite(db_session, owner, sections=("performance", "calls"))

    family = access.resolve(db_session, user_id)
    assert family.viewing_as and not family.is_admin
    assert family.sections == ("performance", "calls")
    assert family.plan == "family" and not family.capability("chat").enabled
    assert family.capability("intelligence").enabled
    assert access.money(family, Decimal("12.345"), "USD").amount is None
    assert access.money(owner, Decimal("12.345"), "USD").amount == "12.35"

    portfolio = access.portfolio_for(db_session, family)  # the view grant from the invite
    summary = desk.summary(db_session, family, portfolio)
    assert summary.equity.amount is None and summary.total_return_pct is not None
    assert all(
        row.exposure.amount is None for row in desk.strategy_board(db_session, family, portfolio)
    )
    assert all(
        not item.kind.startswith(("worker.", "job.", "llm."))
        for item in desk.attention(db_session, family, get_settings())
    )

    with pytest.raises(HTTPException) as denied:
        access.require_admin_write(family)
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException):
        access.require_section("portfolio")(family)
    assert access.require_section("calls")(family) is family
    with pytest.raises(HTTPException):
        access.require_capability("chat")(family)


@requires_db
def test_admin_only_areas_cannot_be_granted(db_session):
    owner = access.resolve(db_session, None)
    user_id = _invite(db_session, owner)
    with pytest.raises(HTTPException) as refused:
        users.update_access(
            db_session, owner, user_id, AccessPatch(sections=["controls"], reason="should fail")
        )
    assert refused.value.status_code == 422
    with pytest.raises(HTTPException):
        users.update_access(
            db_session, owner, user_id, AccessPatch(plan_key="owner", reason="refused")
        )

    result = users.update_access(
        db_session,
        owner,
        user_id,
        AccessPatch(
            hide_amounts=False,
            report_kinds=["long_term_screen"],
            overrides={"chat": {"enabled": True, "monthly_usd": 2}},
            reason="chat on with an allowance",
        ),
    )
    assert result.audit_id
    family = access.resolve(db_session, user_id)
    assert family.capability("chat").enabled and family.capability("chat").limits == {
        "monthly_usd": 2
    }
    assert not family.hide_amounts and family.report_kinds == ("long_term_screen",)

    # The database refuses an admin-only section even if the API check were bypassed.
    row = db_session.get(UserAccess, uuid.UUID(user_id))
    row.sections = ["ops"]
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.flush()


@requires_db
def test_activity_feed_pages_by_cursor_and_filters_by_principal(db_session):
    owner = access.resolve(db_session, None)
    now = datetime.now(UTC)

    first = activity.page(db_session, owner, None, limit=20, now=now)
    assert len(first.items) <= 20
    assert len({i.id for i in first.items}) == len(first.items)
    assert [i.at for i in first.items] == sorted(i.at for i in first.items)

    older = activity.encode_cursor(now - timedelta(days=2))
    nxt = activity.page(db_session, owner, older, limit=5, now=now)
    assert activity.decode_cursor(nxt.next_cursor) >= activity.decode_cursor(older)

    family = access.resolve(db_session, _invite(db_session, owner, sections=("calls",)))
    seen = activity.collect(db_session, family, now - timedelta(days=7))
    assert all(i.kind.startswith("prediction.") for i in seen)
    assert activity.timeline(db_session, owner, now.date().isoformat(), now=now) is not None
    assert isinstance(activity.running(db_session, now), list)


def _past(now, **delta):
    return activity.encode_cursor(now - timedelta(**delta))


@requires_db
def test_activity_cursor_always_moves_and_bad_cursors_are_refused(db_session):
    """A busy overlap window must not pin the cursor (the page used to be cut inside it,
    so `next_cursor` came back unchanged and newer rows were never delivered)."""
    owner = access.resolve(db_session, None)
    now = datetime.now(UTC)
    start = now - timedelta(hours=3)
    expected = {i.id for i in activity.collect(db_session, owner, start)}
    cursor, seen, pages = activity.encode_cursor(start), set(), 0
    while True:
        result = activity.page(db_session, owner, cursor, limit=1, now=now)
        seen |= {i.id for i in result.items}
        if result.next_cursor == cursor:
            break  # nothing newer
        assert activity.decode_cursor(result.next_cursor) > activity.decode_cursor(cursor)
        cursor, pages = result.next_cursor, pages + 1
        assert pages < 500
    assert expected <= seen  # even one item a page reaches the end

    assert activity.encode_cursor(now).endswith("Z")
    with pytest.raises(activity.BadCursor):
        activity.page(db_session, owner, "2026-12-20T02:15:00 00:00")  # an unencoded "+"
    assert client.get("/api/v1/activity?after=nonsense").status_code == 400


@requires_db
def test_trading_activity_needs_a_portfolio_grant_and_hides_sizing(db_session):
    owner = access.resolve(db_session, None)
    since = datetime.now(UTC) - timedelta(days=14)
    user_id = _invite(db_session, owner, sections=("performance", "positions"))
    family = access.resolve(db_session, user_id)

    granted = activity.collect(db_session, family, since)
    assert all(not i.kind.startswith(("run.", "audit", "prediction.")) for i in granted)
    # Amounts are hidden for this viewer: no decision reason (it quotes notional and sizing).
    assert all(i.detail == "" for i in granted if i.kind.startswith("decision."))

    ungranted = access.Principal(**{**family.__dict__, "portfolio_ids": ()})
    assert activity.collect(db_session, ungranted, since) == []
    assert all(
        i.kind != "orders.stale" for i in desk.attention(db_session, ungranted, get_settings())
    )

    performance_only = access.resolve(
        db_session, _invite(db_session, owner, sections=("performance",))
    )
    portfolio = access.portfolio_for(db_session, performance_only)
    summary = desk.summary(db_session, performance_only, portfolio)
    assert summary.positions_open is None and summary.calls_open is None
    for row in desk.strategy_board(db_session, performance_only, portfolio):
        assert row.last_decision is None and row.calls is None
        assert row.positions_open is None and row.pending_orders is None


def test_capability_overrides_are_typed():
    from pydantic import ValidationError

    for bad in ({"chat": True}, {"chat": {"enabled": "false"}}):
        with pytest.raises(ValidationError):
            AccessPatch(overrides=bad, reason="bad override")
    with pytest.raises(ValidationError):
        UserCreate(email="not-an-email", display_name="x", reason="bad email")


@requires_db
def test_token_mode_gates_v1_and_non_admin_is_refused():
    from sova.api.main import create_app

    settings = get_settings().model_copy(update={"api_auth": "token", "api_token": "t" * 32})
    gated = TestClient(create_app(settings))
    assert gated.get("/api/v1/me").status_code == 401
    assert gated.get("/api/v1/activity").status_code == 401
    assert (
        gated.get("/api/v1/me", headers={"Authorization": "Bearer " + "t" * 32}).status_code == 200
    )
