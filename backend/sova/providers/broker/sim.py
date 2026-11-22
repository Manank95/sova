"""Internal simulated paper broker (Phase 3 upgrade of the Phase 0 stub).

Fills at a reference price from `price_fn` plus slippage; refuses *market* orders
while the instrument's market is closed (calendar-driven, `sova.knowledge.calendar`)
unless `allow_closed` — backtests execute at historical session opens and set it;
charges fees per asset class (`FeeModel`); tracks cash and positions so
`get_account()` can report equity. Partial fills are off unless `partial_fill_ratio`
is set.

`price_fn` is `(symbol, at) -> Decimal | None`; the Phase 0 single-argument form
`(symbol) -> Decimal` is still accepted. `at` is the evaluation time (`now_fn()`),
so a backtest can price at a historical bar by injecting its clock.

Cash is shadow accounting for reporting only: the portfolio ledger in the DB is the
source of truth and the risk engine owns sizing, so the simulator does not refuse
orders for insufficient cash (cash may go negative; buying_power floors at 0).

The live gate is unchanged: `assert_paper_mode(request.mode)` runs first on every
order (ADR-0005).
"""

from __future__ import annotations

import inspect
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal

from sova.knowledge import calendar
from sova.providers.base import (
    BrokerAdapter,
    FillResult,
    OrderRequest,
    OrderResult,
    SourceCheck,
    assert_paper_mode,
)

PriceFn = Callable[[str, datetime], Decimal | None] | Callable[[str], Decimal | None]
ClassifyFn = Callable[[str], tuple[str, str]]

_CENT = Decimal("0.01")
_CRYPTO_QUOTES = {"USD", "USDT", "USDC", "BTC", "ETH", "EUR"}
_CRYPTO_RE = re.compile(r"^([A-Z0-9]{2,10})-([A-Z]{3,4})$")


def classify_symbol(symbol: str) -> tuple[str, str]:
    """Best-effort (asset_class, exchange) from Sova's canonical symbol conventions:
    'AAPL'/'BRK-B' equity, 'RELIANCE.NS' NSE, 'TCS.BO' BSE, 'CL=F' future,
    'EURUSD=X' forex, 'BTC-USD' crypto, '^GSPC' index. Callers holding an
    `instruments` row should pass its real values through `classify_fn` instead."""
    sym = (symbol or "").strip().upper()
    if sym.endswith("=F"):
        return "future", ""
    if sym.endswith("=X"):
        return "forex", ""
    if sym.startswith("^"):
        return "index", ""
    if sym.endswith(".NS"):
        return "equity", "NSE"
    if sym.endswith(".BO"):
        return "equity", "BSE"
    match = _CRYPTO_RE.match(sym)
    if match and match.group(2) in _CRYPTO_QUOTES:
        return "crypto", ""
    return "equity", ""


@dataclass(frozen=True)
class FeeSchedule:
    """Fee for one fill: per_order + bps of notional + per_unit x quantity, floored at
    `minimum`, rounded to cents."""

    per_order: Decimal = Decimal("0")
    bps: Decimal = Decimal("0")
    per_unit: Decimal = Decimal("0")
    minimum: Decimal = Decimal("0")

    def fee(self, quantity: Decimal, price: Decimal) -> Decimal:
        total = (
            self.per_order
            + quantity * price * self.bps / Decimal("10000")
            + self.per_unit * quantity
        )
        return max(total, self.minimum).quantize(_CENT, rounding=ROUND_HALF_UP)


# Documented defaults (override per portfolio via FeeModel(schedules=...)):
DEFAULT_FEES: dict[str, FeeSchedule] = {
    "equity": FeeSchedule(),  # US retail brokers: zero commission
    "etf": FeeSchedule(),
    "crypto": FeeSchedule(bps=Decimal("25")),  # Alpaca-style 0.25% taker fee
    "forex": FeeSchedule(),  # spread-based venues; slippage stands in for the spread
    "future": FeeSchedule(per_unit=Decimal("2.50")),  # ~retail commission + fees per contract
    "commodity": FeeSchedule(per_unit=Decimal("2.50")),
    # NSE delivery equity (INR, zero-brokerage discount broker): STT 0.1% each side,
    # stamp duty 0.015% on buys (amortised 0.75 bps/side), exchange + SEBI charges and
    # GST ≈0.4 bps, DP charge ≈₹16 per sell scrip (modelled per order). ≈0.23% round trip.
    "equity@NSE": FeeSchedule(bps=Decimal("11.5"), per_order=Decimal("16")),
    "equity@BSE": FeeSchedule(bps=Decimal("11.5"), per_order=Decimal("16")),
}


@dataclass
class FeeModel:
    schedules: dict[str, FeeSchedule] = field(default_factory=lambda: dict(DEFAULT_FEES))
    default: FeeSchedule = FeeSchedule()

    @classmethod
    def flat(cls, per_order: Decimal) -> FeeModel:
        """Phase 0 semantics: the same flat fee on every order regardless of asset class."""
        return cls(schedules={}, default=FeeSchedule(per_order=Decimal(per_order)))

    def fee(
        self, asset_class: str, quantity: Decimal, price: Decimal, exchange: str | None = None
    ) -> Decimal:
        """Venue-specific schedule (`"<asset_class>@<EXCHANGE>"`) wins over the asset-class
        default — Indian transaction taxes are the reason this exists (ledger B21)."""
        if exchange:
            venue = self.schedules.get(f"{asset_class}@{exchange.upper()}")
            if venue is not None:
                return venue.fee(quantity, price)
        return self.schedules.get(asset_class, self.default).fee(quantity, price)


def _adapt_price_fn(price_fn: PriceFn) -> Callable[[str, datetime], Decimal | None]:
    """Accept both `(symbol, at)` and the legacy `(symbol)` signature."""
    try:
        params = [
            p
            for p in inspect.signature(price_fn).parameters.values()
            if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        ]
    except (TypeError, ValueError):  # C callables without a signature: assume the new form
        return price_fn  # type: ignore[return-value]
    if len(params) >= 2 or any(p.kind == p.VAR_POSITIONAL for p in params):
        return price_fn  # type: ignore[return-value]
    return lambda symbol, _at: price_fn(symbol)  # type: ignore[call-arg]


def _aware(ts: datetime) -> datetime:
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts


def _order_id() -> str:
    return str(uuid.uuid4())


class SimulatedPaperBroker(BrokerAdapter):
    name = "sim"
    mode = "paper"

    def __init__(
        self,
        price_fn: PriceFn,
        slippage_bps: Decimal = Decimal("5"),
        fee_per_order: Decimal = Decimal("0"),
        *,
        fee_model: FeeModel | None = None,
        allow_closed: bool = False,
        now_fn: Callable[[], datetime] | None = None,
        classify_fn: ClassifyFn = classify_symbol,
        starting_cash: Decimal = Decimal("100000"),
        partial_fill_ratio: Decimal | None = None,
    ):
        self._price = _adapt_price_fn(price_fn)
        self._slippage_bps = Decimal(slippage_bps)
        if fee_model is None:
            fee_model = FeeModel.flat(fee_per_order) if fee_per_order else FeeModel()
        self._fees = fee_model
        self._allow_closed = allow_closed
        self._now = now_fn or (lambda: datetime.now(UTC))
        self._classify = classify_fn
        self._cash = Decimal(starting_cash)
        self._partial = Decimal(partial_fill_ratio) if partial_fill_ratio is not None else None
        self._positions: dict[str, Decimal] = {}
        self._last_price: dict[str, Decimal] = {}
        self.fees_paid = Decimal("0")

    # -------------------------------------------------------- engine-facing facts
    @property
    def supports_reference_price(self) -> bool:
        """The engine may hand this broker the price a deferred order should fill at."""
        return True

    @property
    def accepts_when_closed(self) -> bool:
        """Whether a market order may be submitted while the calendar says closed
        (only with `allow_closed`); the engine re-defers otherwise instead of taking a
        certain refusal."""
        return self._allow_closed

    @property
    def fee_model(self) -> FeeModel:
        return self._fees

    @property
    def slippage_bps(self) -> Decimal:
        return self._slippage_bps

    def estimate_fee(
        self,
        asset_class: str,
        quantity: Decimal,
        price: Decimal,
        exchange: str | None = None,
    ) -> Decimal:
        """What a fill of `quantity` at `price` would be charged — the engine sizes
        buys so notional + slippage + fee never dips into the owner's reserve."""
        if quantity <= 0:
            return Decimal("0")
        return self._fees.fee(asset_class, Decimal(quantity), Decimal(price), exchange=exchange)

    # ------------------------------------------------------------------ orders
    def submit_order(self, request: OrderRequest) -> OrderResult:
        assert_paper_mode(request.mode)
        reason = self._validate(request)
        if reason:
            return OrderResult(status="rejected", reason=reason)

        asset_class, exchange = self._classify(request.symbol)
        if asset_class == "index":
            return OrderResult(
                status="rejected",
                reason=f"{request.symbol} is an index, not tradeable (use an ETF or future)",
            )

        at = _aware(self._now())
        market = calendar.market_for(request.symbol, asset_class, exchange)
        given = request.reference_price  # a session open the engine already resolved
        if given is not None and request.reference_at is not None:
            at = _aware(request.reference_at)
        if given is None and not self._allow_closed and not calendar.is_open(market, at):
            if request.order_type == "market":
                return OrderResult(status="rejected", reason=self._closed_reason(market, at))
            # Limit orders rest until the session opens (no order book to fill them).
            return OrderResult(
                status="submitted",
                broker_order_id=_order_id(),
                reason=f"{market} closed; limit order resting",
            )

        ref = given if given is not None else self._price(request.symbol, at)
        if ref is None:
            return OrderResult(
                status="rejected",
                reason=f"no reference price for {request.symbol} at {at.isoformat()}",
            )
        ref = Decimal(ref)
        slip = ref * self._slippage_bps / Decimal("10000")
        buy = request.side == "buy"
        price = ref + slip if buy else ref - slip

        if request.order_type == "limit":
            marketable = price <= request.limit_price if buy else price >= request.limit_price
            if not marketable:
                return OrderResult(status="submitted", broker_order_id=_order_id())

        quantity = request.quantity
        if self._partial is not None and 0 < self._partial < 1:
            quantity = (request.quantity * self._partial).quantize(request.quantity)
            if quantity <= 0:
                return OrderResult(
                    status="submitted",
                    broker_order_id=_order_id(),
                    reason="partial fill model: nothing filled yet",
                )

        fee = self._fees.fee(asset_class, quantity, price, exchange=exchange)
        notional = quantity * price
        signed = quantity if buy else -quantity
        new_qty = self._positions.get(request.symbol, Decimal("0")) + signed
        if new_qty == 0:
            self._positions.pop(request.symbol, None)
        else:
            self._positions[request.symbol] = new_qty
        self._cash += (-notional if buy else notional) - fee
        self.fees_paid += fee
        self._last_price[request.symbol] = ref

        fill = FillResult(quantity=quantity, price=price, fee=fee, filled_at=at)
        status = "filled" if quantity == request.quantity else "partially_filled"
        return OrderResult(status=status, broker_order_id=_order_id(), fills=[fill])

    @staticmethod
    def _validate(request: OrderRequest) -> str | None:
        if request.side not in ("buy", "sell"):
            return f"unknown side {request.side!r}"
        if request.quantity <= 0:
            return "quantity must be positive"
        if request.order_type not in ("market", "limit"):
            return f"unsupported order type {request.order_type!r} (market|limit)"
        if request.order_type == "limit" and request.limit_price is None:
            return "limit order needs limit_price"
        return None

    @staticmethod
    def _closed_reason(market: str, at: datetime) -> str:
        text = f"{market} is closed at {at.isoformat(timespec='minutes')}"
        try:
            nxt = calendar.next_open(market, at).isoformat(timespec="minutes")
        except Exception:  # calendar gap; the refusal itself is what matters
            return text
        return f"{text}; next open {nxt}"

    # ----------------------------------------------------------------- account
    def get_positions(self) -> dict[str, Decimal]:
        return dict(self._positions)

    def get_account(self) -> dict[str, Decimal]:
        at = _aware(self._now())
        market_value = Decimal("0")
        for symbol, qty in self._positions.items():
            px = self._price(symbol, at)
            px = Decimal(px) if px is not None else self._last_price.get(symbol)
            if px is not None:
                market_value += qty * px
        return {
            "cash": self._cash,
            "equity": self._cash + market_value,
            "buying_power": max(self._cash, Decimal("0")),
        }

    def is_configured(self) -> bool:
        return True

    def check(self) -> SourceCheck:
        acct = self.get_account()
        hours = "ignored" if self._allow_closed else "enforced"
        return SourceCheck(
            self.name,
            True,
            f"in-process simulator; {len(self._positions)} positions, cash={acct['cash']} "
            f"equity={acct['equity']}; market hours {hours}",
        )
