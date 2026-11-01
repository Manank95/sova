# TimesFM 2.5 in Sova — what goes in, what comes out, how it is judged, what it is for (2026-10-31 / 2026-11-01)

Plain-language companion to `backend/sova/intelligence/forecast_agent.py`,
`backend/sova/intelligence/forecast_eval.py`, `backend/sova/providers/forecast/` and the
"Forecast sidecar" section of docs/operations.md. Everything here is paper research; **nothing
trades on a forecast**, and nothing *reads* one until the gate in section 6 says PASS.

## 1. What TimesFM is and how it fits

TimesFM 2.5 is Google's open-weights (Apache-2.0) **time-series foundation model**: 200 M
parameters trained on a large corpus of numeric series (not on our data, not on news). You hand
it a sequence of numbers and a number of steps; it returns, for each step ahead, a set of
**quantiles** — the 10th, 20th, …, 90th percentile of where it thinks the value will be. It knows
nothing about what the series *is*: SPY's closes and a thermometer look the same to it. That is
the point: it is a pattern-only, zero-shot baseline, and it is free.

Where it sits in Sova:

```

Why a Docker sidecar: this host's glibc (2.26) cannot run a current `torch`, and TimesFM 2.5
needs one. The container (`docker/ml.Dockerfile`, `docker/ml/app.py`) holds `torch 2.14 CPU` +
`timesfm 2.0.2` and the 925 MB weights in a volume; the worker reaches it at `http://ml:8000`,
the host CLI at `http://127.0.0.1:8100`. Loopback only. Measured: 9 series × 5 steps in 1.5 s,
≈ 1.3 GiB RSS, **$0** (docs/research/deferred-for-host-limitations.md, TimesFM row).

## 2. Inputs (exactly what the model sees)

| Input | Value | Where set |
|---|---|---|
| Universe | `forecast_core` (universes.yaml): SPY, QQQ, IWM, XLE, GLD, TLT, BTC-USD, ^NSEI, RELIANCE.NS, CL=F | `SOVA_FORECAST_UNIVERSE` |
| Series | the last **1,024 closed daily closes** of each name (cap `CONTEXT_BARS`); fewer when the table is shorter — the row records how many (`attrs.context_bars`) | `forecast_agent.load_series` |
| Minimum history | **≥ 300** closed daily bars, else the name is skipped (CL=F today: history not backfilled) | `MIN_HISTORY_BARS` |
| Freshness | the last close must be ≤ 4 days old (Friday is fine on Monday evening); older → skipped, never forecast from a stale anchor | `MAX_STALE` |
| Horizon | **5 sessions** on the instrument's own calendar (US/NSE sessions; BTC = 5 × 24 h) | `SOVA_FORECAST_HORIZON_SESSIONS` |
| Quantiles asked for | deciles 0.1 … 0.9 (TimesFM's native heads; the null produces the same set) | `DEFAULT_QUANTILES` |
| Schedule | `forecast.daily` 22:40 UTC Mon–Fri, after `bars.us` | `SOVA_CRON_FORECAST` |
| Not inputs | news, fundamentals, volume, other symbols, calendars, the owner's views — none. Model-only. | — |

A "closed" bar matters: a bar whose session has not ended yet is a live print, and it is dropped
so the forecast is anchored on a real close (`last_close`) that the scorer will also use as p0.

## 3. Outputs and how they become a prediction

The sidecar returns, per symbol, nine **price paths** (one per decile) of 5 values each, plus a
mean path. Sova reads the paths **at step 5** (the horizon) and derives:

1. **median** = the 0.5 path at step 5; **move** = median / last − 1.
2. **direction**: `up` if move ≥ +0.5 %, `down` if ≤ −0.5 %, else `neutral`. The 0.5 % is the
   scorer's own neutral band, so the call and its grading share one definition.
3. **probabilities**: the deciles are turned into a cumulative distribution F (straight lines
   between the nine points, extended linearly in the tails). Then
   P(down) = F(last × 0.995), P(up) = 1 − F(last × 1.005), P(neutral) = the rest.
   The registered `confidence` is the probability of the *called* class (clamped to 0.05–0.95);
   all three are stored as `attrs.p_up / p_neutral / p_down` (rows since 2026-11-01) and can be
   recomputed from the stored deciles for older rows.
4. **band**: for a directional call `[0.5 %, |far-decile move|]` (q0.9 for up, q0.1 for down),
   for neutral `[–, 0.5 %]`; the scorer's `magnitude_in_band` reads it.
5. **horizon_end** = the close of the 5th session after the anchor; **horizon_start** = the
   anchor close, so the scorer's p0 is the close the model saw.

The **persistence null** (`forecast.persistence`) goes through exactly the same steps, but its
paths are flat at the last close with bands from the last 60 daily log-returns scaled by √k —
"no information beyond recent volatility". Its median never moves, so its call is always
`neutral` and its confidence is P(|move| ≤ 0.5 %).

Everything needed to re-derive the above is in the prediction row (`attrs`): model id, context
size, the deciles at h as `{level: price}`, the full decile paths, last close, horizon sessions,
band, probabilities. `sova forecast show SPY` prints it.

### Worked example — the stored SPY row of 2026-10-31

Anchor: SPY closed **755.72** on 2026-10-30 (20:00 UTC). 1,019 closes were fed. TimesFM's
deciles **at step 5** (the 2026-11-06 close):

| q | 0.1 | 0.2 | 0.3 | 0.4 | **0.5** | 0.6 | 0.7 | 0.8 | 0.9 |
|---|---|---|---|---|---|---|---|---|---|
| price | 742.35 | 750.14 | 754.52 | 758.48 | **761.10** | 765.45 | 767.94 | 772.69 | 776.91 |

- median move = 761.10 / 755.72 − 1 = **+0.71 %** ≥ 0.5 % → call **up**.
- band edges: 755.72 × 0.995 = **751.94**, 755.72 × 1.005 = **759.50**.
- F(751.94): between q0.2 (750.14) and q0.3 (754.52) → 0.2 + (751.94 − 750.14)/(754.52 − 750.14) × 0.1 = **0.241** = P(down).
- F(759.50): between q0.4 (758.48) and q0.5 (761.10) → 0.4 + (759.50 − 758.48)/(761.10 − 758.48) × 0.1 = **0.439**.
- P(up) = 1 − 0.439 = **0.561** → registered confidence **0.56**; P(neutral) = 0.439 − 0.241 = **0.198**.
- band = [0.5 %, (776.91/755.72 − 1) = 2.80 %].
- Registered claim: *"SPY closes more than 0.5% above 755.72 by the 2026-11-06 close (5 sessions):
  google/timesfm-2.5-200m-pytorch@1d952420fba8 median 761.10 (+0.71%)"*.

The null's SPY row from the same run: flat median 755.72, deciles at step 5 from 742.14 (q0.1) to
769.54 (q0.9); P(down) 0.363, P(neutral) **0.274** (its registered confidence 0.27), P(up) 0.363.

What the like-for-like metrics would say on 2026-11-06 (section 6), for three possible closes:

| SPY closes at | realized class | 3-way Brier TimesFM / null | CRPS % TimesFM / null | who wins |
|---|---|---|---|---|
| 765.00 (+1.23 %) | up | **0.290** / 0.612 | **0.49** / 0.79 | TimesFM on both |
| 756.00 (+0.04 %) | neutral | 1.017 / **0.791** | 0.58 / **0.35** | null on both |
| 745.00 (−1.42 %) | down | 0.930 / **0.613** | 1.50 / **0.95** | null on both |

(3-way Brier = Σ over up/neutral/down of (p − outcome)²; 0 is perfect, 2 is the worst, a
know-nothing ⅓/⅓/⅓ forecast scores 0.667. CRPS is the average "pinball" distance between the
nine quantiles and the realized close, in % of the anchor; lower is better and it rewards bands
that are both narrow and right.)

## 4. What was registered on 2026-10-31 (first live run, 09:54–09:56 UTC)

Both agents, horizon 5 sessions, from the DB (`sova forecast show <symbol>`):

| Symbol | Context | TimesFM call (conf) — median, move | Null call (conf) | Horizon ends (UTC) |
|---|---|---|---|---|
| SPY | 1,019 | **up** (0.56) — 761.10, +0.71 % | neutral (0.27) | 2026-11-06 21:00 |
| QQQ | 769 | **up** (0.57) — 698.00, +1.08 % | neutral (0.16) | 2026-11-06 21:00 |
| XLE | 1,019 | **up** (0.54) — 70.54, +0.77 % | neutral (0.13) | 2026-11-06 21:00 |
| BTC-USD | 1,024 | **down** (0.56) — 76,312.71, −1.14 % | neutral (0.09) | 2026-11-05 00:00 |
| IWM | 769 | neutral (0.17) — 280.12, +0.27 % | neutral (0.21) | 2026-11-06 21:00 |
| GLD | 769 | neutral (0.14) — 354.96, −0.24 % | neutral (0.12) | 2026-11-06 21:00 |
| TLT | 769 | neutral (0.29) — 81.90, +0.06 % | neutral (0.25) | 2026-11-06 21:00 |
| ^NSEI | 1,024 | neutral (0.21) — 23,120.64, +0.29 % | neutral (0.25) | 2026-11-06 10:00 |
| RELIANCE.NS | 1,024 | neutral (0.13) — 1,164.39, −0.04 % | neutral (0.13) | 2026-11-06 10:00 |
| CL=F | — | skipped: fewer than 300 stored daily bars | skipped | — |

18 predictions, model `google/timesfm-2.5-200m-pytorch@1d952420fba8`, null `persistence-vol60`.
Four directional calls, five neutral; the null is neutral everywhere by construction.

## 5. Why the first evidence arrives on/after 2026-11-06 — and the real answer in December

A prediction can only be graded when its horizon has ended **and** that session's daily bar is
stored: BTC-USD matures 2026-11-05 00:00 UTC, the US/NSE names at the 2026-11-06 close (bars land
at 21:15 UTC for the US), so `sova score` writes the first 18 outcomes on 2026-11-06/07. One
batch proves nothing: nine names moving together over the same week is closer to one observation
than to nine. The gate (section 6) asks for **40 scored rows per agent**, which the daily job
produces in ≈ 5 trading weeks (early December 2026); the first PASS/FAIL verdict is therefore a
December question, and a stable one needs 2–3 months.

## 6. The judging problem (B36) and the gate that replaces it

The scorer grades every agent on a **binary Brier** of its `confidence` in the graded outcome.
For the null that is a trap in its favour: it always says `neutral` with p ≈ 0.09–0.27, so when
the band breaks it scores p² (≈ 0.02) and when the band holds (1−p)² (≈ 0.6) — on average about
p(1−p) ≈ 0.1–0.2. A **perfectly calibrated** directional call at 0.56 scores on average
0.56 × 0.44² + 0.44 × 0.56² ≈ 0.25. So "TimesFM must beat the null on hit-Brier" could never be
won, even by an oracle that knows the direction 56 % of the time. The scorer and `confidence`
stay as they are (they serve every agent); the **comparison** moves to metrics that treat both
agents alike, computed on read from the stored deciles (`forecast_eval.py`, `sova forecast
compare`, `GET /api/v0/forecast/compare?days=`):

- **3-way Brier** over P(up) / P(neutral) / P(down) vs the realized class (band ± 0.5 % around
  the anchor the model saw).
- **CRPS** of the quantile path at the horizon vs the realized close, in % of the anchor.
- **Coverage** of the 10–90 % band (≈ 80 % when calibrated) and the **directional hit rate**
  on rows where the median moved ≥ 0.5 % (TimesFM only — the null never calls a direction).
- The **paired** TimesFM − null difference per (symbol, horizon) with a bootstrap 90 % CI.

**Gate** (`forecast_eval.gate_status`):

| Verdict | Condition |
|---|---|
| `NOT_READY` | fewer than 40 scored rows for either agent, or fewer than 40 paired rows |
| `PASS` | TimesFM's mean 3-way Brier **and** mean CRPS are both lower than the null's, each with a paired bootstrap 90 % CI that excludes 0 |
| `FAIL` | anything else (including "better on one metric only") |

## 7. Utilisation plan once the gate PASSes

In order, each step its own owner decision, each reversible by flipping the gate back:

3. **`forecast_momentum` candidate strategy** (third, only if calibration holds for 2+ months
   of PASS): long the names TimesFM calls up with P(up) ≥ 0.6, flat otherwise, 5-session hold,
   on the `forecast_core` ETFs; registered at `backtest` and promoted through the same evidence
   gate as the other strategies. If the gate ever reads FAIL for a month, the strategy is paused.
4. **Never** in the risk engine or the allocator: those stay deterministic code on realized
   calibration tables (design §9); a model's probability is evidence for a strategy, not a
   position-sizing input.

Cost of all of the above: **$0** — CPU inference in the sidecar, no API, no tokens; the only
spend is the ≈ 1.3 GiB of RAM the container holds.

## 8. Operating notes

- `make ml-up` / `make ml-health` start and probe the sidecar; `make forecast-run` registers a
  manual batch (idempotent per session); `make forecast-show SYMBOL=SPY` shows one name with the
  derived probabilities; `make forecast-compare [DAYS=30]` prints the tables and the verdict.
- The gate is **computed on read** — no table to migrate, no new store; re-running it is free.
- Older rows (before 2026-11-01) lack `p_up/p_neutral/p_down`; the evaluator recomputes them from
  `quantiles_at_h` (or the last step of `quantile_paths`) and reports rows it cannot read.
- Do not move to `timesfm` 3.x in the sidecar without re-running this evaluation from scratch —
  a different model is a different agent.
