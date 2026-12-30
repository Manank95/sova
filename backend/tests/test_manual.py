"""The owner's manual account: trades at the live price, keeps its own cash, stores no prices,
and stays out of the fund's figures."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import sova
from sova.api.main import app
from sova.api.v1 import access, manual_routes, manual_views, users
from sova.api.v1.schemas import UserCreate
from sova.execution import corporate_actions, manual
from sova.execution import portfolio as pf
from sova.ingestion.marketdata import quotes as quotes_module
from sova.ingestion.marketdata.quotes import Quote, QuoteError, Quotes, UnknownSymbol
from sova.ingestion.marketdata.service import resolve_instrument
from sova.models import (
    AuditLog,
    Bar,
    Fill,
    Instrument,
    Order,
    Portfolio,
    PortfolioGrant,
    PortfolioSnapshot,
    Position,
)
from sova.worker import manual_jobs
from tests.conftest import requires_db

OPEN = datetime(2026, 12, 29, 16, 0, tzinfo=UTC)  # Tuesday, 11:00 in New York
CLOSED = datetime(2026, 12, 29, 23, 0, tzinfo=UTC)
NEXT_OPEN = datetime(2026, 12, 30, 14, 31, tzinfo=UTC)
D = Decimal
OWNER = str(uuid.uuid4())


def quote(symbol="ZZTEST", price="100", at=OPEN, **facts) -> Quote:
    base = {
        "currency": "USD",
        "source": "test",
        "name": "Test Company",
        "exchange": "NASDAQ",
        "asset_class": "equity",
        "previous_close": D("98"),
    }
    return Quote(symbol=symbol, price=D(price), at=at, **{**base, **facts})


@pytest.fixture
def book(db_session, monkeypatch):
    """A manual account of its own name, so the owner's real one is never touched."""
    monkeypatch.setattr(manual, "NAME", f"test-manual:{uuid.uuid4().hex[:8]}")
    monkeypatch.setattr(access, "MANUAL", manual.NAME)
    monkeypatch.setattr(users, "MANUAL", manual.NAME)
    owner = pf.ensure_owner(db_session)
    return manual.open_account(db_session, owner.id, D(10000), OPEN - timedelta(days=1))


def place(session, side="buy", q=None, now=OPEN, **ticket):
    q = q or quote(at=now)
    if "quantity" not in ticket and "amount" not in ticket:
        ticket["quantity"] = D(10)
    return manual.place(session, OWNER, manual.Ticket(q.symbol, side, **ticket), q, now)


# ------------------------------------------------------------------------------- quotes
def test_quotes_are_reused_briefly_and_asked_again_for_a_trade():
    now, asked = [0.0], []

    def source(symbol):
        asked.append(symbol)
        return quote(symbol, str(100 + len(asked)))

    service = Quotes(primary=source, backup=None, clock=lambda: now[0])
    assert service.get("aapl").price == service.get("AAPL").price == 101
    now[0] = 5
    assert service.get("AAPL").price == 101 and service.get("AAPL", fresh=True).price == 102
    now[0] = 30
    assert service.get("AAPL").price == 103


def test_a_failing_source_falls_back_and_an_unknown_symbol_does_not():
    def down(symbol):
        raise RuntimeError("throttled")

    def unknown(symbol):
        raise UnknownSymbol("no price was found")

    assert Quotes(primary=down, backup=lambda s: quote(s, "7")).get("AAPL").price == 7
    with pytest.raises(QuoteError, match="no live price"):
        Quotes(primary=down, backup=lambda s: None).get("AAPL")
    with pytest.raises(UnknownSymbol):
        Quotes(primary=unknown, backup=lambda s: quote(s)).get("NOPE")
    with pytest.raises(UnknownSymbol):
        Quotes(primary=down, backup=None).get("../etc")
    out = Quotes(primary=down, backup=None).many(["AAPL", "MSFT"])
    assert set(out) == {"AAPL", "MSFT"} and all(isinstance(v, QuoteError) for v in out.values())


# ------------------------------------------------------------------------------- trading
@requires_db
def test_a_market_order_fills_at_the_live_price_and_stores_the_trade_but_no_prices(
    db_session, book
):
    order, decision, inst, _ = place(db_session, note="Likes the product")
    fill = db_session.execute(select(Fill).where(Fill.order_id == order.id)).scalar_one()
    assert (order.status, decision.status, order.mode) == ("filled", "executed", "paper")
    assert (fill.price, fill.quantity, fill.fee) == (100, 10, 0)  # no slippage added
    assert decision.decided_by_kind == "user" and decision.reason == "Likes the product"
    assert "ZZTEST 100 USD" in decision.risk_checks[0]["detail"]
    assert manual.cash(db_session, book) == 9000
    # Not tracked: no job fetches bars or news for it, and none were written.
    assert inst.is_active is False
    assert (
        db_session.execute(
            select(func.count()).select_from(Bar).where(Bar.instrument_id == inst.id)
        ).scalar_one()
        == 0
    )


@requires_db
def test_an_amount_buys_what_it_covers_with_the_fee_and_india_trades_whole_shares(db_session, book):
    btc = quote("ZZT-USD", "50000", asset_class="crypto", exchange="CRYPTO")
    order, *_ = place(db_session, q=btc, amount=D(10000))
    spent = 10000 - manual.cash(db_session, book)
    assert D("9999.9") < spent <= 10000 and order.quantity < D("0.2")  # 0.25 % fee inside it
    place(db_session, "sell", q=btc, quantity=order.quantity)
    nse = quote("ZZTEST.NS", "1000", currency="INR", exchange="NSE", at=OPEN)
    with pytest.raises(manual.ManualError, match="whole shares"):
        place(db_session, q=nse, quantity=D("1.5"))


@requires_db
def test_it_refuses_what_the_account_cannot_do(db_session, book):
    refused = [
        ({"quantity": D(101)}, "you have 10,000.00"),
        ({"side": "sell"}, "you hold 0"),
        ({"quantity": D(1), "amount": D(1)}, "not both"),
        ({"order_type": "limit"}, "limit price"),
        ({"side": "sell", "order_type": "stop", "stop_price": D(105)}, "already past"),
        ({"q": quote("ZZIDX", asset_class=None)}, "only stocks, funds and crypto"),
        ({"q": quote("ZZT.TO", exchange=None, currency="CAD")}, "no trading hours"),
        ({"q": quote(at=OPEN - timedelta(minutes=45))}, "last traded 45 minutes ago"),
        ({"shown_price": D(95)}, "the price moved from 95 to 100"),
    ]
    for ticket, why in refused:
        with pytest.raises(manual.ManualError, match=why):
            place(db_session, **ticket)
    orders = select(func.count()).select_from(Order).where(Order.portfolio_id == book.id)
    assert db_session.execute(orders).scalar_one() == 0


@requires_db
def test_orders_wait_for_the_open_and_for_their_price(db_session, book):
    late = quote(at=OPEN + timedelta(hours=5))
    market, *_ = place(db_session, q=late, now=CLOSED)
    limit, *_ = place(
        db_session, q=late, now=CLOSED, order_type="limit", limit_price=D(90), quantity=D(20)
    )
    assert market.status == limit.status == "new"
    with pytest.raises(manual.ManualError, match="after your waiting buys"):
        place(db_session, q=late, now=CLOSED, quantity=D(80))  # 1,000 + 1,800 are kept
    assert manual.due_symbols(db_session, CLOSED) == []
    assert manual.due_symbols(db_session, NEXT_OPEN) == ["ZZTEST"]
    # The first look after the open still sees yesterday's close: nothing fills on it.
    assert manual.work_orders(db_session, {"ZZTEST": late}, NEXT_OPEN)["filled"] == []
    manual.work_orders(db_session, {"ZZTEST": quote(price="104", at=NEXT_OPEN)}, NEXT_OPEN)
    assert (market.status, limit.status) == ("filled", "new")
    later = NEXT_OPEN + timedelta(minutes=9)
    manual.work_orders(db_session, {"ZZTEST": quote(price="89", at=later)}, later)
    assert limit.status == "filled"
    assert manual.cash(db_session, book) == 10000 - 1040 - 1780


@requires_db
def test_a_stop_sells_when_the_price_falls_and_shares_are_promised_once(db_session, book):
    place(db_session)
    stop, *_ = place(db_session, "sell", order_type="stop", stop_price=D(95))
    with pytest.raises(manual.ManualError, match="already in waiting sells"):
        place(db_session, "sell", quantity=D(1))
    soon = OPEN + timedelta(minutes=5)
    assert not manual.work_orders(db_session, {"ZZTEST": quote(price="96", at=soon)}, soon)[
        "filled"
    ]
    manual.work_orders(db_session, {"ZZTEST": quote(price="94", at=soon)}, soon)
    assert stop.status == "filled" and manual.cash(db_session, book) == 9940


@requires_db
def test_a_buy_that_gapped_up_overnight_is_cut_to_the_cash_there_is(db_session, book):
    order, *_ = place(db_session, q=quote(at=CLOSED), now=CLOSED, quantity=D(100))
    manual.work_orders(db_session, {"ZZTEST": quote(price="125", at=NEXT_OPEN)}, NEXT_OPEN)
    assert order.status == "filled" and order.quantity == 80
    assert manual.cash(db_session, book) == 0


@requires_db
def test_a_waiting_order_can_be_taken_back_once(db_session, book):
    order, *_ = place(db_session, order_type="limit", limit_price=D(90))
    manual.cancel(db_session, OWNER, str(order.id), OPEN)
    assert order.status == "cancelled"
    with pytest.raises(manual.NotNow, match="already cancelled"):
        manual.cancel(db_session, OWNER, str(order.id), OPEN)
    with pytest.raises(LookupError):
        manual.cancel(db_session, OWNER, str(uuid.uuid4()), OPEN)


@requires_db
def test_a_split_reaches_a_holding_sova_does_not_track(db_session, book):
    _, _, inst, _ = place(db_session)
    assert inst.id in {i.id for i in corporate_actions.candidates(db_session)}
    day = (OPEN + timedelta(days=1)).date()
    corporate_actions.apply_split(db_session, inst, day, D(2), now=OPEN + timedelta(days=1))
    assert manual.held(db_session, book, inst.id) == 20


# ------------------------------------------------------- found by review (2026-12-30)
@requires_db
def test_a_holding_stays_sellable_once_the_fund_meets_the_same_symbol(db_session, book):
    _, _, inst, _ = place(db_session)
    found = resolve_instrument(db_session, "ZZTEST")  # as the engine or a strategy would
    assert found.id == inst.id and found.is_active and "manual_only" not in found.meta
    # A second row from before the fix does not hide the holding either.
    db_session.add(Instrument(symbol="ZZTEST", exchange="", asset_class="equity", currency="USD"))
    found.is_active = False
    db_session.flush()
    order, *_ = place(db_session, "sell")
    assert order.status == "filled"


@requires_db
def test_an_outage_uses_the_backup_and_only_yahoo_can_call_a_symbol_unknown(monkeypatch):
    import yfinance

    class Down(Exception):
        yahoo_reason = None

    class Unknown(Exception):
        yahoo_reason = "No data found, symbol may be delisted"

    def ticker(error):
        def history(self, **kw):
            assert kw["raise_errors"] is True
            raise error

        return type("T", (), {"__init__": lambda self, s: None, "history": history})

    monkeypatch.setattr(yfinance, "Ticker", ticker(Down()))
    assert Quotes(backup=lambda s: quote(s, "7")).get("AAPL").price == 7
    monkeypatch.setattr(yfinance, "Ticker", ticker(Unknown()))
    with pytest.raises(UnknownSymbol):
        Quotes(backup=lambda s: quote(s, "7")).get("NOPE")


@requires_db
def test_cash_does_not_move_with_the_exchange_rate(db_session, book, monkeypatch):
    rate = [D("0.01")]
    monkeypatch.setattr(manual.FxCache, "require", lambda self, ccy: (rate[0], "test"))
    monkeypatch.setattr(manual_views.FxCache, "require", lambda self, ccy: (rate[0], "test"))
    morning = datetime(2026, 12, 29, 5, 0, tzinfo=UTC)  # 10:30 in Mumbai
    nse = quote("ZZTEST.NS", "1000", currency="INR", exchange="NSE", at=morning)
    place(db_session, q=nse, now=morning, quantity=D(100))
    left = manual.cash(db_session, book)
    rate[0] = D("0.02")
    assert manual.cash(db_session, book) == left < 9000
    shown = _view(db_session, {"ZZTEST.NS": nse}, morning)
    assert shown.holdings[0].gain.amount == "1000.00"  # all of it from the rupee
    assert D(shown.gain.amount) == 1000 + D(shown.realized.amount)


@requires_db
def test_a_gap_up_leaves_other_orders_their_cash_and_keeps_to_the_amount(db_session, book):
    late = quote(at=CLOSED)
    place(db_session, q=late, now=CLOSED, order_type="limit", limit_price=D(50), amount=D(5000))
    order, decision, *_ = place(db_session, q=late, now=CLOSED, amount=D(4000))
    found = {"ZZTEST": quote(price="150", at=NEXT_OPEN)}
    manual.work_orders(db_session, found, NEXT_OPEN)
    assert order.status == "filled" and D(3999) < decision.notional <= 4000
    free = manual.cash(db_session, book) - manual.spoken_for(
        manual.working_orders(db_session, book)
    )
    assert free >= 1000


@requires_db
def test_all_that_a_split_left_can_be_sold(db_session, book):
    _, _, inst, _ = place(db_session)
    day = (OPEN + timedelta(days=1)).date()
    third = D(1) / D(3)
    corporate_actions.apply_split(db_session, inst, day, third, now=OPEN + timedelta(days=1))
    left = manual.held(db_session, book, inst.id)
    with pytest.raises(manual.ManualError, match="steps of"):
        place(db_session, "sell", quantity=left - D("0.00001"))
    order, *_ = place(db_session, "sell", quantity=left)
    assert order.status == "filled" and manual.held(db_session, book, inst.id) == 0


@requires_db
def test_the_owners_picks_are_not_searchable(db_session, book):
    from fastapi import HTTPException

    from sova.api.v1 import portfolio as fund
    from sova.api.v1 import search

    place(db_session)
    assert search._instruments(db_session, "ZZTEST", 5) == []
    with pytest.raises(HTTPException):
        fund.resolve_instrument(db_session, "ZZTEST", None)


@requires_db
def test_an_order_at_its_own_price_can_wait_on_a_quiet_name(db_session, book):
    old = quote(at=OPEN - timedelta(hours=2))
    order, *_ = place(db_session, q=old, order_type="limit", limit_price=D(120))
    assert order.status == "new"  # its price is met, but by a trade two hours old
    view = manual_views.quote_view(db_session, access.resolve(db_session, None), old, OPEN)
    assert view.tradable and "last traded 2 hours ago" in view.stale


@requires_db
def test_every_coin_pays_the_fee_and_a_worthless_one_has_no_price(db_session, book):
    coin = quote("S-USD", "10", asset_class="crypto", exchange="CRYPTO")
    order, *_ = place(db_session, q=coin, quantity=D(100))
    fee = select(Fill.fee).where(Fill.order_id == order.id)
    assert db_session.execute(fee).scalar_one() == D("2.50")
    assert quotes_module._decimal(3e-9) is None


def test_orders_wait_while_the_splits_of_their_symbol_cannot_be_read(monkeypatch):
    monkeypatch.setattr(manual_jobs, "_SPLITS_READ", {})
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        if len(calls) == 1:
            raise RuntimeError("down")
        return []

    @contextmanager
    def scope():
        yield None

    monkeypatch.setattr(corporate_actions, "fetch_splits", fetch)
    monkeypatch.setattr(manual_jobs, "session_scope", scope)
    monkeypatch.setattr(manual, "account", lambda session: None)
    assert manual_jobs._splits_done("ZZTEST") is False
    assert manual_jobs._splits_done("ZZTEST") is True and manual_jobs._splits_done("ZZTEST")
    assert calls == ["ZZTEST", "ZZTEST"]  # once a day after it worked
    assert manual_jobs._splits_done("BTC-USD") and len(calls) == 2


# -------------------------------------------------------------------------------- views
def _view(session, found, now=OPEN):
    return manual_views.account_view(session, access.resolve(session, None), found, now)


@requires_db
def test_the_account_is_shown_at_live_prices(db_session, book):
    place(db_session)
    before = _view(db_session, {"ZZTEST": quote(price="110")})
    holding = before.holdings[0]
    assert (before.value.amount, before.gain.amount, before.gain_pct) == ("10100.00", "100.00", 1.0)
    assert (holding.price.amount, holding.price_source, holding.gain_pct) == ("110.00", "live", 10)
    assert holding.day.amount == "100.00"  # bought in this session: from the price paid
    tomorrow = _view(
        db_session,
        {"ZZTEST": quote(price="112", at=NEXT_OPEN, previous_close=D(110))},
        NEXT_OPEN,
    )
    assert tomorrow.day.amount == "20.00"  # held overnight: from the previous close
    dark = _view(db_session, {"ZZTEST": QuoteError("no live price right now")})
    assert dark.holdings[0].price_source == "cost" and dark.holdings[0].day is None
    assert dark.notes == ["ZZTEST: no live price right now"]


@requires_db
def test_trades_list_what_a_sale_made(db_session, book):
    p = access.resolve(db_session, None)
    place(db_session)
    later = OPEN + timedelta(hours=1)
    place(db_session, "sell", q=quote(price="103", at=later), now=later, quantity=D(4))
    sell, buy = manual_views.trades(db_session, p).items
    assert (sell.side, sell.price.amount, sell.amount.amount) == ("sell", "103.00", "412.00")
    assert sell.gain.amount == "12.00" and buy.gain is None and buy.note == ""


@requires_db
def test_one_total_a_day_and_none_while_a_price_is_missing(db_session, book):
    place(db_session)
    assert "no live price" in manual.store_daily_value(db_session, {}, CLOSED)["skipped"]
    found = {"ZZTEST": quote(price="105")}
    assert manual.store_daily_value(db_session, found, CLOSED) == {"stored": True}
    assert "already" in manual.store_daily_value(db_session, found, CLOSED)["skipped"]
    rows = db_session.execute(
        select(PortfolioSnapshot)
        .where(PortfolioSnapshot.portfolio_id == book.id)
        .order_by(PortfolioSnapshot.ts)
    ).scalars()
    assert [(r.equity, r.positions) for r in rows] == [(10000, {}), (10050, {})]


# ---------------------------------------------------------------------------- isolation
@requires_db
def test_the_fund_never_sees_it(db_session, book):
    main = pf.ensure_default_portfolio(db_session)
    before = pf.cash(db_session, main)
    place(db_session)
    owner = access.resolve(db_session, None)
    assert book.id not in owner.portfolio_ids and access.portfolio_for(db_session, owner) is main
    assert pf.cash(db_session, main) == before
    email = f"{uuid.uuid4().hex[:8]}@test.local"
    body = UserCreate(email=email, display_name="Guest", plan_key="family", reason="test user")
    guest = uuid.UUID(users.create_user(db_session, owner, body).detail)
    granted = db_session.execute(
        select(PortfolioGrant.portfolio_id).where(PortfolioGrant.user_id == guest)
    ).scalars()
    assert book.id not in set(granted)


# --------------------------------------------------------------------------------- http
@pytest.fixture
def web(db_session, book, monkeypatch):
    """The routes on this test's session, with live prices that a test can set."""

    @contextmanager
    def scope():
        with db_session.begin_nested():
            yield db_session

    now = datetime.now(UTC)
    coin = quote("ZZT-USD", "200", at=now, asset_class="crypto", exchange="CRYPTO")
    service = Quotes(primary=lambda s: coin, backup=None)
    owner = access.resolve(db_session, None)
    monkeypatch.setattr(manual_routes, "session_scope", scope)
    monkeypatch.setattr(manual_routes, "quotes", lambda: service)
    app.dependency_overrides[access.principal] = lambda: owner
    yield TestClient(app)
    app.dependency_overrides.pop(access.principal, None)


@requires_db
def test_an_order_over_http_is_placed_once_per_key_and_audited(db_session, book, web):
    body = {"symbol": "zzt-usd", "side": "buy", "amount": "1000", "shown_price": "200"}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    assert web.post("/api/v1/manual/orders", json=body).status_code == 400  # no key
    first = web.post("/api/v1/manual/orders", json=body, headers=key)
    again = web.post("/api/v1/manual/orders", json=body, headers=key)
    assert first.status_code == 201 and first.json()["after"]["status"] == "filled"
    assert again.json()["replayed"] is True
    count = select(func.count()).select_from(Position).where(Position.portfolio_id == book.id)
    assert db_session.execute(count).scalar_one() == 1
    entry = db_session.get(AuditLog, first.json()["audit_id"])
    assert (entry.actor_kind, entry.action) == ("user", "manual.order_placed")
    shown = web.get("/api/v1/manual").json()
    assert shown["holdings"][0]["symbol"] == "ZZT-USD" and shown["any_market_open"] is True
    ticket = web.get("/api/v1/manual/quote", params={"symbol": "ZZT-USD"}).json()
    assert ticket["tradable"] is True and ticket["held"] == shown["holdings"][0]["quantity"]
    assert len(web.get("/api/v1/manual/trades").json()["items"]) == 1
    assert len(web.get("/api/v1/manual/values").json()) == 1


@requires_db
def test_a_retry_gets_its_answer_even_when_prices_are_down(db_session, book, web, monkeypatch):
    body = {"symbol": "ZZT-USD", "side": "buy", "quantity": "1"}
    key = {"Idempotency-Key": uuid.uuid4().hex}
    first = web.post("/api/v1/manual/orders", json=body, headers=key)

    def down(symbol):
        raise RuntimeError("down")

    dark = Quotes(primary=down, backup=None)
    monkeypatch.setattr(manual_routes, "quotes", lambda: dark)
    again = web.post("/api/v1/manual/orders", json=body, headers=key)
    assert (first.status_code, again.json()["replayed"]) == (201, True)
    other = {"Idempotency-Key": uuid.uuid4().hex}
    assert web.post("/api/v1/manual/orders", json=body, headers=other).status_code == 503


@requires_db
def test_bad_numbers_and_refusals_are_plain_answers(db_session, book, web):
    def send(**body):
        body = {"symbol": "ZZT-USD", "side": "buy", **body}
        return web.post(
            "/api/v1/manual/orders", json=body, headers={"Idempotency-Key": uuid.uuid4().hex}
        )

    for bad in ("0", "-1", "NaN", "Infinity", "1e30"):
        assert send(quantity=bad).status_code == 422
    refusal = send(amount="20000", side="sell")
    assert refusal.status_code == 422 and refusal.json()["detail"].startswith("manual: you hold 0")
    assert send(quantity="1", shown_price="150").status_code == 409


@requires_db
def test_only_the_owner_reaches_it(db_session, book, web):
    guest = access.resolve(db_session, None)
    guest = access.Principal(**{**guest.__dict__, "is_admin": False})
    app.dependency_overrides[access.principal] = lambda: guest
    for path in ("", "/quote?symbol=ZZT-USD", "/trades", "/values"):
        assert web.get(f"/api/v1/manual{path}").status_code == 403
    body = {"symbol": "ZZT-USD", "side": "buy", "quantity": "1"}
    assert web.post("/api/v1/manual/orders", json=body).status_code == 403


def test_no_tool_and_no_proposal_can_trade_it():
    """Chat, MCP clients and agents act only through the registry and the proposal actions."""
    from sova.api.v1.proposals import ACTIONS
    from sova.tools.registry import TOOLS

    assert set(ACTIONS) == {"pause", "resume", "flatten", "set_target", "theme_merge"}
    assert not [name for name in TOOLS if "manual" in name or "place" in name or "buy" in name]
    for path in (Path(sova.__file__).parent / "tools", Path(sova.__file__).parent / "chat"):
        for source in path.rglob("*.py"):
            text = source.read_text()
            assert "execution.manual" not in text and "manual_routes" not in text, source


@requires_db
def test_it_opens_once_with_a_sane_amount(db_session, book):
    owner = db_session.get(Portfolio, book.id).owner_id
    with pytest.raises(manual.NotNow, match="already open"):
        manual.open_account(db_session, owner, D(5000), OPEN)
    with pytest.raises(manual.ManualError, match="starting amount"):
        manual.open_account(db_session, owner, D(1), OPEN)
    assert (
        db_session.execute(select(Instrument.id).where(Instrument.symbol == "ZZTEST")).first()
        is None
    )
