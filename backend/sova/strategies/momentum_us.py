"""Quant momentum US: 12-1 cross-sectional momentum over a fixed liquid US
universe (S&P sector ETFs + mega/large caps, `universes.yaml: us_momentum_core`),
top-N equal weight, weekly rebalance, SPY 200-day SMA regime filter. Code only,
family 'quant' (design §3 "Quant momentum US"). Sizing in USD is the engine's job;
this module only says what to hold and at what share of the bucket.

Shared rules and every parameter live in `_momentum_common.CrossSectionalMomentum`;
see docs/strategies/momentum-us-india.md for defaults, sweep ranges and limitations.
"""

from __future__ import annotations

from sova.execution.registry import register
from sova.strategies._momentum_common import COMMON_DEFAULTS, CrossSectionalMomentum

DEFAULTS = {
    **COMMON_DEFAULTS,
    "universe_key": "us_momentum_core",
    "regime_symbol": "SPY",
    "benchmark": "SPY",
    "expected_currency": "USD",
    "asset_class": "equity",
}


@register
class MomentumUS(CrossSectionalMomentum):
    key = "momentum_us"
    name = "Quant momentum US (12-1 cross-sectional, top-N equal weight, SPY regime)"
    family = "quant"
    markets = ["US"]
    market = "US"
    default_config = DEFAULTS
