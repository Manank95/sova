"""Internal simulated paper broker. Phase 3 hardens fills (spread, partial
fills, market-hours); Phase 0 establishes the port contract and the live gate."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

from finclaude.providers.base import (
    BrokerAdapter,
    FillResult,
    OrderRequest,
    OrderResult,
    assert_paper_mode,
)


class SimulatedPaperBroker(BrokerAdapter):
    name = "sim"
    mode = "paper"

    def __init__(
        self,
        price_fn: Callable[[str], Decimal],
        slippage_bps: Decimal = Decimal("5"),
        fee_per_order: Decimal = Decimal("0"),
    ):
        self._price_fn = price_fn
        self._slippage_bps = slippage_bps
        self._fee = fee_per_order
        self._positions: dict[str, Decimal] = {}

    def submit_order(self, request: OrderRequest) -> OrderResult:
        assert_paper_mode(request.mode)
        if request.quantity <= 0:
            return OrderResult(status="rejected", reason="quantity must be positive")

        ref_price = self._price_fn(request.symbol)
        slip = ref_price * self._slippage_bps / Decimal("10000")
        price = ref_price + slip if request.side == "buy" else ref_price - slip

        if request.order_type == "limit" and request.limit_price is not None:
            marketable = (
                price <= request.limit_price
                if request.side == "buy"
                else price >= request.limit_price
            )
            if not marketable:
                return OrderResult(
                    status="submitted", broker_order_id=str(uuid.uuid4())
                )

        signed = request.quantity if request.side == "buy" else -request.quantity
        self._positions[request.symbol] = (
            self._positions.get(request.symbol, Decimal("0")) + signed
        )
        fill = FillResult(
            quantity=request.quantity,
            price=price,
            fee=self._fee,
            filled_at=datetime.now(UTC),
        )
        return OrderResult(
            status="filled", broker_order_id=str(uuid.uuid4()), fills=[fill]
        )

    def get_positions(self) -> dict[str, Decimal]:
        return dict(self._positions)
