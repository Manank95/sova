# Crypto momentum (`crypto_momentum`)

Status: **backtest** (P4 first cohort, 2026-09-20). Paper only. Not promoted.
Code: `backend/sova/strategies/crypto_momentum.py`. Tests: `backend/tests/test_strategy_crypto.py`.
Design row: docs/design/agents-strategies-allocation.md §3 "Crypto momentum" (code only,
every 4h, 24/7). Playbook: `backend/sova/knowledge/seed/skills/07-crypto-playbook.md` §7.

## 1. Rules

Universe `BTC-USD, ETH-USD, SOL-USD` (config), daily 00:00 UTC candles, family `quant`,
market `CRYPTO`.

1. **Regime filter.** `BTC-USD` close > SMA(100) to be invested; while invested the
   regime only turns off below SMA x (1 - `regime_buffer_pct` 5%) (hysteresis). Off
   (or without 100 closes): every held position is closed, nothing is opened. In
   liquidity regimes BTC "trend" is Nasdaq trend with leverage (playbook §3, §7); the
   filter is the explicit falsifier for every position.
2. **Dual momentum with hysteresis.** For each asset, 12-week (`long_lookback_days`
   84) and 4-week (`short_lookback_days` 28) simple returns. An asset may be
   **entered** when both exceed `+momentum_buffer_pct` (2%) (absolute momentum,
   `require_both_positive`), ranked by the mean of the two (relative momentum); a
   holding is **exited** only when one of them drops below `-momentum_buffer_pct`.
   Between the bands a holding is kept and no new entry is made - playbook §7's
   "require confirmation" rule. Without it the 28-day leg flipped membership every
   other day around zero (first backtest: 92 entries / 68 flip exits, 21% fee drag).
   Held assets inside the band keep their slot; the best new entries fill the
   remaining `top_n` (3) slots.
3. **Volatility-targeted sizing.** `weight_i = target_vol_pct / realized_vol_i`, as %
   of the strategy bucket, with realized vol the annualised (sqrt 365) standard
   deviation of daily log returns over `vol_window_days` (30). Capped per asset at
   `max_weight_pct` (50) and, after capping, scaled so the sum never exceeds
   `gross_cap_pct` (100 - no leverage, playbook: <= 2x for systematic, 1x here).
4. **Signals.**
   - held and not in the target set -> `close` (momentum flipped, left the top-N, or
     no vol estimate);
   - in the target set and not held -> `buy` at the target weight;
   - held and in the target set -> `rebalance` to the target weight **only if**
     `|target - current| >= rebalance_band_pct` (5 points of the bucket). Current
     weight is read off the ledger (positions marked at the latest close over the
     bucket the engine would size against). Inside the band, silence: the sim's 25 bps
     taker fee makes fine-tuning a losing habit.
5. **Cadence.** `rebalance: "daily"` is the default intent (one new daily bar -> one
   decision). The worker ticks `on_schedule` every 4h (`crypto_momentum.tick`,
   `20 */4 * * *`, after the `bars.24x7` ingestion at :05) and again at the generic
   21:30 UTC `paper.run`. Extra ticks are idempotent by construction: same bars ->
   same targets -> drift inside the band -> no signals (tested against the ledger).
   Set `rebalance: "4h"` only when intraday bars feed the marks; the logic is the same.

Long-only, fractional units (`fractional_units: true`), `asset_class: crypto`.

## 2. Fees and the expected edge (25 bps default in the sim)

`SimulatedPaperBroker` charges 25 bps per fill on crypto (Alpaca-style taker fee), and
the backtest adds 5 bps slippage per fill; the engine reserves `slippage_buffer_bps`
(10) plus the estimated fee when sizing buys so cash never dips into the reserve.

- A full round trip of the bucket costs 2 x (25 + 5) = **60 bps**.
- Membership changes are the main cost: each enter/exit pair on a 33-50% position costs
  20-30 bps of the bucket. In a trending year (2023-24 style) the 84/28-day dual gate
  flips membership a handful of times per asset -> roughly 1-2% of the bucket per year.
  In a choppy range (2019, 2022 style) eligibility can flip every few weeks -> 3-6%/yr.
- Weight refreshes: with the 5-point band, a vol-targeted position re-sizes only when
  its 30-day vol moves by ~10% relative or the bucket re-prices; expect 10-20% of the
  bucket turned over per week at most -> 0.3-0.7%/month, ~4-8%/yr drag in a volatile
  year, near zero in a calm one.
- **Bar to clear:** the momentum premium net of the regime filter has to exceed roughly
  5-10%/yr over buy-and-hold BTC before the strategy earns its fees. The published
  crypto trend-following literature (and the backtest below) shows that this held in
  2020-21 and 2023-24 and did not in 2019 or 2022; the regime filter's job is to sit
  out the second kind of year, at the cost of late re-entries.

Sweeps worth running before paper: `rebalance_band_pct` 3/5/8 (turnover vs tracking),
`target_vol_pct` 15/20/30, `regime_sma_days` 100/150/200, `long/short_lookback_days`
(84/28 vs 90/30 vs 63/21), `top_n` 2 vs 3 (SOL adds return and drawdown), and
`require_both_positive` on/off.

## 3. Parameters and defaults

| Key | Default | Note |
|---|---|---|
| `universe` | `BTC-USD, ETH-USD, SOL-USD` | add top-N by market cap later; single-venue prices are excluded by the playbook's red-flag rule |
| `long_lookback_days` / `short_lookback_days` | 84 / 28 | 12w / 4w |
| `require_both_positive` | true | absolute-momentum gate |
| `momentum_buffer_pct` | 2.0 | entry above +2%, exit below -2% on the gated returns |
| `regime_buffer_pct` | 5.0 | exit-side buffer on the SMA filter while invested |
| `top_n` | 3 | |
| `vol_window_days` / `target_vol_pct` | 30 / 20 | per-position annualised vol target; portfolio vol ~ target x sqrt(n) x correlation |
| `max_weight_pct` / `gross_cap_pct` | 50 / 100 | no leverage |
| `regime_symbol` / `regime_sma_days` | `BTC-USD` / 100 | sweep 100/150/200 |
| `rebalance` / `rebalance_band_pct` | `daily` / 5.0 | see §1.4-1.5 |
| `fee_bps` | 25 | documentation of the sim schedule the strategy plans around |
| `fractional_units`, `asset_class`, `benchmark`, `slippage_buffer_bps`, `default_size_pct` | true, crypto, BTC-USD, 10, 10 | engine plumbing |

## 4. Data needs

- 1d bars for the universe and the regime symbol, at least `max(84, 100, 30) + 2`
  closes before the first decision (the backtest loads 450 calendar days; the paper
  path relies on the `bars.24x7` job, which currently fetches **1h** bars every 4h -
  see §6).
- The ledger (`positions`, `lots`, `orders`) for the band check; the allocator (or
  `config.bucket_pct`) for the bucket.

## 5. Backtest

`sova backtest crypto_momentum --start 2024-01-01 --end 2026-09-01` (bars backfilled via
the market-data chain - Alpaca served BTC/ETH/SOL daily bars - next-bar-open fills,
5 bps slippage, 25 bps fee, benchmark BTC-USD buy-and-hold and the seeded
random-direction null). Run 2026-09-20, 975 sessions, `backtests` row
`ccca8d5b-f31c-4f3d-bbce-aed2ee8dc76c`:

| metric | strategy | buy & hold BTC | random (seed 42) |
|---|---|---|---|
| total return % | 43.52 | 85.85 | 29.58 |
| CAGR % | 14.51 | 26.17 | 10.21 |
| Sharpe | 0.544 | 0.602 | 0.376 |
| volatility % | 21.3 | 39.6 | 29.0 |
| max drawdown % | -25.5 | -53.1 | -43.6 |
| fills / closed lots / hit rate | 156 / 72 / 0.375 | | |
| fees paid (25 bps) | $12,408 on $100k (~4.6%/yr) | | |

Reading: it does what a vol-targeted trend filter is supposed to do - half the
volatility and half the drawdown of BTC for half the return - but it does **not** beat
buy-and-hold on Sharpe over a window that is mostly one bull leg, and the fee drag is
at the top of the range estimated in §2. It beats the random null clearly
(`sharpe_vs_random` +0.17). Not promotion evidence on its own; the case for paper is the
drawdown profile, to be judged after a bear leg is in the window.

Parameter sweep on the same window (momentum buffer / rebalance band / regime buffer):

| buf % | band % | regime buf % | return % | Sharpe | max DD % | fills | fees $ |
|---|---|---|---|---|---|---|---|
| 2 | 5 | 3 | 42.29 | 0.535 | -27.1 | 160 | 12,847 |
| **2** | **5** | **5** | **43.52** | **0.544** | **-25.5** | **156** | **12,408** |
| 2 | 10 | 3 | 36.99 | 0.487 | -26.8 | 125 | 11,383 |
| 2 | 10 | 5 | 37.40 | 0.490 | -26.8 | 121 | 10,956 |
| 4 | 5 | 5 | 34.72 | 0.461 | -25.6 | 131 | 9,941 |
| 4 | 10 | 5 | 28.67 | 0.408 | -25.8 | 95 | 8,637 |
| 6 | 5 | 5 | 24.50 | 0.370 | -28.0 | 114 | 7,950 |
| 6 | 10 | 5 | 19.69 | 0.324 | -27.6 | 81 | 6,837 |

Wider buffers cut fees but give up far more return (late entries); a wider band saves
~10% of fees for ~5 points of return. The regime buffer 5 vs 3 improved every row, so it
was adopted; buffer 2 / band 5 were kept (best cell, but chosen before the sweep from
the playbook, not fitted to it). One window, one regime - treat as a smoke test.

Synthetic harness tests: an up-trending regime with one falling asset produces trades,
positive P&L, fees > 0 and far fewer fills than sessions (band); a bear regime for
BTC produces zero signals and unchanged equity.

### Results log (`backtests` rows, all 2024-01-01..2026-09-01, run 2026-09-20)

| row | params | signals / trades | note |
|---|---|---|---|
| `da0262a0-e4a1-4ba1-9b4b-9499137cc2cc` | pre-hysteresis (no momentum / regime buffers) | 235 / 234 | the first backtest quoted in §1.2 (92 entries / 68 flip exits); superseded |
| `0f129550-c7b6-48f5-94f5-3742bab41f00` | buffer 2 / band 5 / regime buffer 3 | 160 / 160 | sweep row 1 of the table above |
| `6c58e592-59f4-4353-81f2-c165e0c86731` | buffer 2 / band 5 / regime buffer 3 | 160 / 160 | **duplicate of `0f129550`** (same params, re-run by hand); harmless, ignore |
| `ccca8d5b-f31c-4f3d-bbce-aed2ee8dc76c` | buffer 2 / band 5 / regime buffer 5 (adopted defaults) | 156 / 156 | the headline row above |

The other sweep cells in the table were run without `--persist` and have no row.

## 6. Limitations

- **Daily bars only in the paper path so far.** `bars.24x7` ingests 1h bars; there is
  no 1d crypto ingestion job yet, and `ctx.bars(sym, n, "1d")` therefore returns
  whatever the last backtest backfilled. Before promotion either add a daily crypto
  bars job (jobs.py, not this stream) or make the strategy resample 1h -> 1d.
- Three assets is a thin cross-section; relative momentum barely matters, absolute
  momentum and the regime filter do the work. SOL adds tail risk the vol target only
  partly neutralises (cascades gap through daily closes).
- Weekend and funding-settlement effects (playbook §4, §8) are not modelled: signals
  fire on the 00:00 UTC candle regardless of weekday.
- No event overlay (FOMC/CPI size-down), no OI/funding crowding filter - both are
  playbook §7 risk overlays that need derivative-data ingestion first.
- Vol targeting uses 30 trailing days; a vol spike is met with a smaller size only at
  the next tick, after the loss.
- Backtests over 2024-2026 include one strong bull leg; treat Sharpe with the usual
  three-year-crypto scepticism.
