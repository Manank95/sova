"""Broker adapters: Alpaca paper (httpx.MockTransport, no network) and the
in-process simulator. No DB access. The live gate must raise on every path."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest

from sova.cli import main
from sova.config import Settings
from sova.providers.base import LiveTradingLockedError, OrderRequest
from sova.providers.broker import BROKERS, build_broker, default_broker_name
from sova.providers.broker.alpaca_paper import (
    PAPER_HOST,
    TERMINAL_STATUSES,
    AlpacaAuthError,
    AlpacaError,
    AlpacaPaperBroker,
    map_order_status,
)
from sova.providers.broker.sim import (
    FeeModel,
    FeeSchedule,
    SimulatedPaperBroker,
    classify_symbol,
)

KEY, SECRET = "PKTESTKEYID", "test-secret-value-never-printed"
OPEN_AT = datetime(2026, 9, 18, 15, 0, tzinfo=UTC)  # Friday 11:00 ET, NYSE open
CLOSED_AT = datetime(2026, 9, 19, 15, 0, tzinfo=UTC)  # Saturday


class Recorder:
    """MockTransport handler: records requests, replays canned (status, body) routes."""

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        route = self.routes.get((request.method, request.url.path))
        if route is None:
            return httpx.Response(404, json={"message": "no route"})
        if callable(route):
            return route(request)
        status, body = route
        return httpx.Response(status, json=body)


def make_broker(routes, base_url=f"https://{PAPER_HOST}", key=KEY, secret=SECRET):
    rec = Recorder(routes)
    client = httpx.Client(transport=httpx.MockTransport(rec))
    return AlpacaPaperBroker(key, secret, base_url, client=client), rec


def order_payload(**over):
    base = {
        "id": "ord-1",
        "status": "accepted",
        "symbol": "AAPL",
        "qty": "5",
        "filled_qty": "0",
        "filled_avg_price": None,
        "filled_at": None,
        "side": "buy",
        "type": "market",
        "time_in_force": "day",
    }
    base.update(over)
    return base


ACCOUNT = {
    "status": "ACTIVE",
    "currency": "USD",
    "cash": "98000.5",
    "equity": "101234.56",
    "buying_power": "196001",
    "account_number": "PA0000000",
}


# ------------------------------------------------------------------ live gate
@pytest.mark.parametrize(
    "url",
    [
        "https://api.alpaca.markets",
        "https://api.alpaca.markets/paper-api.alpaca.markets",
        "https://paper-api.alpaca.markets.evil.example",
        "https://evil.example/?u=paper-api.alpaca.markets",
        "https://localhost:8000",
        "paper-api.alpaca.markets",
        "",
    ],
)
def test_alpaca_gate_rejects_non_paper_hosts(url):
    with pytest.raises(LiveTradingLockedError):
        AlpacaPaperBroker(KEY, SECRET, url)


def test_alpaca_gate_accepts_paper_host_canonicalises_url_and_hides_keys():
    broker = AlpacaPaperBroker(KEY, SECRET, f"https://{PAPER_HOST}/v2")
    assert broker.base_url == f"https://{PAPER_HOST}"
    assert KEY not in repr(broker) and SECRET not in repr(broker)
    with pytest.raises(ValueError):  # keys in headers must not travel in clear text
        AlpacaPaperBroker(KEY, SECRET, f"http://{PAPER_HOST}")


def test_alpaca_settings_pointing_at_live_host_cannot_build_broker():
    settings = Settings(
        alpaca_api_key=KEY, alpaca_api_secret=SECRET, alpaca_base_url="https://api.alpaca.markets"
    )
    with pytest.raises(LiveTradingLockedError):
        build_broker(settings, "alpaca_paper")


def test_alpaca_live_mode_raises_before_any_request():
    broker, rec = make_broker({("POST", "/v2/orders"): (200, order_payload(status="filled"))})
    with pytest.raises(LiveTradingLockedError):
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), mode="live"))
    assert rec.calls == []


# --------------------------------------------------------------------- orders
def test_alpaca_filled_market_order_maps_fill_and_sends_keys_in_headers_only():
    broker, rec = make_broker(
        {
            ("POST", "/v2/orders"): (
                200,
                order_payload(
                    status="filled",
                    filled_qty="5",
                    filled_avg_price="187.25",
                    filled_at="2026-09-18T15:00:01.123456789Z",
                ),
            )
        }
    )
    result = broker.submit_order(OrderRequest("AAPL", "buy", Decimal("5")))
    assert result.status == "filled"
    assert result.broker_order_id == "ord-1"
    assert result.reason is None
    (fill,) = result.fills
    assert (fill.quantity, fill.price, fill.fee) == (Decimal("5"), Decimal("187.25"), Decimal("0"))
    assert fill.filled_at == datetime(2026, 9, 18, 15, 0, 1, 123456, tzinfo=UTC)

    (req,) = rec.calls
    assert req.headers["APCA-API-KEY-ID"] == KEY
    assert req.headers["APCA-API-SECRET-KEY"] == SECRET
    assert KEY not in str(req.url) and SECRET not in str(req.url)
    assert json.loads(req.content) == {
        "symbol": "AAPL",
        "qty": "5",
        "side": "buy",
        "type": "market",
        "time_in_force": "day",
    }


def test_alpaca_accepted_limit_order_is_submitted_without_fills():
    broker, rec = make_broker(
        {("POST", "/v2/orders"): (200, order_payload(status="accepted", type="limit"))}
    )
    result = broker.submit_order(
        OrderRequest(
            "BRK-B", "sell", Decimal("2"), order_type="limit", limit_price=Decimal("450.10")
        )
    )
    assert result.status == "submitted" and result.fills == []
    assert "accepted" in result.reason
    body = json.loads(rec.calls[0].content)
    assert body["symbol"] == "BRK.B"  # share class dash -> dot
    assert body["type"] == "limit" and body["limit_price"] == "450.10"
    assert body["time_in_force"] == "day" and body["side"] == "sell"


def test_alpaca_partial_fill_reports_partially_filled_with_the_cumulative_fill():
    broker, _ = make_broker(
        {
            ("POST", "/v2/orders"): (
                200,
                order_payload(status="partially_filled", filled_qty="3", filled_avg_price="10.5"),
            )
        }
    )
    result = broker.submit_order(OrderRequest("AAPL", "buy", Decimal("5")))
    assert result.status == "partially_filled"
    assert result.fills[0].quantity == Decimal("3") and "partially_filled" in result.reason


def test_alpaca_http_refusals_and_terminal_statuses_map_to_rejected():
    broker, _ = make_broker(
        {("POST", "/v2/orders"): (403, {"code": 40310000, "message": "insufficient buying power"})}
    )
    result = broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1000000")))
    assert result.status == "rejected" and "insufficient buying power" in result.reason

    broker, _ = make_broker({("POST", "/v2/orders"): (422, {"message": "qty must be > 0"})})
    assert (
        "qty must be > 0" in broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"))).reason
    )

    broker, _ = make_broker({("POST", "/v2/orders"): (200, order_payload(status="canceled"))})
    result = broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert result.status == "cancelled" and "canceled" in result.reason

    broker, _ = make_broker({("POST", "/v2/orders"): (200, order_payload(status="rejected"))})
    assert broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"))).status == "rejected"


def test_alpaca_status_mapping_table():
    assert map_order_status("filled") == "filled"
    assert map_order_status("partially_filled") == "partially_filled"
    for status in ("new", "accepted", "pending_new", "held", "done_for_day", "pending_cancel"):
        assert map_order_status(status) == "submitted", status
    for status in ("canceled", "cancelled", "expired", "replaced"):
        assert map_order_status(status) == "cancelled", status
    assert map_order_status("rejected") == "rejected"
    assert map_order_status("some_future_state") == "submitted"  # never fakes a fill
    assert TERMINAL_STATUSES == {"filled", "cancelled", "rejected"}


def test_alpaca_get_order_polls_the_order_and_maps_cumulative_fills():
    filled = order_payload(
        id="ord-9",
        status="filled",
        filled_qty="5",
        filled_avg_price="187.25",
        filled_at="2026-09-18T15:00:01Z",
    )
    partial = order_payload(
        id="ord-9", status="partially_filled", filled_qty="2", filled_avg_price="187.10"
    )
    broker, rec = make_broker({("GET", "/v2/orders/ord-9"): (200, filled)})
    result = broker.get_order("ord-9")
    assert result.status == "filled" and result.broker_order_id == "ord-9"
    (fill,) = result.fills
    assert (fill.quantity, fill.price, fill.fee) == (Decimal("5"), Decimal("187.25"), Decimal("0"))
    assert fill.filled_at == datetime(2026, 9, 18, 15, 0, 1, tzinfo=UTC)
    (req,) = rec.calls
    assert req.method == "GET" and req.url.path == "/v2/orders/ord-9"
    assert req.headers["APCA-API-KEY-ID"] == KEY and KEY not in str(req.url)

    broker, _ = make_broker({("GET", "/v2/orders/ord-9"): (200, partial)})
    result = broker.get_order("ord-9")
    assert result.status == "partially_filled" and result.fills[0].quantity == Decimal("2")

    broker, _ = make_broker(
        {("GET", "/v2/orders/ord-9"): (200, order_payload(id="ord-9", status="expired"))}
    )
    result = broker.get_order("ord-9")
    assert result.status == "cancelled" and result.fills == [] and "expired" in result.reason

    broker, _ = make_broker({("GET", "/v2/orders/nope"): (404, {"message": "order not found"})})
    with pytest.raises(AlpacaError) as excinfo:
        broker.get_order("nope")
    assert excinfo.value.status_code == 404  # unknown id is an error, never a fake reject

    # path segment is escaped: an id can never smuggle a different route
    broker, rec = make_broker({})
    with pytest.raises(AlpacaError):
        broker.get_order("../account")
    assert rec.calls[0].url.raw_path == b"/v2/orders/..%2Faccount"


def test_alpaca_list_open_orders():
    rows = [
        order_payload(id="a", status="accepted", symbol="AAPL"),
        order_payload(
            id="b",
            status="partially_filled",
            symbol="BRK.B",
            filled_qty="1",
            filled_avg_price="450",
        ),
        "garbage",
    ]
    broker, rec = make_broker({("GET", "/v2/orders"): (200, rows)})
    open_orders = broker.list_open_orders()
    assert [(sym, r.broker_order_id, r.status) for sym, r in open_orders] == [
        ("AAPL", "a", "submitted"),
        ("BRK-B", "b", "partially_filled"),
    ]
    assert rec.calls[0].url.params["status"] == "open"
    broker, _ = make_broker({("GET", "/v2/orders"): (500, {"message": "oops"})})
    with pytest.raises(AlpacaError):
        broker.list_open_orders()


def test_alpaca_never_follows_redirects_even_on_an_injected_client():
    """A 307 to the live host must not carry the keys anywhere: the redirect is not
    followed (even though the injected client was built to follow them) and the
    gate raises."""

    def to_live(_request):
        return httpx.Response(
            307, headers={"location": "https://api.alpaca.markets/v2/orders"}, json={}
        )

    rec = Recorder({("POST", "/v2/orders"): to_live, ("GET", "/v2/account"): to_live})
    client = httpx.Client(transport=httpx.MockTransport(rec), follow_redirects=True)
    broker = AlpacaPaperBroker(KEY, SECRET, client=client)
    assert client.follow_redirects is False  # disabled on the injected client
    with pytest.raises(LiveTradingLockedError):
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert len(rec.calls) == 1 and rec.calls[0].url.host == PAPER_HOST
    # check() must never raise, but it must also never follow: it reports the gate
    chk = broker.check()
    assert not chk.ok and "redirect" in chk.detail
    assert all(c.url.host == PAPER_HOST for c in rec.calls) and len(rec.calls) == 2

    # a redirect within the paper host is still not followed (plain error, no keys leak)
    def to_paper(_request):
        return httpx.Response(301, headers={"location": f"https://{PAPER_HOST}/v2/orders/"})

    broker, rec = make_broker({("POST", "/v2/orders"): to_paper})
    with pytest.raises(AlpacaError) as excinfo:
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert not isinstance(excinfo.value, LiveTradingLockedError) and len(rec.calls) == 1


def test_alpaca_base_url_is_read_only_and_pinned_to_the_paper_host():
    broker, _ = make_broker({})
    assert broker.base_url == f"https://{PAPER_HOST}"
    with pytest.raises(AttributeError):
        broker.base_url = "https://api.alpaca.markets"
    assert broker.base_url == f"https://{PAPER_HOST}"
    assert broker.accepts_when_closed is True  # Alpaca queues after-hours orders itself
    assert broker.estimate_fee("etf", Decimal("10"), Decimal("100")) == 0  # commission-free


def test_alpaca_rejects_non_us_equities_and_bad_requests_without_calling_the_api():
    broker, rec = make_broker({})
    for symbol in ("BTC-USD", "CL=F", "EURUSD=X", "RELIANCE.NS", "^GSPC"):
        result = broker.submit_order(OrderRequest(symbol, "buy", Decimal("1")))
        assert result.status == "rejected" and "US equities/ETFs" in result.reason, symbol
    assert broker.submit_order(OrderRequest("AAPL", "buy", Decimal("0"))).status == "rejected"
    assert broker.submit_order(OrderRequest("AAPL", "hold", Decimal("1"))).status == "rejected"
    assert (
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), order_type="stop")).status
        == "rejected"
    )
    assert (
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), order_type="limit")).status
        == "rejected"
    )
    assert rec.calls == []


def test_alpaca_server_error_raises_and_unconfigured_raises_auth_error():
    broker, _ = make_broker({("GET", "/v2/account"): (503, {"message": "maintenance"})})
    with pytest.raises(AlpacaError) as excinfo:
        broker.get_account()
    assert excinfo.value.status_code == 503

    unconfigured, rec = make_broker({}, key="", secret="")
    with pytest.raises(AlpacaAuthError):
        unconfigured.get_positions()
    assert rec.calls == []


# ---------------------------------------------------------------- check/account
def test_alpaca_check_distinguishes_ok_auth_network_and_unconfigured():
    ok, _ = make_broker({("GET", "/v2/account"): (200, ACCOUNT)})
    chk = ok.check()
    assert chk.ok and chk.configured and chk.name == "alpaca_paper"
    assert "ACTIVE" in chk.detail and "101234.56" in chk.detail
    assert "PA0000000" not in chk.detail  # account number is not surfaced

    for code in (401, 403):
        denied, _ = make_broker({("GET", "/v2/account"): (code, {"message": "forbidden."})})
        chk = denied.check()
        assert not chk.ok and chk.configured and "auth failed" in chk.detail, code

    def boom(_request):
        raise httpx.ConnectError("connection refused")

    down, _ = make_broker({("GET", "/v2/account"): boom})
    chk = down.check()
    assert not chk.ok and "unreachable" in chk.detail and "ConnectError" in chk.detail

    flaky, _ = make_broker({("GET", "/v2/account"): (503, {"message": "maintenance"})})
    assert "HTTP 503" in flaky.check().detail

    blank, rec = make_broker({("GET", "/v2/account"): (200, ACCOUNT)}, key="", secret="")
    chk = blank.check()
    assert not chk.ok and not chk.configured and rec.calls == []


def test_alpaca_failures_never_leak_credentials():
    def boom(_request):
        raise httpx.ConnectError("connection refused")

    broker, _ = make_broker(
        {("GET", "/v2/account"): boom, ("POST", "/v2/orders"): (500, {"message": "oops"})}
    )
    detail = broker.check().detail
    assert KEY not in detail and SECRET not in detail
    with pytest.raises(AlpacaError) as excinfo:
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert KEY not in str(excinfo.value) and SECRET not in str(excinfo.value)


def test_alpaca_positions_and_account_parsing():
    broker, rec = make_broker(
        {
            ("GET", "/v2/positions"): (
                200,
                [
                    {"symbol": "AAPL", "qty": "10", "side": "long"},
                    {"symbol": "BRK.B", "qty": "-3", "side": "short"},
                    {"symbol": "TSLA", "qty": "2", "side": "short"},
                    {"symbol": "BAD", "qty": None},
                ],
            ),
            ("GET", "/v2/account"): (200, ACCOUNT),
        }
    )
    assert broker.get_positions() == {
        "AAPL": Decimal("10"),
        "BRK-B": Decimal("-3"),
        "TSLA": Decimal("-2"),
    }
    account = broker.get_account()
    assert account == {
        "cash": Decimal("98000.5"),
        "equity": Decimal("101234.56"),
        "buying_power": Decimal("196001"),
    }
    assert all(req.method == "GET" for req in rec.calls)

    empty, _ = make_broker({("GET", "/v2/positions"): (200, [])})
    assert empty.get_positions() == {}


# ------------------------------------------------------------------ simulator
def _flat(price: str):
    return lambda _symbol, _at: Decimal(price)


def test_sim_refuses_market_orders_while_closed_unless_allow_closed():
    closed = SimulatedPaperBroker(price_fn=_flat("100"), now_fn=lambda: CLOSED_AT)
    result = closed.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert result.status == "rejected"
    assert "US is closed" in result.reason and "next open 2026-09-21" in result.reason
    assert closed.get_positions() == {}

    # crypto trades 24/7 -> no refusal on a Saturday
    assert closed.submit_order(OrderRequest("BTC-USD", "buy", Decimal("0.1"))).status == "filled"

    # a limit order while closed rests instead of being refused (and does not fill)
    resting = closed.submit_order(
        OrderRequest("AAPL", "buy", Decimal("1"), order_type="limit", limit_price=Decimal("200"))
    )
    assert resting.status == "submitted" and resting.fills == []
    assert "AAPL" not in closed.get_positions()

    open_ = SimulatedPaperBroker(price_fn=_flat("100"), now_fn=lambda: OPEN_AT)
    assert open_.submit_order(OrderRequest("AAPL", "buy", Decimal("1"))).status == "filled"

    allowed = SimulatedPaperBroker(
        price_fn=_flat("100"), now_fn=lambda: CLOSED_AT, allow_closed=True
    )
    result = allowed.submit_order(OrderRequest("AAPL", "buy", Decimal("1")))
    assert result.status == "filled"
    assert result.fills[0].filled_at == CLOSED_AT  # stamped with the injected clock
    # the engine asks before submitting into a closed market
    assert closed.accepts_when_closed is False and allowed.accepts_when_closed is True


def test_sim_price_fn_gets_evaluation_time_and_legacy_single_arg_form_still_works():
    seen = []

    def price(symbol, at):
        seen.append((symbol, at))
        return Decimal("50")

    broker = SimulatedPaperBroker(price_fn=price, now_fn=lambda: OPEN_AT)
    broker.submit_order(OrderRequest("MSFT", "buy", Decimal("2")))
    assert seen == [("MSFT", OPEN_AT)]

    legacy = SimulatedPaperBroker(price_fn=lambda _s: Decimal("50"), now_fn=lambda: OPEN_AT)
    assert legacy.submit_order(OrderRequest("MSFT", "buy", Decimal("2"))).status == "filled"

    unpriced = SimulatedPaperBroker(price_fn=lambda _s, _at: None, now_fn=lambda: OPEN_AT)
    result = unpriced.submit_order(OrderRequest("MSFT", "buy", Decimal("2")))
    assert result.status == "rejected" and "no reference price" in result.reason


def test_sim_fee_model_per_asset_class_and_legacy_flat_fee():
    def price(symbol, _at):
        return Decimal("50000") if symbol == "BTC-USD" else Decimal("100")

    broker = SimulatedPaperBroker(
        price_fn=price, slippage_bps=Decimal("0"), allow_closed=True, now_fn=lambda: OPEN_AT
    )
    assert broker.submit_order(OrderRequest("AAPL", "buy", Decimal("10"))).fills[0].fee == 0
    crypto = broker.submit_order(OrderRequest("BTC-USD", "buy", Decimal("1")))
    assert crypto.fills[0].fee == Decimal("125.00")  # 25 bps of 50,000
    # the engine sizes off the same schedule the fill will be charged with
    assert broker.estimate_fee("crypto", Decimal("1"), Decimal("50000")) == Decimal("125.00")
    assert broker.estimate_fee("equity", Decimal("10"), Decimal("100")) == 0
    assert broker.estimate_fee("crypto", Decimal("0"), Decimal("50000")) == 0
    assert broker.fee_model.fee("future", Decimal("2"), Decimal("1")) == Decimal("5.00")
    assert broker.slippage_bps == Decimal("0")
    future = broker.submit_order(OrderRequest("CL=F", "buy", Decimal("2")))
    assert future.fills[0].fee == Decimal("5.00")  # 2.50 per contract
    assert broker.fees_paid == Decimal("130.00")

    custom = FeeModel(
        schedules={
            "equity": FeeSchedule(per_order=Decimal("1"), bps=Decimal("10"), minimum=Decimal("3"))
        }
    )
    priced = SimulatedPaperBroker(
        price_fn=_flat("100"), slippage_bps=Decimal("0"), fee_model=custom, allow_closed=True
    )
    # 1 + 10*100*10bps = 2.00, floored to the 3.00 minimum
    assert priced.submit_order(OrderRequest("AAPL", "buy", Decimal("10"))).fills[0].fee == 3

    flat = SimulatedPaperBroker(
        price_fn=_flat("100"), fee_per_order=Decimal("0.75"), allow_closed=True
    )
    assert flat.submit_order(OrderRequest("BTC-USD", "buy", Decimal("1"))).fills[0].fee == Decimal(
        "0.75"
    )


def test_sim_account_tracks_cash_positions_and_equity():
    broker = SimulatedPaperBroker(
        price_fn=_flat("100"),
        slippage_bps=Decimal("0"),
        allow_closed=True,
        starting_cash=Decimal("10000"),
    )
    assert broker.get_account() == {
        "cash": Decimal("10000"),
        "equity": Decimal("10000"),
        "buying_power": Decimal("10000"),
    }
    broker.submit_order(OrderRequest("AAPL", "buy", Decimal("10")))
    account = broker.get_account()
    assert account["cash"] == Decimal("9000") and account["equity"] == Decimal("10000")
    assert broker.get_positions() == {"AAPL": Decimal("10")}

    broker.submit_order(OrderRequest("AAPL", "sell", Decimal("10")))
    assert broker.get_positions() == {}  # flat positions drop out
    assert broker.get_account()["cash"] == Decimal("10000")

    chk = broker.check()
    assert chk.ok and chk.name == "sim" and "market hours ignored" in chk.detail


def test_sim_partial_fill_model_is_off_by_default_and_opt_in():
    full = SimulatedPaperBroker(price_fn=_flat("10"), allow_closed=True)
    assert full.submit_order(OrderRequest("AAPL", "buy", Decimal("10"))).status == "filled"

    partial = SimulatedPaperBroker(
        price_fn=_flat("10"), allow_closed=True, partial_fill_ratio=Decimal("0.5")
    )
    result = partial.submit_order(OrderRequest("AAPL", "buy", Decimal("10")))
    assert result.status == "partially_filled" and result.fills[0].quantity == Decimal("5")
    assert partial.get_positions() == {"AAPL": Decimal("5")}


def test_sim_rejects_indices_and_bad_requests_and_live_mode_raises():
    broker = SimulatedPaperBroker(price_fn=_flat("100"), allow_closed=True)
    assert "index" in broker.submit_order(OrderRequest("^GSPC", "buy", Decimal("1"))).reason
    assert broker.submit_order(OrderRequest("AAPL", "buy", Decimal("0"))).status == "rejected"
    assert (
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), order_type="stop")).status
        == "rejected"
    )
    assert (
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), order_type="limit")).status
        == "rejected"
    )
    with pytest.raises(LiveTradingLockedError):
        broker.submit_order(OrderRequest("AAPL", "buy", Decimal("1"), mode="live"))
    assert broker.get_positions() == {}


def test_classify_symbol_conventions():
    assert classify_symbol("AAPL") == ("equity", "")
    assert classify_symbol("BRK-B") == ("equity", "")
    assert classify_symbol("RELIANCE.NS") == ("equity", "NSE")
    assert classify_symbol("TCS.BO") == ("equity", "BSE")
    assert classify_symbol("CL=F") == ("future", "")
    assert classify_symbol("EURUSD=X") == ("forex", "")
    assert classify_symbol("BTC-USD") == ("crypto", "")
    assert classify_symbol("^NSEI") == ("index", "")


# -------------------------------------------------------------- factory + CLI
def test_build_broker_default_name_and_legacy_import_path():
    blank = Settings(alpaca_api_key="", alpaca_api_secret="")
    keyed = Settings(
        alpaca_api_key=KEY, alpaca_api_secret=SECRET, alpaca_base_url=f"https://{PAPER_HOST}"
    )
    assert default_broker_name(blank) == "sim"
    assert default_broker_name(keyed) == "alpaca_paper"
    assert set(BROKERS) == {"sim", "alpaca_paper"}

    sim = build_broker(blank, "sim")
    assert isinstance(sim, SimulatedPaperBroker) and sim.name == "sim"
    # no price_fn wired -> orders are refused clearly, never filled at a made-up price
    result = sim.submit_order(OrderRequest("BTC-USD", "buy", Decimal("1")))  # 24/7 market
    assert result.status == "rejected" and "no reference price" in result.reason

    alpaca = build_broker(keyed, "alpaca_paper")
    assert isinstance(alpaca, AlpacaPaperBroker) and alpaca.is_configured()
    with pytest.raises(ValueError):
        build_broker(blank, "robinhood")

    from sova.providers.broker.paper import SimulatedPaperBroker as Legacy

    assert issubclass(Legacy, SimulatedPaperBroker)
    legacy = Legacy(price_fn=lambda _s: Decimal("100"), now_fn=lambda: CLOSED_AT)
    assert legacy.submit_order(OrderRequest("AAPL", "buy", Decimal("1"))).status == "filled"


def test_cli_broker_subcommands_run_against_the_simulator(capsys):
    assert main(["broker", "check", "--broker", "sim"]) == 0
    out = capsys.readouterr().out
    assert "broker: sim" in out and "OK" in out and "in-process simulator" in out

    assert main(["broker", "account", "--broker", "sim"]) == 0
    out = capsys.readouterr().out
    assert "cash" in out and "equity" in out and "buying_power" in out

    assert main(["broker", "positions", "--broker", "sim"]) == 0
    assert "no open positions" in capsys.readouterr().out


def test_nse_venue_fee_schedule_models_indian_transaction_taxes():
    """Ledger B21: an NSE delivery fill pays STT/stamp/exchange charges (~11.5 bps + a DP
    charge) even though plain 'equity' is commission-free; the venue key wins."""
    from sova.providers.broker.sim import DEFAULT_FEES, FeeModel

    fees = FeeModel()
    us = fees.fee("equity", Decimal("10"), Decimal("100"))
    nse = fees.fee("equity", Decimal("10"), Decimal("100"), exchange="nse")
    assert us == Decimal("0")
    assert nse == (Decimal("1000") * Decimal("11.5") / Decimal("10000") + Decimal("16")).quantize(
        Decimal("0.01")
    )
    assert "equity@NSE" in DEFAULT_FEES and "equity@BSE" in DEFAULT_FEES
    # an unknown venue falls back to the asset-class default
    assert fees.fee("equity", Decimal("10"), Decimal("100"), exchange="LSE") == Decimal("0")
