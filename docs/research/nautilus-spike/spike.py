"""Sova P3 nautilus spike (v2): ~2y daily bars -> SMA(20/50) crossover, long-only,
through nautilus_trader BacktestEngine + SimulatedExchange.

Runs inside the nt-spike Docker image (host glibc 2.26 cannot import the wheel):
    docker run --rm -v /tmp/nt-spike:/work nt-spike:1.231.0 python /work/spike.py [opts]

Data path mirrors Sova's `bars` table: Decimal OHLCV + a session-start `ts`,
converted to nautilus `Bar` objects with ts_event stamped at session CLOSE.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

T0 = time.perf_counter()
from nautilus_trader.backtest.engine import BacktestEngine  # noqa: E402
from nautilus_trader.backtest.models import FillModel, FixedFeeModel, LatencyModel  # noqa: E402
from nautilus_trader.config import (  # noqa: E402
    BacktestEngineConfig,
    LoggingConfig,
    RiskEngineConfig,
    StrategyConfig,
)
from nautilus_trader.core.datetime import dt_to_unix_nanos  # noqa: E402
from nautilus_trader.indicators import SimpleMovingAverage  # noqa: E402
from nautilus_trader.model.data import Bar, BarType, QuoteTick  # noqa: E402
from nautilus_trader.model.enums import AccountType, OmsType, OrderSide, TimeInForce  # noqa: E402
from nautilus_trader.model.identifiers import InstrumentId, Symbol, TraderId, Venue  # noqa: E402
from nautilus_trader.model.instruments import CurrencyPair, Equity  # noqa: E402
from nautilus_trader.model.objects import Currency, Money, Price, Quantity  # noqa: E402
from nautilus_trader.persistence.wranglers import BarDataWrangler  # noqa: E402
from nautilus_trader.trading.strategy import Strategy  # noqa: E402

T_IMPORT = time.perf_counter() - T0

# venue MIC -> (tz, close hh, close mm); None = 24h market, bar closes at ts + 1 day
SESSION_CLOSE = {"ARCX": ("America/New_York", 16, 0), "XNAS": ("America/New_York", 16, 0),
                 "XNYS": ("America/New_York", 16, 0), "XNSE": ("Asia/Kolkata", 15, 30),
                 "CRYPTO": None, "FX": None}
SESSION_OPEN = {"ARCX": ("America/New_York", 9, 30), "XNAS": ("America/New_York", 9, 30),
                "XNYS": ("America/New_York", 9, 30), "XNSE": ("Asia/Kolkata", 9, 15),
                "CRYPTO": None, "FX": None}


def rows_to_open_quotes(rows, instrument, venue: str) -> list[QuoteTick]:
    """Synthetic L1 quote at each session OPEN (bid=ask=open). Lets a market order placed
    on bar t's close be matched at bar t+1's open instead of at t's close. +1s so it sorts
    strictly after the previous close event and after any in-flight order becomes due."""
    sess = SESSION_OPEN[venue]
    q = Decimal(1).scaleb(-instrument.price_precision)
    out = []
    for r in rows:
        ts = pd.Timestamp(r["ts"])
        if sess is None:
            open_ts = ts.tz_convert("UTC").normalize()
        else:
            tz, hh, mm = sess
            open_ts = (ts.tz_convert(tz).normalize() + pd.Timedelta(hours=hh, minutes=mm)).tz_convert("UTC")
        ns = dt_to_unix_nanos(open_ts + pd.Timedelta(seconds=1))
        px = Price(r["open"].quantize(q, rounding=ROUND_HALF_UP), instrument.price_precision)
        size = Quantity(Decimal(10_000_000), instrument.size_precision)
        out.append(QuoteTick(instrument.id, px, px, size, size, ns, ns))
    return out


# ----------------------------------------------------------------------------- data bridge
def sova_instrument(symbol: str, venue: str, asset_class: str, currency: str, price_precision: int):
    """`instruments` row -> nautilus Instrument. Nautilus wants MIC venue, tick size, lot size,
    precisions and (for pairs) base/quote currencies up front; our table has none of those."""
    tick = Decimal(1).scaleb(-price_precision)
    iid = InstrumentId(Symbol(symbol), Venue(venue))
    if asset_class in ("equity", "etf"):
        return Equity(instrument_id=iid, raw_symbol=Symbol(symbol), currency=Currency.from_str(currency),
                      price_precision=price_precision, price_increment=Price(tick, price_precision),
                      lot_size=Quantity.from_int(1), ts_event=0, ts_init=0)
    if asset_class in ("crypto", "forex"):
        base, quote = symbol.split("/")
        size_prec = 6 if asset_class == "crypto" else 0
        return CurrencyPair(instrument_id=iid, raw_symbol=Symbol(symbol),
                            base_currency=Currency.from_str(base), quote_currency=Currency.from_str(quote),
                            price_precision=price_precision, size_precision=size_prec,
                            price_increment=Price(tick, price_precision),
                            size_increment=Quantity(Decimal(1).scaleb(-size_prec), size_prec),
                            ts_event=0, ts_init=0)
    raise SystemExit(f"unsupported asset class {asset_class}")


def load_sova_like_rows(csv_path: str) -> list[dict]:
    """Emulate rows from Sova's `bars` table: Decimal OHLCV, ts = session start (tz-aware)."""
    df = pd.read_csv(csv_path, index_col="ts")
    idx = pd.to_datetime(df.index, utc=True)
    rows = []
    for ts, r in zip(idx, df.itertuples(index=False)):
        if any(math.isnan(x) for x in (r.open, r.high, r.low, r.close)):
            continue
        rows.append({"ts": ts.to_pydatetime(),
                     "open": Decimal(str(r.open)), "high": Decimal(str(r.high)),
                     "low": Decimal(str(r.low)), "close": Decimal(str(r.close)),
                     "volume": Decimal(str(int(r.volume))) if not math.isnan(r.volume) else Decimal(0)})
    return rows


def rows_to_nautilus_bars(rows, bar_type, instrument, venue: str) -> list[Bar]:
    """Decimal -> Price/Quantity at instrument precision; session-start ts -> session-close ts."""
    sess = SESSION_CLOSE[venue]
    q = Decimal(1).scaleb(-instrument.price_precision)
    bars = []
    for r in rows:
        ts = pd.Timestamp(r["ts"])
        if sess is None:
            close_ts = ts.tz_convert("UTC").normalize() + pd.Timedelta(days=1)
        else:
            tz, hh, mm = sess
            close_ts = (ts.tz_convert(tz).normalize() + pd.Timedelta(hours=hh, minutes=mm)).tz_convert("UTC")
        ns = dt_to_unix_nanos(close_ts)
        px = lambda d: Price(d.quantize(q, rounding=ROUND_HALF_UP), instrument.price_precision)  # noqa: E731
        o, h, l, c = (px(r[k]) for k in ("open", "high", "low", "close"))  # noqa: E741
        # nautilus asserts high>=max(open,close) and low<=min(open,close); vendor data violates this
        h = max(h, o, c); l = min(l, o, c)  # noqa: E741
        bars.append(Bar(bar_type=bar_type, open=o, high=h, low=l, close=c,
                        volume=Quantity(r["volume"], instrument.size_precision), ts_event=ns, ts_init=ns))
    return bars


# ----------------------------------------------------------------------------- strategy
class SmaCrossConfig(StrategyConfig, frozen=True):
    instrument_id: InstrumentId
    bar_type: BarType
    fast: int = 20
    slow: int = 50
    invest_pct: float = 0.95
    flatten_on_stop: bool = True
    execute_on_next_open: bool = False  # hold intents at close, submit on the next session-open quote


class SmaCrossLongOnly(Strategy):
    """Long when SMA(fast) > SMA(slow), flat otherwise. Market orders placed on bar close."""

    def __init__(self, config: SmaCrossConfig) -> None:
        super().__init__(config)
        self.fast = SimpleMovingAverage(config.fast)
        self.slow = SimpleMovingAverage(config.slow)
        self.instrument = None
        self.quote = None
        self.audit = {"signals": [], "fills": [], "positions": []}
        self.equity_curve: list[tuple[int, float]] = []  # (ts_event, mark-to-market equity)
        self.pending: list = []  # intents decided at bar close, executed on the next open quote

    def on_start(self) -> None:
        self.instrument = self.cache.instrument(self.config.instrument_id)
        self.quote = self.instrument.quote_currency
        self.register_indicator_for_bars(self.config.bar_type, self.fast)
        self.register_indicator_for_bars(self.config.bar_type, self.slow)
        self.subscribe_bars(self.config.bar_type)
        if self.config.execute_on_next_open:
            self.subscribe_quote_ticks(self.config.instrument_id)

    def _submit(self, fn) -> None:
        if self.config.execute_on_next_open:
            self.pending.append(fn)
        else:
            fn()

    def on_quote_tick(self, tick) -> None:
        # Synthetic session-open quote: the exchange book is already at the open, so market
        # orders submitted here fill at open +/- one tick. Mirrors Sova's next-open convention.
        pending, self.pending = self.pending, []
        for fn in pending:
            fn()

    def _equity(self, bar: Bar) -> float:
        """Nautilus has no daily equity series; build it: cash + qty * close."""
        acct = self.portfolio.account(self.config.instrument_id.venue)
        cash = acct.balance_total(self.quote).as_double()
        qty = 0.0
        for pos in self.cache.positions_open(instrument_id=self.config.instrument_id):
            qty += pos.signed_qty
        return cash + qty * bar.close.as_double()

    def on_bar(self, bar: Bar) -> None:
        self.equity_curve.append((bar.ts_event, self._equity(bar)))
        if not self.indicators_initialized():
            return
        iid = self.config.instrument_id
        if self.pending:  # an intent from the previous close is still waiting for the open quote
            return
        if self.fast.value > self.slow.value and self.portfolio.is_flat(iid):
            acct = self.portfolio.account(iid.venue)
            cash = acct.balance_free(self.quote).as_double()
            raw = cash * self.config.invest_pct / bar.close.as_double()
            qty = self.instrument.make_qty(Decimal(str(round(raw, self.instrument.size_precision))))
            if qty.as_double() <= 0:
                return
            self.audit["signals"].append({"ts": bar.ts_event, "action": "buy", "qty": str(qty),
                                          "rationale": f"sma{self.config.fast}>sma{self.config.slow}"})

            def _buy(qty=qty):
                order = self.order_factory.market(instrument_id=iid, order_side=OrderSide.BUY, quantity=qty,
                                                  time_in_force=TimeInForce.GTC)
                self.audit["signals"][-1]["client_order_id"] = str(order.client_order_id)
                self.submit_order(order)
            self._submit(_buy)
        elif self.fast.value < self.slow.value and self.portfolio.is_net_long(iid):
            self.audit["signals"].append({"ts": bar.ts_event, "action": "close",
                                          "rationale": f"sma{self.config.fast}<sma{self.config.slow}"})
            self._submit(lambda: self.close_all_positions(iid))

    def on_stop(self) -> None:
        if self.config.flatten_on_stop:
            self.close_all_positions(self.config.instrument_id)

    def on_order_filled(self, event) -> None:
        self.audit["fills"].append({"ts": event.ts_event, "client_order_id": str(event.client_order_id),
                                    "side": event.order_side.name, "qty": str(event.last_qty),
                                    "px": str(event.last_px), "fee": str(event.commission)})

    def on_position_closed(self, event) -> None:
        self.audit["positions"].append({"opened": event.ts_opened, "closed": event.ts_closed,
                                        "realized_pnl": str(event.realized_pnl)})


# ----------------------------------------------------------------------------- metrics
def curve_metrics(curve: list[tuple[int, float]]) -> dict:
    s = pd.Series({pd.Timestamp(ts, unit="ns", tz="UTC"): eq for ts, eq in curve})
    rets = s.pct_change().dropna()
    years = (s.index[-1] - s.index[0]).days / 365.25
    dd = (s / s.cummax() - 1).min() * 100
    return {"total_return_pct": (s.iloc[-1] / s.iloc[0] - 1) * 100,
            "cagr_pct": ((s.iloc[-1] / s.iloc[0]) ** (1 / years) - 1) * 100 if years > 0 else float("nan"),
            "max_drawdown_pct": dd,
            "sharpe_daily_ann": (rets.mean() / rets.std() * math.sqrt(252)) if rets.std() > 0 else 0.0,
            "days": len(s)}


# ----------------------------------------------------------------------------- run
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/work/data/SPY_1d.csv")
    ap.add_argument("--symbol", default="SPY")
    ap.add_argument("--venue", default="ARCX")  # SPY's primary listing MIC (NYSE Arca)
    ap.add_argument("--asset-class", default="etf")
    ap.add_argument("--currency", default="USD")
    ap.add_argument("--price-precision", type=int, default=2)
    ap.add_argument("--cash", type=float, default=100_000)
    ap.add_argument("--fast", type=int, default=20)
    ap.add_argument("--slow", type=int, default=50)
    ap.add_argument("--fee", type=float, default=1.0, help="fixed per order, in quote ccy")
    ap.add_argument("--latency-ms", type=float, default=0.0, help="LatencyModel base latency; >0 pushes fills to next bar")
    ap.add_argument("--next-open", action="store_true",
                    help="emit synthetic session-open quotes; strategy defers intents to them (fills at next open)")
    ap.add_argument("--no-flatten", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--replicate", type=int, default=0,
                    help="add N extra instruments with the same bars (+N strategies) to measure throughput")
    args = ap.parse_args()

    t = time.perf_counter()
    instrument = sova_instrument(args.symbol, args.venue, args.asset_class, args.currency, args.price_precision)
    quote = instrument.quote_currency
    bar_type = BarType.from_str(f"{instrument.id}-1-DAY-LAST-EXTERNAL")
    rows = load_sova_like_rows(args.csv)
    bars = rows_to_nautilus_bars(rows, bar_type, instrument, args.venue)
    t_bridge = time.perf_counter() - t

    t = time.perf_counter()
    df = pd.read_csv(args.csv, index_col="ts").dropna()
    df.index = pd.to_datetime(df.index, utc=True)
    try:
        wr_bars = BarDataWrangler(bar_type, instrument).process(df)
        wr_note = f"{len(wr_bars)} bars, first ts {pd.Timestamp(wr_bars[0].ts_event, unit='ns', tz='UTC')} (unshifted)"
    except ValueError as exc:  # nautilus enforces OHLC invariants; vendor data violates them
        wr_bars, wr_note = [], f"FAILED: {exc}"
    t_wrangler = time.perf_counter() - t

    engine = BacktestEngine(config=BacktestEngineConfig(
        trader_id=TraderId("SOVA-SPIKE-001"), logging=LoggingConfig(log_level="ERROR"),
        risk_engine=RiskEngineConfig(bypass=True)))
    venue = Venue(args.venue)
    is_pair = isinstance(instrument, CurrencyPair)
    engine.add_venue(
        venue=venue, oms_type=OmsType.NETTING, account_type=AccountType.CASH,
        # CurrencyPair instruments are rejected on a single-currency CASH venue -> multi-currency (base_currency=None)
        base_currency=None if is_pair else quote,
        starting_balances=[Money(args.cash, quote)],
        fill_model=FillModel(prob_slippage=1.0, random_seed=42),  # always slip exactly one tick
        fee_model=FixedFeeModel(Money(args.fee, quote)),
        latency_model=LatencyModel(base_latency_nanos=int(args.latency_ms * 1_000_000)) if args.latency_ms > 0 else None,
        bar_execution=True)
    engine.add_instrument(instrument)
    engine.add_data(bars)
    if args.next_open:
        engine.add_data(rows_to_open_quotes(rows, instrument, args.venue))
    n_events = len(bars) + (len(rows) if args.next_open else 0)
    for i in range(args.replicate):
        extra = sova_instrument(f"{args.symbol}{i:02d}", args.venue, args.asset_class, args.currency, args.price_precision)
        extra_bt = BarType.from_str(f"{extra.id}-1-DAY-LAST-EXTERNAL")
        engine.add_instrument(extra)
        engine.add_data(rows_to_nautilus_bars(rows, extra_bt, extra, args.venue))
        if args.next_open:
            engine.add_data(rows_to_open_quotes(rows, extra, args.venue))
        engine.add_strategy(SmaCrossLongOnly(SmaCrossConfig(
            instrument_id=extra.id, bar_type=extra_bt, fast=args.fast, slow=args.slow,
            invest_pct=0.95 / (args.replicate + 1), flatten_on_stop=not args.no_flatten,
            execute_on_next_open=args.next_open)))
        n_events += len(bars) + (len(rows) if args.next_open else 0)
    strategy = SmaCrossLongOnly(SmaCrossConfig(instrument_id=instrument.id, bar_type=bar_type, fast=args.fast,
                                               slow=args.slow, flatten_on_stop=not args.no_flatten,
                                               execute_on_next_open=args.next_open,
                                               invest_pct=0.95 / (args.replicate + 1)))
    engine.add_strategy(strategy)

    t = time.perf_counter()
    engine.run()
    t_run = time.perf_counter() - t

    acct = engine.trader.generate_account_report(venue)
    fills = engine.trader.generate_order_fills_report()
    positions = engine.trader.generate_positions_report()
    an = engine.portfolio.analyzer
    # multi-currency (pair) portfolios raise unless the reporting currency is given explicitly
    nt_stats = {**an.get_performance_stats_pnls(currency=quote), **an.get_performance_stats_returns(),
                **an.get_performance_stats_general()}
    ours = curve_metrics(strategy.equity_curve)
    bh = (float(rows[-1]["close"]) / float(rows[0]["close"]) - 1) * 100
    final_cash = float(acct["total"].iloc[-1])

    pd.set_option("display.width", 220); pd.set_option("display.max_columns", 30)
    print(f"\n=== {args.symbol}.{args.venue} [{args.asset_class}/{quote}] {rows[0]['ts'].date()} -> {rows[-1]['ts'].date()} "
          f"({len(bars)} bars) SMA({args.fast}/{args.slow}) long-only, cash {args.cash:,.0f} {quote}, "
          f"latency {args.latency_ms}ms, next_open={args.next_open}, flatten_on_stop={not args.no_flatten}")
    print(f"first ts_event: ours {pd.Timestamp(bars[0].ts_event, unit='ns', tz='UTC')} | wrangler: {wr_note}")
    print(f"timings: import {T_IMPORT:.2f}s | decimal bridge {t_bridge*1000:.0f}ms | wrangler {t_wrangler*1000:.0f}ms | "
          f"engine.run {t_run*1000:.0f}ms | total {time.perf_counter()-T0:.2f}s | instruments {1+args.replicate} | "
          f"data events {n_events:,} ({n_events/t_run:,.0f}/s)")
    print(f"fills {len(fills)} | positions {len(positions)} | signals {len(strategy.audit['signals'])} | "
          f"final cash {final_cash:,.2f} {quote}")
    if not args.quiet and len(fills):
        cols = [c for c in ("ts_init", "side", "quantity", "avg_px", "commissions") if c in fills.columns]
        print(fills[cols].head(6).to_string())
    if not args.quiet and len(positions):
        cols = [c for c in ("ts_opened", "ts_closed", "peak_qty", "avg_px_open", "avg_px_close", "realized_pnl") if c in positions.columns]
        print(positions[cols].head(6).to_string())
    print(f"\nOUR equity curve : total {ours['total_return_pct']:+.2f}% | CAGR {ours['cagr_pct']:+.2f}% | "
          f"maxDD {ours['max_drawdown_pct']:.2f}% | Sharpe(daily) {ours['sharpe_daily_ann']:.2f} | days {ours['days']}")
    print(f"buy & hold       : {bh:+.2f}%")
    keys = ("PnL (total)", "PnL% (total)", "Win Rate", "Expectancy", "Sharpe Ratio (252 days)", "Sortino Ratio (252 days)",
            "Profit Factor", "Returns Volatility (252 days)", "Long Ratio")
    print("NAUTILUS analyzer: " + " | ".join(f"{k}={nt_stats.get(k)!s:.10}" for k in keys if k in nt_stats))
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
