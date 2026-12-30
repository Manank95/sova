"""Core index funds: buy a few broad US funds and hold them (owner, 2026-12-28).

No opinion and no model. It is the yardstick with real paper fills: a strategy that cannot beat
simply owning the market, after its costs, has not earned its place. It buys what it does not
hold yet and otherwise trades only when a holding is far from its share: after a long run in one
fund, or when the owner gave the strategy more or less money.
"""

from __future__ import annotations

from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext

DEFAULTS = {
    "universe": ["QQQ", "VTI", "VOO"],
    "invest_pct": 98.0,  # of the strategy's money, in equal shares; the rest covers rounding
    "drift_pct": 20.0,  # rebalance a holding this far (relative) from its share
    "asset_class": "etf",
    "benchmark": "SPY",
}


@register
class CoreIndex(CodeStrategy):
    key = "core_index"
    name = "Core index funds: buys QQQ, VTI and VOO and holds them, to compare the others with"
    family = "long_term"
    markets = ["US"]
    default_config = DEFAULTS

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        funds = self.universe(ctx)
        share = float(self.cfg(ctx, "invest_pct")) / len(funds)
        held = {s: q for s, q in ctx.positions().items() if q > 0}
        prices = {s: bars[-1].close for s in funds if (bars := ctx.bars(s, 1, "1d"))}
        target = float(ctx.bucket()) * share / 100
        drift = float(self.cfg(ctx, "drift_pct"))
        out = []
        for symbol in funds:
            if symbol not in prices:
                continue
            if symbol not in held:
                action, why = "buy", "Buys the fund to hold it"
            elif target and abs(float(held[symbol] * prices[symbol]) / target - 1) * 100 > drift:
                action, why = "rebalance", f"Brings {symbol} back to its share of the money"
            else:
                continue
            out.append(
                SignalSpec(
                    symbol=symbol,
                    action=action,
                    strength=1.0,
                    horizon="months",
                    rationale=why,
                    size_pct_of_bucket=share,
                )
            )
        return out
