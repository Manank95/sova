# Research — nautilus_trader spike for the P3 execution layer (2026-09-19)

Verified on this dev host and in Docker on 2026-09-19 against PyPI, the
`nautechsystems/nautilus_trader` repo (tag `v1.231.0`, `develop`) and its issue tracker.
Spike artefacts: `/tmp/nt-spike/{spike.py,fetch.py,Dockerfile,data/,run*.log}` (ephemeral;
copy into the repo if wanted). Time spent: about two hours wall-clock, six script iterations.

## Verdict: FALLBACK — keep the thin loop; nautilus stays an optional Docker-only second engine

The August evaluation adopted nautilus for P3 *conditional on this spike*. The spike passes
technically (the engine runs our bars for US/India/crypto/FX, deterministic, fast) but fails
the two conditions that justified ADOPT:

1. **It does not run on this host and cannot be a project dependency.** Every Linux wheel is
   `manylinux_2_35` (1.x) or `manylinux_2_34` (2.0 rcs); the host is glibc 2.26 with no Rust
   toolchain. `pyproject.toml` is therefore **unchanged** (per the layout rule).
2. **The "identical backtest → paper → live code path" does not exist for our venues.** There
   is no Alpaca adapter (RFC open since 2026-01-01, nothing merged), no Indian broker (Zerodha
   RFC closed *not planned* 2026-08-14), no OpenAlgo/Dhan; Interactive Brokers is the only
   brokerage integration. Paper trading through nautilus would mean writing and maintaining
   our own `LiveExecClient` adapters against an API that ships 12–52 breaking changes per
   monthly release and is mid-rewrite (2.0 removes the Cython package we would code against).

The thin loop (`sova/execution/backtest.py`, execution stream) shares `ExecutionEngine`,
`RiskEngine` and `SimulatedPaperBroker` with paper mode, so *it* is the identical-code-path
engine for Sova. Nautilus is kept as a **cross-check runner** behind a `BacktestRunner` port
(§6) that we can wire up in an afternoon from the spike, but it is not on the critical path.

**Re-evaluate (ADOPT-LATER gate) when any of:** (a) 2.0 is GA and two stable minors old;
(b) an Alpaca or IB adapter exists that we would actually use for paper/live; (c) the
short-term family (P6+) needs intraday/tick execution realism, bracket/trailing orders or
L2 books the thin loop will never model; (d) the dev host moves to glibc ≥ 2.34 or all dev
runs in containers.

## 1. Feasibility on this host

| | Result |
|---|---|
| Host | Amazon Linux 2 userland: glibc **2.26**, GCC 7.3.1, no `cargo`/`rustc`; uv 0.12.5, CPython 3.12.14 |
| Latest stable | `nautilus_trader==1.231.0` (2026-08-02), LGPL-3.0-or-later, `requires_python >=3.12,<3.15` |
| Wheels for 1.231.0 | `cp312/313/314-manylinux_2_35_x86_64` (180 MB), `manylinux_2_35_aarch64`, `macosx_26_0_arm64`, `win_amd64`, sdist 9 MB |
| Host's best tag | `cp312-cp312-manylinux_2_26_x86_64` (`packaging.tags.sys_tags()`) |
| `uv pip install --only-binary :all: nautilus_trader` | fails in 0 s — see excerpt below |
| `uv pip install nautilus_trader` (sdist allowed) | fails in 2 s: uv first has to build `pyarrow==25.0.1` from source (also no glibc-2.26 wheel), whose build backend needs `libcst` → `error: can't find Rust compiler` |
| Docker `python:3.12-slim` (Debian 13, glibc 2.41) | `pip install nautilus_trader` + `import nautilus_trader.backtest.engine` OK in **34 s** including image pull; picks `nautilus_trader-1.231.0-cp312-cp312-manylinux_2_35_x86_64.whl` |
| Spike image `nt-spike:1.231.0` (nautilus + yfinance) | **1.13 GB**; inside: numpy 2.5.3, pandas **3.0.6**, pyarrow 25.0.1, msgspec 0.21.1, uvloop 0.22.1 |
| 2.0.0rc5 (2026-09-15) | `manylinux_2_34_x86_64`, 66 MB, Rust+PyO3 only (Cython v1 package removed in rc3); no runtime deps outside the `visualization` extra (pandas becomes optional) — still not installable here |

```
$ uv pip install --python /tmp/nt-venv/bin/python --only-binary :all: nautilus_trader
  × No solution found when resolving dependencies:
  ╰─▶ ... nautilus-trader==1.220.0 ... have no wheels with a matching platform tag
      (e.g., `manylinux_2_26_x86_64`) and you require nautilus-trader ...
hint: Wheels are available for `nautilus-trader` (v1.220.0) on the following platforms:
      `manylinux_2_35_aarch64`, `manylinux_2_35_x86_64`, `macosx_15_0_arm64`, `win_amd64`

$ uv pip install --python /tmp/nt-venv/bin/python nautilus_trader
   Building pyarrow==25.0.1
   Building nautilus-trader==1.231.0
  × Failed to download and build `pyarrow==25.0.1`
  ├─▶ Failed to build `libcst==1.9.0`
  ╰─▶ ... error: can't find Rust compiler

$ docker run --rm python:3.12-slim sh -c "pip install nautilus_trader && python -c 'import nautilus_trader.backtest.engine; print(nautilus_trader.__version__)'"
nautilus_trader 1.231.0        # ldd (Debian GLIBC 2.41-12+deb13u4) 2.41, 34 s
```

Same root cause as lessons/0001 and 0003; the pandas-3 inside the container versus our
`pandas<2.4` host pin also means nautilus could never share the backend venv on this host.

## 2. What the spike ran

`/tmp/nt-spike/spike.py` (~340 lines, runs with
`docker run --rm -v /tmp/nt-spike:/work nt-spike:1.231.0 python /work/spike.py [--next-open] ...`):

1. **Data**: yfinance daily bars fetched on the host into CSV (`fetch.py`, scratch venv,
   project DB untouched): SPY 501 bars 2024-09-19→2026-09-18 (also SPY 1993→2026, 8,467 bars),
   RELIANCE.NS, BTC-USD, EURUSD=X. Rows are re-shaped into Sova-like records — `Decimal`
   OHLCV plus a **session-start** `ts`, exactly our `bars` schema.
2. **Instrument**: `Equity` (SPY@`ARCX`, RELIANCE@`XNSE`/INR) or `CurrencyPair`
   (BTC/USD, EUR/USD) built from what our `instruments` row has plus what nautilus insists on
   (MIC venue, `price_precision`, `price_increment`, `lot_size`/`size_increment`, base and
   quote `Currency`).
3. **Bars**: `Bar(bar_type, Price×4, Quantity, ts_event, ts_init)` with `ts_event` shifted to
   the session **close** (16:00 ET, 15:30 IST, 00:00 UTC next day for 24h markets), prices
   `quantize`d to the instrument precision, OHLC clamped. `BarType.from_str("SPY.ARCX-1-DAY-LAST-EXTERNAL")`.
4. **Venue**: `add_venue(OmsType.NETTING, AccountType.CASH, FillModel(prob_slippage=1.0,
   random_seed=42)` (always slip one tick), `FixedFeeModel(Money(1, USD))`, `bar_execution=True)`.
5. **Strategy**: `SMA(20) > SMA(50)` → long 95 % of free cash, else flat; `on_order_filled`
   / `on_position_closed` captured into an audit list; `on_stop` flattens.
6. **`--next-open`**: adds a synthetic `QuoteTick` (bid=ask=open) at each session open + 1 s;
   the strategy holds intents decided at the close and submits them in `on_quote_tick`, so
   fills land at the next session's open — our thin-loop convention.
7. **Metrics**: nautilus `trader.generate_*_report()` and `portfolio.analyzer` stats, plus our
   own daily mark-to-market equity curve (cash + qty × close) for total return, CAGR, max
   drawdown and daily Sharpe.

### Results (all inside Docker; `engine.run` = engine wall time, import 0.6 s, total ≈0.85 s)

| Run | Fills | Strategy | Buy & hold | MaxDD (ours) | Sharpe daily (ours) | Sharpe (nautilus) | `engine.run` |
|---|---|---|---|---|---|---|---|
| SPY, default fill semantics (fill at signal-bar close ± tick) | 8 | +15.96 % | +33.40 % | −9.19 % | 0.83 | 1.12 | 74 ms |
| SPY, `--next-open` | 8 | +13.05 % | +33.40 % | −10.18 % | 0.69 | 1.12 | 92 ms |
| RELIANCE.XNSE (INR 50 lakh, ₹20/order), `--next-open` | 12 | −5.84 % | −16.20 % | −19.77 % | −0.20 | 1.36 | 98 ms |
| BTC/USD `CurrencyPair`, 731 bars, `--next-open` | 20 | +36.78 % | +29.18 % | −29.98 % | 0.60 | **4.62** | 99 ms |
| EUR/USD `CurrencyPair` (5 dp), `--next-open` | 10 | +7.16 % | +3.29 % | −4.95 % | 0.66 | **4.68** | 68 ms |
| SPY 1993→2026 (8,467 bars), `--next-open` | 180 | +318 % | +1,634 % | −35.7 % | 0.44 | 1.29 | 1.31 s (12.9k events/s) |
| 50 instruments × 8,467 bars, 50 strategies, `--next-open` | 9,000 | — | — | — | — | — | **115.6 s** (846,700 events, 7.3k/s) |

Fill verification for SPY `--next-open` (signal at close of day *t*, fill at open of *t+1* ± one tick):

| Signal close (t) | Fill ts (UTC) | Fill px | Next open (CSV) |
|---|---|---|---|
| 2024-11-27 | 2024-11-29 14:30:01 | BUY 599.67 | 599.66 |
| 2025-01-13 | 2025-01-14 14:30:01 | SELL 584.35 | 584.36 |
| 2025-02-07 | 2025-02-10 14:30:01 | BUY 604.04 | 604.03 |
| 2025-03-07 | 2025-03-10 13:30:01 (DST) | SELL 567.58 | 567.59 |
| 2025-05-14 | 2025-05-15 13:30:01 | BUY 585.57 | 585.56 |
| 2026-02-27 | 2026-03-02 14:30:01 | SELL 678.69 | 678.70 |
| 2026-04-23 | 2026-04-24 13:30:01 | BUY 710.76 | 710.75 |

Our equity curve and nautilus `PnL (total)` agree to the cent in every run once positions
are flattened on stop (e.g. 13,046.80 USD = +13.05 %).

## 3. Friction list (each with the fix that worked)

1. **Fill timing is "at the close you just saw".** A market order submitted in `on_bar` is
   matched immediately against the book derived from that bar's close (598.84 on
   2024-11-27 = close 598.83 + 1 tick). `LatencyModel(1 ms)` does *not* give next-open: the
   order is processed after the *next* bar's four synthetic ticks, i.e. at the next **close**
   (602.56), and because the strategy still saw `is_flat()` at that bar it bought twice and the
   run aborted with `AccountBalanceNegative`. Fix: synthetic open `QuoteTick`s + hold intents
   until `on_quote_tick` (≈30 lines). Verified ± 1 tick of the true open.
2. **Bar timestamps.** nautilus reads `ts_event` as the bar *close*; `BarDataWrangler` does
   not shift anything, so our session-start `ts` would make a day's OHLC visible at 00:00
   local (04:00 UTC for SPY, 18:30 UTC the *previous day* for NSE). Shift per market
   (`calendar.bar_close_time`); for 24h markets use `ts + 1 day`.
3. **Instrument metadata we don't store.** MIC venue (`ARCX`, `XNSE`), `price_precision`,
   `price_increment` (NSE tick 0.05, FX 5 dp), `lot_size`/`size_increment`, and for pairs the
   base/quote `Currency`. Our `instruments` has free-text `exchange`, `asset_class`,
   `currency`. Needs an exchange→MIC/tick/lot mapping table.
4. **Account model differs by asset class.** `CurrencyPair` on a single-currency CASH venue →
   `InvalidConfiguration`; must use multi-currency CASH (`base_currency=None`), after which
   `analyzer.get_performance_stats_pnls()` raises unless `currency=` is passed and the account
   report has one row per currency. A mixed US-equity + crypto + FX universe needs one venue
   per account model.
5. **Strict OHLC invariants.** yfinance EURUSD rows with `high < open` made the wrangler raise
   `ValueError: high was < open` and abort. Our bridge must clamp `high=max(o,h,c)`,
   `low=min(o,l,c)` (or reject the bar) before nautilus sees it.
6. **Fixed-point precision everywhere.** `Price`/`Quantity`/`Money` must be constructed at the
   instrument's precision (`Decimal.quantize`), else assertions; `make_qty` for lots. Our
   `Numeric(20,8)` Decimals convert cleanly once the precision is known.
7. **No daily equity curve, no max drawdown, misleading Sharpe.** Analyzer statistics are
   computed on realized-PnL events: BTC Sharpe 4.62 vs 0.60 on the daily curve. With a
   position still open at the end, `PnL (total)` is the cash delta (−94 % in the first run)
   unless the strategy flattens in `on_stop`. We would compute every metric ourselves from an
   equity series snapshotted in `on_bar`, exactly as the thin loop does.
8. **Slippage is in ticks, not bps.** `FillModel(prob_slippage)` slips one `price_increment`;
   our 5 bps model needs a custom `FillModel` subclass (Cython base) or a spread on the
   synthetic quotes.
9. **Per-instrument strategies, shared cash.** A nautilus `Strategy` is one instrument /
   one `on_bar`; our `on_schedule` runs once per session over a universe and the engine sizes
   against a strategy bucket. Universe logic needs a coordinating `Actor`; with 50 strategies
   the per-bar Python callbacks cut throughput to 7.3k events/s (≈2 min for 50 symbols × 30 y).
10. **Noise and drift.** Default logging prints a banner and every component at INFO
    (`LoggingConfig(log_level="ERROR")`); `Pandas4Warning: Timestamp.utcnow is deprecated`
    from inside nautilus under pandas 3.0; nautilus's `RiskEngine` must be bypassed
    (`RiskEngineConfig(bypass=True)`) or it double-guards ours.
11. **Dependency surface.** numpy ≥ 1.26 / pandas ≥ 2.3.3,<4 / pyarrow ≥ 25 / uvloop / msgspec
    / tqdm / fsspec / portion; 180 MB wheel; 1.13 GB image. pyarrow ≥ 25 alone rules the host out.

What was pleasant: `BacktestEngine` API is small and readable; `Bar`/`QuoteTick` construction
from our Decimals is mechanical; NETTING position accounting, per-order commissions, order
IDs and `on_order_filled`/`on_position_closed` events map one-to-one onto our
`orders`/`fills`/`lots`; runs are deterministic (`random_seed`); 30 years of daily bars in 1.3 s.

## 4. Assessment against Sova's needs

**(a) Daily-bar backtests for US/India/crypto/FX from our `bars` table — feasible.** Proven for
all four with a ~120-line bridge; costs are friction items 1–6 (shift, clamp, quantize,
metadata table, per-asset-class venues, synthetic open quotes).

**(b) Same strategy code in paper (Alpaca) later — not available.** Adapters in `v1.231.0`:
`architect_ax, betfair, binance, bitmex, bybit, databento, deribit, dydx, hyperliquid,
interactive_brokers(+_pyo3), kraken, okx, polymarket, sandbox, tardis`; Rust/2.0 adds
`coinbase, derive, lighter, blockchain`. The 2.0 integrations page lists Interactive Brokers as
the only brokerage. Alpaca: RFC #3374 open since 2026-01-01 (8 comments, last activity 2026-05-08, nothing merged),
#4463 closed with a user pointing at their own fork, no third-party PyPI adapter. India:
Zerodha/Kite RFC #4757 closed **NOT_PLANNED** 2026-08-14; nothing for Dhan/OpenAlgo. So the
backtest→paper continuity we wanted would require us to write and maintain two
`LiveExecClient`+`LiveDataClient` adapters ourselves.

**(c) Fit with `StrategyProtocol` and the audit chain — adapter needed, duplication risk.**
Nautilus's `Strategy` owns sizing, order creation, portfolio and cache; ours emits
`SignalSpec`s and lets `ExecutionEngine` size, risk-check (`Decision` rows), route and
record. A `SovaStrategyAdapter(Strategy)` could call `on_schedule` at each session close via
a `StrategyContext` backed by the nautilus cache, then turn `SignalSpec`s into intents executed
on the open quote, and write `Signal`/`Decision`/`Order`/`Fill`/`Lot` rows from the nautilus
events. That is a second execution engine whose sizing, fees, slippage and risk semantics must
be kept in lock-step with the paper `ExecutionEngine`; the thin loop reuses the paper engine
and has no such drift. With nautilus's own `RiskEngine` bypassed, we would gain little more
than its matching engine.

**(d) Maintenance burden — high.** Releases roughly monthly; breaking-change bullets per
release: 1.227 → 29, 1.228 → 12, 1.229 → 34, 1.230 → 3, 1.231 → 38, 2.0.0rc3 → 52,
rc4 → 34, rc5 → 39. 2.0 is a Rust+PyO3 rewrite that removes the Cython v1 package (`rc3`),
so anything written against 1.231 faces a second migration within months. Wheels require
glibc ≥ 2.34; no native path on this host; Docker only. Project health is otherwise strong
(29k stars, 132 open issues, pushed daily) — this is a fast-moving target, not a dying one.

**(e) India/NSE and MCX — data yes, execution no.** Backtests work with our own bars
(RELIANCE proven; `XNSE` venue, INR cash account). MCX futures would use `FuturesContract`
(multiplier, expiry) with our bars. No Indian data or broker adapters, no exchange calendars
(nautilus has no session model — we supply open/close timestamps).

**(f) LGPL-3.0-or-later — acceptable.** Imported unmodified as a separate pip package
(dynamic linking in LGPL terms) → no copyleft on Sova code. Personal use imposes nothing; if
Sova is ever distributed, §4 needs the licence notice and the ability to replace the library,
which a plain pip/Docker dependency satisfies. Do not vendor or patch it without publishing
the changes. The Apache/MIT tooling around it (yfinance, vectorbt-with-Commons-Clause) is
unaffected.

## 5. Why FALLBACK rather than ADOPT-LATER as the headline

ADOPT-LATER would imply we are waiting for nautilus and holding the thin loop as a stopgap.
We are not: for daily-bar, risk-gated, Postgres-audited paper trading across four markets, the
thin loop *is* the better fit (one engine for backtest and paper, our cost model, our
calendars, our metrics, 300 lines, tests without Docker). Nautilus becomes valuable only if
Sova moves into intraday execution realism or a venue nautilus supports natively — hence the
explicit gate above rather than an open-ended "later".

## 6. If/when we wire it in: `BacktestRunner` port with two implementations

Suggested shape for the execution stream (not implemented here; that file is their box):

```python
# sova/execution/backtest.py
@dataclass
class BacktestSpec:
    strategy_key: str; universe: list[str]; start: date; end: date
    params: dict; cash: Decimal; base_currency: str; cost_model: CostModel

@dataclass
class BacktestResult:
    equity: list[tuple[datetime, Decimal]]        # daily mark-to-market, our metrics come from this
    fills: list[FillResult]                        # -> fills/lots under a 'bt:' portfolio
    signals: list[SignalSpec]; decisions: list[Decision]
    engine: str                                    # 'thin' | 'nautilus'

class BacktestRunner(Protocol):
    def run(self, spec: BacktestSpec) -> BacktestResult: ...

class ThinLoopRunner:      # default; shares ExecutionEngine/RiskEngine/SimulatedPaperBroker with paper
class NautilusDockerRunner:  # optional cross-check; never imported on the host
```

`NautilusDockerRunner` (all from the spike):

- **Data bridge**: query `bars` for the universe, write `bars.parquet` + `instruments.json`
  (symbol, MIC, currency, asset_class, price_precision, tick, lot) to a temp dir. Rules: shift
  `ts` to `calendar.bar_close_time`; clamp OHLC; quantize to precision; emit an open
  `QuoteTick` at `calendar.next_open + 1s` per bar; one venue per account model
  (single-currency CASH for equities, multi-currency CASH for pairs).
- **Run**: `docker compose --profile backtest-nt run --rm nautilus python -m sova_nt.run /work/spec.json`
  where the sidecar image (`backend/docker/nautilus/Dockerfile`: `python:3.12-slim` +
  `nautilus_trader==1.231.0` pinned + the pure-Python `sova.strategies` package copied in, no
  DB). Inside: `SovaStrategyAdapter(Strategy)` builds a `StrategyContext` whose `bars()` reads
  the nautilus cache (no look-ahead past the current close), calls `on_schedule` on each close,
  executes intents on the next open quote, flattens on stop, snapshots equity per bar.
- **Back**: `fills.json`, `equity.csv`, `signals.json` → `BacktestResult`; metrics computed by
  *our* code (never the analyzer's Sharpe); persisted as a `backtests` row with
  `params.engine = "nautilus"` and `artifacts_path` pointing at the run dir.
- **Use**: `sova backtest --engine nautilus` as a second opinion on the thin loop; a diff of
  fills (> 1 tick or a different session) is a bug in one of the two engines.
- **Not a dependency**: no `pyproject` group on this host. In the compose file it would be a
  profile-gated service (`profiles: ["backtest-nt"]`, `volumes: [./var/backtests:/work]`,
  no DB credentials), mirroring how Ollama is handled (lessons/0001).

Requirement this puts on the execution stream regardless of nautilus: strategies must be
importable and runnable with an in-memory `StrategyContext` (no live session) — the thin
loop and the tests want that anyway.

## 7. Evidence appendix

Release cadence (PyPI upload dates, Linux x86_64 wheel tags): 1.222 2026-01-02 · 1.223
02-21 · 1.224 03-03 · 1.225 04-06 · 1.226 04-29 · 1.227 05-18 · 1.228 06-08 · 1.229 06-25 ·
1.230 06-29 · 1.231 08-02 (all `manylinux_2_35`); 2.0.0rc1 06-29 · rc2 08-02 · rc3 08-21 ·
rc4 09-02 · rc5 09-15 (all `manylinux_2_34`); rc6 "Released on TBD" in `develop/RELEASES.md`.

Runtime dependencies of 1.231.0 (no extras): `click>=8.4.1,<9`, `fsspec==2026.2.0`,
`msgspec>=0.21.1,<1`, `numpy>=1.26.4`, `pandas>=2.3.3,<4`, `portion>=2.6.1`, `pyarrow>=25.0.0`,
`pytz>=2026.2`, `tqdm>=4.68.4,<5`, `tzdata>=2026.3`, `uvloop==0.22.1` (non-Windows).

Key API used (1.231.0): `BacktestEngine(BacktestEngineConfig(trader_id, logging, risk_engine))`,
`engine.add_venue(venue, oms_type, account_type, starting_balances, base_currency,
fill_model, fee_model, latency_model, bar_execution)`, `engine.add_instrument`,
`engine.add_data(list[Bar|QuoteTick])`, `engine.add_strategy`, `engine.run()`,
`engine.trader.generate_{account,order_fills,positions}_report`,
`engine.portfolio.analyzer.get_performance_stats_{pnls,returns,general}`;
`Strategy.on_start/on_bar/on_quote_tick/on_order_filled/on_position_closed/on_stop`,
`self.register_indicator_for_bars`, `self.subscribe_bars`, `self.order_factory.market`,
`self.submit_order`, `self.close_all_positions`, `self.portfolio.is_flat/is_net_long/account`,
`self.cache.positions_open`; `BarDataWrangler(bar_type, instrument).process(df)`;
`TestInstrumentProvider.equity(symbol, venue)`; `Currency.from_str("INR")`.

Host artefacts left behind (all outside the repo): scratch venv `/tmp/nt-venv` (yfinance
1.7.0, numpy 2.2.6, pandas 2.3.3, packaging); `/tmp/nt-spike/` scripts, CSVs and logs; Docker
images `python:3.12-slim` and `nt-spike:1.231.0` (1.13 GB, `docker rmi nt-spike:1.231.0` to
reclaim).
