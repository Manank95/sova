# Research — daily_stock_analysis, market calendars, TimesFM/Kronos feasibility (2026-09-07)

Verified against GitHub/PyPI/HF/vendor docs on 2026-09-07 by a dedicated research pass.

## 1. ZhuLinsen/daily_stock_analysis — MINE patterns, not code

MIT, ~65k stars, Python 3.10+, China/HK/US/JP/KR/TW markets (no India), LiteLLM
multi-provider with key rotation, SQLite per run, GitHub Actions cron as its
scheduler (state is NOT persisted between runs — only report artifacts).

Worth mining into Sova:
- **Output contract**: score bands with named actions, a `guardrail_reason` set
  only when the band and action disagree, `confidence_level` that a
  *deterministic* post-processor caps when input data is degraded, and
  `signal_attribution` (technical/news/fundamentals/market each 0–100) —
  maps onto our decisions.risk_checks + prediction attrs. Anti-flip-flop
  hysteresis ("no buy↔sell swing on one day's move") belongs in P3 strategies.
- **Data-quality pack** fed to the model: per input block status/source/
  warnings/missing_reason + overall score; rule "missing data is not bullish
  or bearish". We add this to the swarm context pack in P2b.
- **Notification routing**: report/alert/system-error channel classes, dedup
  TTL, cooldown, quiet hours, min severity, daily digest; Telegram bot + SMTP
  are $0. Adopt for the daily brief (P2b/P5).

GitHub Actions + hosted Postgres as a $0 always-on scheduler — **LATER**:
Actions cron drifts at the top of the hour and is disabled after 60 idle days
on public repos; Neon free tier (0.5 GB storage, 100 CU-hours, scale-to-zero,
pgvector available, no inactivity pause) fits compute easily — storage is the
constraint (budget ≤50k 1024-d vectors or use halfvec). Prefer Neon over
Supabase (7-day inactivity pause). If adopted: direct endpoint for the batch
job, GitHub OIDC → IAM role for Bedrock (no static keys).

## 2. Market calendars — exchange_calendars confirmed (already adopted)

| | exchange_calendars 4.13.2 | pandas_market_calendars 5.4.0 |
|---|---|---|
| License / wheel | Apache-2.0, pure Python | MIT, pure Python (wraps exchange_calendars) |
| NYSE/NASDAQ | XNYS (rule-based) | NYSE |
| NSE / BSE | no XNSE; **XBOM** precomputed list through 2026-12-25 (fails loudly past coverage) | NSE = BSE list, unbounded (silently all-open past coverage) |
| MCX | none | none |
| CME energy | CMES (generic) | CMEGlobex_Energy (product-specific early closes) |
| 24/7, 24/5 | native | via mirror |
| API | is_open_at_time, next_open/close, sessions_in_range | schedule frames only |

Caveats to act on: XBOM's 2026-01-15 entry is suspect (added Feb 2026 without
rationale); MCX keeps its evening session open on many equity holidays, so
our XBOM-based MCX approximation is wrong on roughly half of them; ICE Europe
(Brent) has no calendar. **Backlog**: a `holiday_overrides` table
(market, date, is_open, source) consulted by the calendar service; a December
job asserting next-year XBOM coverage (`cal.bound_max`); an MCX list of its own.

## 3. TimesFM 2.5 / Kronos on the dev host — Docker-only; Kronos deferred

- torch wheel tags: 2.6.0 is the last version with a wheel that installs on
  glibc 2.26 (`torch==2.6.0` from the PyTorch **CPU index**, not PyPI — the
  PyPI wheel drags ~2.5 GB of CUDA libs). 2.7+ are manylinux_2_28 only; PyTorch
  explicitly dropped Amazon Linux 2. Model inference therefore runs in a
  `python:3.12-slim` sidecar with current torch; the host runs smoke tests only.
- **TimesFM 2.5**: `timesfm==2.0.2` (`[torch]` extra), weights
  `google/timesfm-2.5-200m-pytorch` 925 MB, Apache-2.0 code+weights; pass
  `torch_compile=False` on CPU. ~1–3 min for 500 daily series. **Do not** use
  `timesfm` 3.x (weights under a non-commercial licence). Verdict: LATER (P3/P4)
  as quantile bands for risk overlays, always logged next to a persistence baseline.
- **Kronos**: MIT, 38k stars but 76 commits, 208 open issues, unmaintained since
  Nov 2025, hard `pandas==2.2.2` pin, no KV cache (10–40 min/day CPU for 500
  series). Two open reproducibility issues show Kronos-mini/small **worse than
  persistence** on daily AAPL and ~0 IC after 10 bp costs cross-sectionally.
  Verdict: **DEFERRED pending evidence** (was ADOPT-P2).
