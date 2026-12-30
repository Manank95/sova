# Quant momentum US / India (12-1 cross-sectional) — strategy doc

Status: Phase 4 first cohort, **backtest** status (paper only; promotion to `paper`
is the owner's decision via `sova paper promote`). Code only: the LLM is never used.

| | `momentum_us` | `momentum_india` |
|---|---|---|
| Module | `backend/sova/strategies/momentum_us.py` | `backend/sova/strategies/momentum_india.py` |
| Shared engine | `backend/sova/strategies/_momentum_common.py` (`CrossSectionalMomentum`) | same |
| Family / markets | `quant` / `["US"]` | `quant` / `["NSE"]` |
| Universe | `universes.yaml: us_momentum_core` (46 names: 11 S&P sector SPDRs, 5 seeded mega-caps, 30 large caps) | `universes.yaml: nifty50` (52 names: NIFTY 50 as of the 2025-09 rebalance + the two it removed), Yahoo `<SYMBOL>.NS`, seeded NSE/INR |
| Regime symbol / benchmark | `SPY` | `^NSEI` |
| Schedule | daily after the US close; rebalance weekly (last session of the ISO week) | daily after the NSE close; rebalance weekly |
| Instrument currency | USD | INR (portfolio base currency is USD; see §4) |

Design references: `docs/design/agents-strategies-allocation.md` §3 (cohort table) and §5
(bucket sizing), `docs/design/p3-execution-layout.md` (StrategyProtocol / SignalSpec),
`backend/sova/strategies/baseline_momentum.py` (the ETF baseline whose `momentum_scores`
and `rank_symbols` this engine reuses unchanged).

## 1. Rules

Evaluated once per session after the close (`on_schedule`); the engine executes at the
next session's open (backtest) or defers to the next open (paper, sim broker).

1. **Universe.** The named list from `backend/sova/knowledge/seed/universes.yaml`
   (`universe_key`), or an explicit `universe` list in `strategies.config`. Each run
   drops, with a recorded reason: names with no bars; names with fewer than
   `min_history_bars` daily bars; names whose seeded currency is not
   `expected_currency` (or, for non-USD strategies, names with no instrument row —
   the engine would otherwise create them as a USD equity and mis-size them).
2. **Score.** `close[t - skip_days] / close[t - lookback_days] - 1`: twelve months of
   return skipping the most recent month (the classic 12-1). A name needs
   `lookback_days + 1` closes to be scored; otherwise it is dropped for that run.
3. **Select.** Rank all scored names; take the top `top_n`. With `long_only_positive`
   (default) a name with a negative 12-1 return is never bought (absolute momentum
   per name), so the basket can be partial.
4. **Regime filter.** While the regime symbol's last close is **below its
   `regime_sma_days` SMA**, no `buy` and no top-up `rebalance` signals are emitted;
   names that fell out of the top are still closed on the rebalance day. Existing
   positions are kept unless `regime_exit_positions` is true, in which case everything
   is closed **on the first session the regime is off** (checked every session, not
   only on rebalance days). Too little history for the SMA fails closed (treated as
   regime off).
5. **Weights.** Equal weight `100 / top_n` percent of the strategy's bucket per selected
   name; a partial basket leaves the remainder in cash. With `vol_scaling` the selected
   names get inverse-volatility weights (annualised stdev of daily log returns over
   `vol_lookback_days`) with the same total exposure; if any vol is unusable it falls
   back to equal weight. No exposure targeting is implemented.
6. **Cadence and exit timing.** `weekly` = the last session of the ISO week (Friday;
   Thursday when Friday is a holiday, e.g. Good Friday), `monthly` = the last session of
   the calendar month, both from `sova.knowledge.calendar`. A flat book enters on any
   session (first run, or the first session after the regime turns back on). Two exits
   are evaluated **every session**: (a) regime-off with `regime_exit_positions` (rule 4)
   and (b) a held name that is **no longer eligible** - it left the universe list, has
   no bars (delisted / vendor gap), fell below `min_history_bars`, or fails the currency
   guard - rationale `no longer eligible: <reason>`. **Leaving the top-N** (another
   name overtook it, or its 12-1 score turned negative under `long_only_positive`) is a
   **rebalance-day exit only**: rotating on the cadence is standard cross-sectional
   momentum practice and caps churn; between rebalance days such a name is held.
7. **Churn control.** A held name that stays in the top only gets a `rebalance` signal
   when its share of the held-top basket has drifted more than `rebalance_band_pct`
   (relative) from its target share. `0` restores the baseline's every-rebalance-day
   resize.
8. **Sizing** is the execution engine's: the strategy emits `size_pct_of_bucket`; the
   engine prices the instrument's latest known close in the portfolio's base currency,
   caps by bucket headroom and cash above the owner reserve, and the risk engine has
   the final word in paper runs.

Every signal carries a rationale: score, rank out of N scored, the regime verdict
(`SPY 5321.00 >= 200d SMA 5100.00`), the weight, and the drift when resizing.

## 2. Parameters (`strategies.config`; defaults from the class, owner edits win)

| Key | Default | Sweep range / notes |
|---|---|---|
| `universe_key` | `us_momentum_core` / `nifty50` | any key in `universes.yaml` |
| `universe` | `[]` | explicit list overrides `universe_key` (`sova backtest --universe A,B`) |
| `lookback_days` | 252 | 126 (6-1), 189 (9-1), 252 (12-1) |
| `skip_days` | 21 | 0 (no skip), 21; must be `< lookback_days` |
| `top_n` | 8 | 3, 5, 8, 10, 15 |
| `long_only_positive` | true | true / false |
| `min_history_bars` | 200 | 200-260; universe eligibility, independent of the score window |
| `rebalance` | `weekly` | `weekly`, `monthly` |
| `rebalance_band_pct` | 20 | 0 (always resize), 10, 20, 30 |
| `regime_filter` | true | true / false |
| `regime_symbol` | `SPY` / `^NSEI` | any seeded symbol with 1d bars |
| `regime_sma_days` | 200 | 100, 150, 200 |
| `regime_exit_positions` | false | false (skip buys) / true (go to cash) |
| `vol_scaling` | false | false / true |
| `vol_lookback_days` | 63 | 21, 63, 126 |
| `expected_currency` | `USD` / `INR` | guard, not a knob |
| `default_size_pct` | 5 | engine fallback only; every signal sets its own weight |
| `asset_class` | `equity` | used only when the engine has to create an unseeded instrument |
| `benchmark` | `SPY` / `^NSEI` | null baselines in the backtest (`null_buy_hold`, `null_random`) |
| `bucket_pct` | (engine default 10; backtests use 100) | with no allocator row, the share of equity treated as this strategy's bucket |

## 3. Data needs

- Daily bars (`1d`) for every universe name and the regime symbol, at least
  `lookback_days + skip_days + 5` (~280) sessions before the first evaluation; the
  backtest loads `history_days=450` calendar days before `--start` and backfills
  through the market-data chain when missing (US names came via Alpaca).
- **Chain trap for NSE names (open, not in this workstream's files):** with Alpaca keys
  configured the chain asks Alpaca first for any `equity`; Alpaca answers HTTP 200 with
  an empty `bars` for a non-US symbol (`RELIANCE.NS`), and
  `sova.ingestion.marketdata.chain.FallbackMarketData.get_bars` treats an empty list as
  success, so it never falls through to yfinance -> every `.NS` name backfills as
  "0 bars via alpaca" (`M&M.NS` even 400s on the `&`). Fix belongs in `chain.py` (fall
  through when a primary returns no bars) or `alpaca_source.py` (refuse suffixed
  symbols). Until then, load NSE bars directly from yfinance (what the 2026-09-20 run
  did): `YFinanceSource(proxies=settings.proxy_list).get_bars(sym, "1d", start, end)` +
  `upsert_bars(session, inst, "1d", bars, "yfinance")` for each `nifty50` symbol; once
  bars cover the window the backtest uses them and does not call the chain.
- **India:** `USDINR=X` daily bars covering the whole evaluation window
  (`sova bars USDINR=X --days 1500 --asset-class forex`). Without an FX bar as of the
  evaluation time an INR name cannot be sized and is **rejected** with an `fx_rate`
  check (`no FX rate for INR`), never sized as if INR were USD. `^NSEI` bars for the
  regime (`sova bars ^NSEI --days 1500 --asset-class index`).
- NSE bars from yfinance are stamped at 00:00 IST (18:30 UTC of the previous calendar
  day); the calendar maps them to the session date and marks them known at 15:30 IST.
- `sova seed` after any change to `instruments.yaml` / `universes.yaml`; the loader
  validates that every universe symbol has an instrument row and reports gaps.

## 4. Currency (India)

Instruments are quoted in INR; the paper portfolio's `base_currency` is USD. The ledger
(`sova.execution.portfolio` + `sova.execution.fx`) is constant-currency: every INR flow
and mark is restated at the latest `USDINR=X` bar as of the evaluation time, so cash and
positions reconcile and no FX P&L is invented between two bars. Sizing: bucket (USD) x
weight -> units at `INR close / USDINR`. Verified in `tests/test_strategy_momentum.py`
with a nonce currency: ~6,400 shares at INR 1,145 / 80 per USD on an 80,000 USD
deployable bucket, versus ~79 if INR had been treated as USD; and a rejected decision
(`fx_rate`, `price_available` failed) when the FX bar is absent.

## 5. Running

```bash
cd backend
uv run sova seed                                   # instruments + universes validation
uv run sova bars USDINR=X --days 1500 --asset-class forex
uv run sova bars ^NSEI --days 1500 --asset-class index
uv run sova backtest momentum_us    --start 2024-01-01 --end 2026-09-01
uv run sova backtest momentum_india --start 2024-01-01 --end 2026-09-01
uv run sova paper init                             # creates both strategy rows at status 'backtest'
```

`sova paper init` is registry-driven (`sova.execution.registry.available()`), so the rows
appear once `sova/strategies/__init__.py` imports the modules. Promotion to `paper` is
deliberately not done here.

## 6. Backtest results (2024-01-01 .. 2026-09-01, 100k USD, 5 bps slippage, next-open fills)

Run 2026-09-20 with the defaults above (`bucket_pct` 100 in backtests). The `backtests`
rows carry the full metrics JSON. Baselines are `null_buy_hold` / `null_random` on the
benchmark over the same sessions.

**momentum_us** (669 US sessions; 46-name universe, all with bars via Alpaca):

| metric | strategy | SPY buy&hold | SPY random (seed 42) |
|---|---|---|---|
| total return % | 30.46 | 61.14 | 29.88 |
| CAGR % | 10.50 | 19.61 | 10.31 |
| Sharpe | 0.53 | 1.26 | 0.94 |
| volatility % | 25.12 | 15.27 | 11.10 |
| max drawdown % | -28.28 | -18.98 | -14.73 |
| trades / closed lots / hit rate | 252 / 117 / 0.52 | 1 | - |
| signals / approved / rejected / no-ops | 255 / 252 / 0 / 3 | | |

`sharpe_vs_buy_hold` -0.73, `excess_return_vs_buy_hold_pct` -30.7. **It does not beat the
null baseline in this window.** Parameter sweep (same window, cached bars, one change each):

| variant | return % | CAGR % | Sharpe | vol % | max DD % | trades | hit rate |
|---|---|---|---|---|---|---|---|
| default (weekly, top 8, SPY regime, skip buys) | 30.46 | 10.50 | 0.527 | 25.1 | -28.3 | 252 | 0.52 |
| `rebalance: monthly` | 25.79 | 8.99 | 0.462 | 26.4 | -31.7 | 142 | 0.48 |
| `regime_filter: false` | 37.18 | 12.60 | 0.587 | 26.3 | -30.0 | 275 | 0.53 |
| `top_n: 5` | 32.27 | 11.07 | 0.488 | 34.0 | -37.7 | 203 | 0.51 |
| `regime_exit_positions: true` | 12.32 | 4.46 | 0.305 | 24.0 | -33.6 | 292 | 0.49 |

Reading: 2024-2026 was a narrow, index-led US market with a sharp regime whipsaw in
spring 2025; the 200d SMA filter cost return without cutting drawdown, and equal-weight
top-8 of a 46-name list is a high-beta basket. No variant clears SPY buy-and-hold; this
strategy should stay at `backtest` until a longer window (2015+) and a broader universe
are available, or be re-scoped (sector-ETF-only, or SPY-relative momentum).

**momentum_india** (658 NSE sessions; 51 of 52 names with bars - `TATAMOTORS.NS`
returned nothing from yfinance after the demerger ticker change):

| metric | strategy | ^NSEI buy&hold | ^NSEI random (seed 42) |
|---|---|---|---|
| total return % | 38.65 | 10.64 | 16.72 |
| CAGR % | 13.04 | 3.87 | 5.97 |
| Sharpe | 0.76 | 0.35 | 0.63 |
| volatility % | 18.80 | 13.56 | 10.18 |
| max drawdown % | -23.08 | -15.77 | -8.98 |
| trades / closed lots / hit rate | 211 / 103 / 0.56 | 1 | - |
| signals / approved / rejected / no-ops | 211 / 211 / 0 / 0 | | |

`sharpe_vs_buy_hold` +0.41, `excess_return_vs_buy_hold_pct` +28.0, `sharpe_vs_random`
+0.13. Every INR fill was sized through the `USDINR=X` bar (0 rejected decisions once the
FX and NSE bars were present; the first run, before the NSE bars existed, emitted 0
signals with every name recorded as `no bars` rather than failing). Indian transaction
taxes (~0.25-0.30% round trip) are not modelled and would take roughly 211 x 0.15% ~ 30
percentage points of gross turnover cost off the total return over the window - the
excess over buy-and-hold survives that arithmetic but not by a wide margin. Survivorship
bias (§7) applies in full.

## 7. Known limitations (read before trusting any number)

- **Survivorship bias, plainly:** both universes are fixed lists as of the seed date
  (2026-09). Names that were in the S&P sectors / NIFTY 50 during the window but were
  later removed, delisted or demerged are absent, and today's members are, by
  construction, the ones that did well enough to still be there. Backtests on a fixed
  universe overstate returns; treat them as an upper bound. The NIFTY list keeps the
  two names the 2025-09 rebalance removed (HEROMOTOCO, INDUSINDBK) to soften this
  slightly; it does not fix it. Corporate actions (e.g. the Tata Motors demerger) show
  up as whatever yfinance returns for the current ticker.
- **Vendor data:** yfinance daily bars are unadjusted for dividends (`auto_adjust=False`),
  so total-return momentum is understated for high-yield names; splits are adjusted by
  the vendor. NSE names may have gaps or late bars; a name without enough bars is simply
  dropped for that run (visible in the plan's `dropped` map), which is itself a form of
  look-ahead-free bias.
- **Costs:** the backtest applies slippage in bps and the sim broker's fee schedule
  (zero for equities). Indian delivery round-trip costs (STT, stamp duty, exchange fees
  ~0.25-0.30%) are **not** modelled; weekly rebalancing with a 20% drift band keeps
  churn moderate but the India numbers are still optimistic on costs.
- **Regime and cadence:** the 200-day SMA filter is a blunt instrument that lags at
  turning points; weekly cadence with a Friday close means a Monday crash is held for a
  week. Monthly cadence is available but was not the default in this cohort.
- **FX:** the constant-currency ledger means no FX P&L is recognised between FX bars and
  INR exposure is converted at the latest daily rate, not an executable rate; the
  strategy does not hedge INR.
- **No intraday, no shorts, no leverage, no earnings awareness.** Long only, EOD only.
- The executable universe on a real Indian broker (DhanHQ, later) may differ from the
  Yahoo symbol list; the paper trail here uses the internal simulator.

## 8. Results log

- 2026-09-20 — first runs, defaults, 2024-01-01..2026-09-01 (see §6). `backtests` rows:
  momentum_us `ba678e9c-f69e-45f6-88ef-a7a1f7cc0102` (255 signals, 252 approved and
  filled, 3 no-ops - `rebalance` signals whose delta was below one unit; + four sweep
  rows `4239b0ad`, `9c7010e5`, `8db48c48`, `bc0741d8`, params in each row),
  momentum_india `295de22e-9571-4b24-bd63-3d7cc699414e` (211 / 211 / 0). An earlier
  momentum_india row (`08eadb5a-...`) is a zero-signal run made before the NSE bars
  existed; ignore it as promotion evidence. Both strategies remain at status `backtest`.
- 2026-09-20 (verifier m3) — exit timing made explicit in code and §1.4/§1.6: regime-off
  exit-all and "no longer eligible" closes now fire on any session; "left the top-N"
  stays a rebalance-day exit. The §6 numbers predate this change; a held name that lost
  its bars mid-week would now be closed days earlier, nothing else moves.

- 2026-10-11 — India re-run with the NSE venue fee schedule (STT/stamp/exchange ≈ 11.5 bps per side + ₹16 per order, ledger R17) and TATAMOTORS.NS → TMPV.NS + TMCV.NS: `backtests` row 3eb7cd9b, 658 sessions, 233 fills, total +33.63% (CAGR 11.5%), Sharpe 0.703, max DD −23.75%, hit 0.52, fees ₹368,840 ≈ 4.6% of capital over the window; ^NSEI buy-and-hold +10.64%, random +16.72%. Promoted to paper on this evidence.
