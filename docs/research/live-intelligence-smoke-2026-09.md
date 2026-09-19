# Live intelligence smoke — first real Bedrock runs (2026-09-19)

Owner's personal AWS profile, region **us-west-2**, chat model
`us.anthropic.claude-haiku-4-5-20251001-v1:0`, embeddings `amazon.titan-embed-text-v2:0`
(1024-dim). Everything below ran against the dev Postgres with real ingested
news; no paper or live orders exist yet (P3).

## What ran

| Step | Input | Result | Tokens (in/out) | Wall time |
|---|---|---|---|---|
| `sova ingest --hours 96` | 33 sources | 989 docs, 951 events, 22 dups; Tiingo News 403 (not in free plan, now disabled) | — | 19 s |
| `sova triage --limit 150` | newest 150 events | 150 triaged, **10 queued for swarms (≥0.6)**, 1 injection flag | 184,030 / 36,001 | 5 min |
| `sova embed --limit 2000` | 1,711 events | 1,711 embedded, 22 near-duplicates collapsed | Titan, negligible | 5 min + 35 s |
| `sova swarm --max 3` (before fix) | Fed hike, BoJ hike, Saudi jets | **0 candidates** — empty instrument scope | 3 × ~54k / ~2k | 73 s total |
| `sova research <fed>` (after fix) | Fed hike | 14 claims, 16 edges, 6 candidates, 4 finals, **1 registered**, 3 rejected (signed magnitudes) | 106,884 / 14,829 | 2 min 14 s |
| `sova swarm --max 2` (all fixes) | Iran-war oil; US–China talks | oil: 14 claims, 13 edges, 6 cands, **3 registered**; talks: synthesizer **abstained** (scheduled event, outcome unknown) | ~106k / ~12k each | 3 min 54 s |

Cost at Haiku 4.5 list prices ($1 / $5 per M): triage ≈ **$0.0024 per event**
(15-event batches), one swarm ≈ **$0.18**. A day of 1,000 events triaged plus ~10
swarms ≈ $4.20 before prompt caching.

## Triage quality (150 fresh events)

Importance distribution: 4 / 28 / 38 / 28 / 21 / 21 / 8 / 2 across 0.0–0.8 buckets.
The ten events at ≥0.6 were exactly the week's macro headlines: Fed hike
(0.75), Trump tariff powers vs China/India (0.70), Russia sanctions bill
(0.69), BoJ hike to a 31-year high (0.65), Iran-war oil/rates hit to
consumers (0.65), $24.3bn Saudi fighter deal amid Houthi escalation (0.65),
China fiscal pullback, Greer/Bessent China talks, ECB tightening, BoJ/yen
(0.60). GDELT CAMEO fragments ("Village coerced", "Kharkiv assaulted Unicef")
scored 0.05–0.35 — the noise floor behaves. Rationale text is specific
(mechanism, source grade, affected symbols such as SPY/TLT/IWM/HYG). The one
injection flag was a spliced, incoherent summary; the model called it out as
suspicious rather than reasoning over it.

## What the swarm got wrong, and what changed

1. **Empty scope → zero candidates (lesson 0011).** Scope only held
   instruments linked to entities on the event; macro headlines link to
   "Federal Reserve"/"United States", which own no instruments. The
   chain-of-events role abstained *correctly*. Fix: `_scope_instruments` =
   entity-linked ∪ triage `affected_symbols` ∪ macro proxy universe
   (ETF/index/future/forex/crypto, always; capped at 60). Seed gained 13
   proxies (TLT, IEF, HYG, UUP, FXY, EEM, FXI, INDA, EWJ, XLF, XLU, ITA, ^VIX).
2. **Unresolved edges.** Analysts wrote `JPY`, `DXY`, `Emerging Markets`,
   `Small Caps`, `Red Sea shipping`; the resolver knew only exact entity
   names. Fix: the pack lists a graph vocabulary (all entities by kind) and
   `resolve()` honours seed aliases; seed gained central banks, currencies and
   market segments (20 entities). In the last run no edge was dropped.
3. **Signed magnitude bands.** 3 of 4 Fed predictions were rejected as
   `magnitude_min_pct > magnitude_max_pct` because the model wrote
   `-1.2 … -3.0` for a down move. Fix: magnitudes are absolute, direction
   carries the sign; normalised before registration.
4. **Weekend horizons.** A Saturday-morning swarm proposed 48h horizons that
   end before a single US session close. Fix: the pack has a **Clock** section
   (now + open/closed + next open per market) and `scoreable_horizon` snaps
   `horizon_end` to at least the first session close of the target's market
   (`attrs.horizon_extended_to` records it). The scorer now waits 60 h after
   `horizon_end` before declaring a prediction unscorable (`pending`).
5. **Provider hiccup killed a 5-minute run (lesson 0012).** One Titan
   `ModelErrorException` aborted embedding and the report said `embedded=0`
   while ~1,400 vectors had in fact been committed. Fix: `with_retry` on
   transient Bedrock codes (adaptive botocore retries too), per-item fallback,
   per-batch flush, true counts in the report.
6. **All roles shared one `started_at`** (DB transaction timestamp). Fix:
   wall-clock in `start_run`; per-role timings now visible (analysts 12–18 s,
   chain 36 s, devil 27 s, synthesizer 10 s).

## Registered predictions (all `mode=live`, `status=open`)

| Target | Direction | Band | Conf | Horizon | From |
|---|---|---|---|---|---|
| DX-Y.NYB | up | 0.4–0.9% | 0.65 | 48 h (to Mon 08:55 UTC; registered pre-fix, will sit `pending` until Monday's bar) | Fed hike |
| CL=F | up | 2–5% | 0.55 | 72 h | Iran-war oil |
| BNO | up | 2–6% | 0.60 | 72 h | Iran-war oil |
| USO | up | 1.5–4.5% | 0.50 | 96 h | Iran-war oil |

Each carries a falsifier, base-rate note, priced-in check and the devil's
advocate haircut in `attrs`. The synthesizer dropped XLE/TLT/USDINR/SPY on the
oil event and abstained entirely on the US–China talks (a scheduled meeting
with no outcome yet) — both are the behaviour the analyst-standards skill
asks for. `sova score` will mature these from Tuesday.

## Open items surfaced (tracked in docs/blockers-and-open-items.md)

- **B11 — 1d bar timestamps are session *start* (04:00 UTC = midnight ET)**, so
  `_close_on_or_before(horizon_end)` can pick a bar whose close is after the
  horizon. Scorer must compare on session-close time (calendar-aware) before
  the first live predictions mature.
- Prompt caching / per-role skill trimming: every role re-sends ~17–25k tokens
  of skills + pack; caching the shared prefix should cut swarm cost ~60%.
- Triage suggested `CNY=` (unknown symbol) — consider USDCNY=X in the universe.
- 7 `event.triaged` messages still queued (BoJ, sanctions bill, ECB, China
  fiscal…); `make swarm-smoke` drains one at a time.
- Parallelise Titan embedding (sequential 1,700 calls ≈ 5 min).

## Addendum (same day): B11 and prompt caching

- **B11 fixed.** `knowledge.calendar.bar_close_time(market, ts)` turns a daily
  bar's session-start stamp into the moment its close became known; the scorer
  now picks baseline/end closes and in-horizon ranges by that time. Regression
  test: a horizon ending Monday 15:00 UTC must not score against Monday's close.
  The synthetic retrodiction fixture moved from +6.69% to +6.22% for the same
  reason (the 06-10 close was not known at 12:00 UTC).
- **Prompt caching live.** System prompt split into a byte-identical baseline
  skill block (cached) and a role block. Measured on one swarm: baseline
  14,635 tokens written once, then `cacheReadInputTokens=14,635` on each of the
  next four roles; uncached input per role 4.2k–10.5k (chain-of-events retried
  once → 18.9k). Per swarm ≈ 50k uncached + 88k cached-read + 15k output ≈
  **$0.14** (was $0.18); output tokens now dominate. Triage batches share the
  same mechanism (constant system prompt).
- The sanctions-bill swarm abstained (grade-D single source, no bill text),
  and triage suggested `XOP` outside the universe — a candidate for the seed.
