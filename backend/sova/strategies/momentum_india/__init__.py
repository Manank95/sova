"""Quant momentum India: the same 12-1 cross-sectional engine on NSE large caps
(`universes.yaml: nifty50`, Yahoo `<SYMBOL>.NS` instruments seeded as NSE/INR),
top-N equal weight, weekly rebalance after the NSE close, ^NSEI 200-day SMA
regime filter. Code only, family 'quant' (design §3 "Quant momentum India").

Currency: instruments are quoted in INR while the portfolio's base currency is USD.
The strategy emits shares of its bucket; the execution engine converts each INR
close to USD with the latest `USDINR=X` daily bar (`sova.execution.fx`) and FAILS
CLOSED - a name with no FX bar is rejected with an `fx_rate` check, never sized as
if INR were USD. `expected_currency='INR'` additionally drops any universe name that
is not seeded as an INR instrument (the engine would otherwise create it as USD).
"""

from __future__ import annotations

from sova.execution.registry import register
from sova.strategies._momentum_common import COMMON_DEFAULTS, CrossSectionalMomentum

DEFAULTS = {
    **COMMON_DEFAULTS,
    "universe_key": "nifty50",
    "regime_symbol": "^NSEI",
    "benchmark": "^NSEI",
    "expected_currency": "INR",
    "asset_class": "equity",
}


@register
class MomentumIndia(CrossSectionalMomentum):
    key = "momentum_india"
    name = "Quant momentum India (12-1 cross-sectional on NSE, top-N, NIFTY regime)"
    family = "quant"
    markets = ["NSE"]
    market = "NSE"
    default_config = DEFAULTS
