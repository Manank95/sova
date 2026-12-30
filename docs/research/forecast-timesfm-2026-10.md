# TimesFM 2.5 in Sova — what goes in, what comes out, how it is judged, what it is for (2026-10-31 / 2026-11-01)

> **Removed 2026-12-05:** the TimesFM sidecar was switched off on 2026-11-22 after failing the
> gate and its code was removed on 2026-12-05 (how to get it back: docs/operations.md). Stored
> `forecast.timesfm` rows remain; docs/operations.md "Forecast sidecar (removed 2026-12-05)".
> The text below is kept as written.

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
stored 1d bars  ─►  forecast_agent (load ≥300 closes, up to 1,024)
                     │  POST /forecast  (CPU sidecar, docker profile `ml`, 127.0.0.1:8100)
                     ▼
            decile paths  ─►  direction + probability + band  ─►  one PREDICTION per symbol
                                                                  (agent forecast.timesfm)
            persistence null (flat median, bands from 60-day realized vol)
                                                                  (agent forecast.persistence)
                     ▼
            the ordinary scorer grades both after the horizon  ─►  forecast_eval.compare / gate
                     ▼  (only after PASS)
            readers: swarm "quant prior", strategy briefs and confirmations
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

Until PASS **nothing reads the forecasts**: not the swarm packs, not the strategy briefs, not
the event strategies, not the allocator. Today (2026-11-01) the command prints "No scored forecast rows
yet", `Gate: NOT_READY`, and the 18 open rows labelled *unscored* with their latest close vs
median — a snapshot, not a result.

## 7. Utilisation plan once the gate PASSes

In order, each step its own owner decision, each reversible by flipping the gate back:

1. **Quant prior line** (first; lowest risk). The swarm research pack and a strategy's
   daily brief get one extra line per instrument: *"TimesFM 5-session prior: P(up) 0.56 /
   P(neutral) 0.20 / P(down) 0.24 — model-only, no news"*. Labelled as such, never presented as
   a conclusion; the synthesizer may cite it like any other evidence event. Measured by whether
   the swarm's own Brier improves on the names that carry a prior.
2. **Confirmation input for an event strategy** (second). It fires only when
   its own news-driven direction **and** the TimesFM direction for CL=F/XLE agree (both up or
   both down; a neutral prior neither confirms nor vetoes). Requires CL=F's history backfilled
   first. Measured in the backtest gate like every other operator change.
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

## 2026-11-02: TimesFM 3.0

The sidecar moved from TimesFM 2.5 (`timesfm[torch]==2.0.2`, `google/timesfm-2.5-200m-pytorch`,
Apache-2.0) to **TimesFM 3.0** (`timesfm[torch]==3.0.2`, **`google/timesfm-3.0-pytorch@43046b85ec22`**,
HF revision `43046b85ec22d584a13f8098c2ed39c889e129c2` of 2026-09-02; 0.3B parameters, one
1 322.9 MB `model.safetensors` in F32; the repository is not gated). Ledger B40 → R27.

### The licence and the owner's condition

The 3.0 weights are **not** Apache-2.0. The model card says "This model is released under the
TimesFM Non-Commercial License v1.0"; the LICENSE file in the repository
(https://huggingface.co/google/timesfm-3.0-pytorch/blob/main/LICENSE, read 2026-11-02) opens with:

> "Google LLC … is pleased to make available the weights, parameters and inference code for the
> TimesFM Model … freely available for your **non-commercial and non-production use** as set forth
> in this TimesFM Non-Commercial License"

and defines the permitted purpose as:

> "'Non-Commercial Purpose' means use for testing, evaluation, or research not tied to commercial
> gain, production deployment, or revenue generation. This includes internal benchmarking, academic
> research, and experimentation on private or public datasets, provided the results are not used in
> commercial decision-making, client deliverables, or paid products/services. For clarity, use (a)
> for any revenue-generating activity, (b) in direct or indirect interactions with end users or
> production systems, or (c) to train, fine-tune, or distill other models for commercial use, in each
> case is not a Non-Commercial Purpose."

The restrictions also cover the model's **Outputs**: you may not "use … or Distribute the TimesFM
Model (or any Derivative thereof, or any Outputs and data produced by the TimesFM Model), in whole or
in part for any commercial or production purposes". Commercial and production use is offered
separately through Google Cloud (BigQuery ML / Vertex, under the Google Cloud Terms of Service).
The `timesfm` PyPI package itself (the code) stays Apache-2.0.

**Owner decision 2026-11-02:** Sova is one person's non-commercial, non-production, paper-only
research platform — no revenue, no end users, no production system, no client deliverables — which
is the licence's Non-Commercial Purpose, so the 3.0 weights are acceptable **under a standing
condition: if Sova ever goes commercial or hosted (paid users, client deliverables, a hosted
service, or live real-money trading — P7 counts as production use), the sidecar must switch FIRST
to Google Cloud's managed TimesFM or back to the Apache-2.0 2.5 weights.** The condition is
recorded in the `docker/ml.Dockerfile` header, in `compose.yaml`, in docs/operations.md ("Forecast
sidecar", dated note; "Dependency hygiene" item 4) and in the sidecar's own `/health`
(`"license": "non-commercial (TimesFM 3.0)"`), so a future hosted deployment has a machine-readable
flag to refuse on. Rollback is `git checkout` of `docker/ml.Dockerfile` + `docker/ml/app.py` and
`make ml-up` (the 2.5 image is also kept locally as `fin-claude-ml:timesfm-2.5`; the 925 MB 2.5
snapshot stays in the `timesfm_weights` volume until pruned).

### What changed in the sidecar (and what did not)

- `docker/ml.Dockerfile`: `timesfm[torch]==3.0.2` (pure-python wheel; torch still `2.14.1+cpu` from
  the PyTorch CPU index — the host has no GPU), `TIMESFM_REPO_ID=google/timesfm-3.0-pytorch`,
  `python:3.12-slim` unchanged (3.0.2 needs ≥ 3.10). Image 970 MB, `make ml-up` 60 s.
- `docker/ml/app.py`: rewritten on the 3.0 API (`timesfm3.torch`: `ModelConfig(checkpoint_path,
  per_core_batch_size, device="cpu")`, `TimesFM3Evaluator`, `predict_batch(contexts, horizon,
  ts_ids, return_quantiles=True, …)` → one `ForecastOutput` per series whose `.quantiles` is
  `(horizon, 9)` for the deciles 0.1…0.9, median at index 4). Weights are `snapshot_download`ed
  (config.json, model.safetensors and the LICENSE) into the `timesfm_weights` volume and loaded from
  that directory once per process; the model id reported everywhere is `repo@<12-char revision>`.
  Inference options map one-to-one onto the 2.5 flags we ran with: `use_symmetric_averaging=True`
  (← `force_flip_invariance`), `make_positive=True` (← `infer_is_positive`), `sort_quantiles=True`
  (← `fix_quantile_crossing`); `use_znorm=False` because 3.0 normalises internally (CPM iterative
  RevIN; 2.5 used `normalize_inputs=True`). Deterministic: eval mode, dropout off, `inference_mode`,
  fixed seed and thread count. No `torch.compile`.
- **Context.** 3.0's hard cap is 15 360 points (`timesfm3.torch._MAX_CONTEXT_LENGTH`; longer inputs
  are truncated tail-first by the model). The sidecar keeps `TIMESFM_MAX_CONTEXT=1024` so the
  model sees exactly the window the 2.5 sidecar saw (the agent sends the last 1024 closes), truncates
  tail-first itself and reports `context_used`; the env var is clamped to the model's cap.
  Horizons decode in 64-step output patches; `TIMESFM_MAX_HORIZON=128` = two patches.
- **HTTP contract: identical.** Same `POST /forecast` request and response keys, same `GET /health`
  semantics (503 while loading). The backend provider (`timesfm_http.py`), `forecast_agent.py`,
  `forecast_eval.py`, the CLI and the API needed **no change**. One value differs: `mean` is now
  `null` — 3.0 has no mean head (2.5 returned mean + nine deciles), and `attrs.mean_at_h` is
  therefore `null` on 3.0 rows; nothing reads it. `point_head` is 3.0's point forecast, which is the
  median by definition. `/health` gained `license`, `license_url`, `device`, `model_max_context`,
  `input_patch_len`/`output_patch_len` and the `inference` options.

### Measured here (CPU, 4 threads, batch 8)

| | TimesFM 2.5 (2026-10-31) | TimesFM 3.0 (2026-11-02) |
|---|---|---|
| weights | 925 MB, fetched in 4.4 s (hf-xet) | 1 322.9 MB, fetched in 6.9 s (hf-xet) |
| cold load | 10.7 s + 0.7 s warm-up | 13.6 s incl. 0.2 s warm-up |
| 2 series × 5 steps (SPY, QQQ, 1019 bars) | 726 ms inference, 0.85 s total | 414–422 ms inference, 0.83 s total |
| 9 series × 5 steps (forecast universe) | 1.5 s (≈ 170 ms/series) | 1.45 s (≈ 160 ms/series) |
| container RSS | 1.05 GiB idle, ≈ 1.3 GiB after inference | 1.50 GiB idle, 1.53 GiB after inference |
| memory limit | 4 GiB | 4 GiB (unchanged) |
| cost | $0 | $0 |

### Same inputs, two models (dry run on 2026-11-02; nothing registered)

Both sidecars were asked for the 5-session forecast from the same 1019 daily closes ending
2026-10-30 (`sova forecast run --dry-run --provider timesfm --symbols SPY,QQQ`):

| | SPY 2.5 | SPY 3.0 | QQQ 2.5 | QQQ 3.0 |
|---|---|---|---|---|
| last close | 755.72 | 755.72 | 690.54 | 690.54 |
| median at h | 761.10 (+0.71 %) | 764.31 (+1.14 %) | 698.83 (+1.20 %) | 698.43 (+1.14 %) |
| deciles 0.1 / 0.5 / 0.9 | 742.35 / 761.10 / 776.91 | 743.36 / 764.31 / 778.97 | 664.66 / 698.83 / 731.22 | 662.01 / 698.43 / 726.55 |
| 10–90 band width | 4.57 % | 4.71 % | 9.64 % | 9.35 % |
| P(up / neutral / down) | 0.561 / 0.198 / 0.241 | 0.641 / 0.160 / 0.199 | 0.583 / 0.095 / 0.321 | 0.571 / 0.105 / 0.324 |
| call | up, 0.56 | up, 0.64 | up, 0.58 | up, 0.57 |

Same decile shape (nine monotone paths of `horizon` steps, deciles 0.1…0.9), same mapping to a
call; 3.0 is a little more confident on SPY and all but identical on QQQ. The full-universe dry run
(9 names; CL=F still skipped for < 300 bars) called SPY/QQQ/IWM/GLD up and XLE/TLT/BTC-USD/^NSEI/
RELIANCE.NS neutral. None of this is evidence of skill — it is one snapshot; the gate below decides.

### Comparability of the 2.5-origin rows, and the gate

- The agent key is unchanged (`forecast.timesfm`): the scorer grades 2.5 and 3.0 rows the same way,
  and every prediction row carries **`attrs.model`** — `google/timesfm-2.5-200m-pytorch@1d952420fba8`
  for the 2026-10-31 / 2026-11-01 rows, `google/timesfm-3.0-pytorch@43046b85ec22` from the first 3.0
  run (the 22:40 UTC `forecast.daily` job of 2026-11-02 onwards). **The 2.5-origin predictions stay
  scored under their stored model id**; `sova forecast show <symbol>` prints it per row, and
  `forecast_eval` already reads it into each row (`model`), so the comparison **can** be split by
  model.
- Honest caveat: `sova forecast compare` / `gate_status()` currently **pool by agent**, not by
  model; the first verdict (≥ 40 scored rows per agent) would mix the ~18 open 2.5 rows with 3.0
  rows. Section 8's rule stands — "a different model is a different agent" — so the follow-up is a
  `--model` filter (or a per-model breakdown) in `forecast_eval` / `sova forecast compare`, and the
  3.0 evaluation clock starts 2026-11-02. Until that split exists, read any mixed verdict as
  provisional.
- Owner's stance, verbatim: **"we shouldn't block/allow anything purely based on its forecast."**
  This is already the policy and 3.0 changes nothing about it: forecasts are never an input to the
  risk engine or the allocator (section 7, item 4), nothing reads them while the gate says
  `NOT_READY` (fewer than 40 scored rows) or `FAIL`, and after a `PASS` they appear at most as a
  **labelled quant prior line** in research packs and briefs — evidence a synthesizer may cite, never
  a veto or a go.
