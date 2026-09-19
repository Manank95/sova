"""Phase 0 import path, kept for back-compat. New code imports
`sova.providers.broker.sim` (or goes through `sova.providers.broker.build_broker`).

The class exported here is the Phase 3 simulator with ONE legacy default: market
hours are not enforced (`allow_closed=True`), because Phase 0 callers submit market
orders at wall-clock time with no calendar awareness. Pass `allow_closed=False`
explicitly for the calendar-enforced behaviour, or import from `sim`."""

from __future__ import annotations

from decimal import Decimal

from sova.providers.broker.sim import PriceFn
from sova.providers.broker.sim import SimulatedPaperBroker as _SimulatedPaperBroker


class SimulatedPaperBroker(_SimulatedPaperBroker):
    def __init__(
        self,
        price_fn: PriceFn,
        slippage_bps: Decimal = Decimal("5"),
        fee_per_order: Decimal = Decimal("0"),
        **kwargs,
    ):
        kwargs.setdefault("allow_closed", True)
        super().__init__(price_fn, slippage_bps, fee_per_order, **kwargs)


__all__ = ["SimulatedPaperBroker"]
