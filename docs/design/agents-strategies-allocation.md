# Agents, strategies, scheduling, and fund allocation

*Design for owner review — 2026-09-05. Covers P2–P4 behaviour; the schema for
all of it already exists from P0 (agents, skills/skill_versions, agent_runs,
agent_messages, strategies, signals, decisions, allocations, risk_limits,
backtests, predictions). One schema addition is made in P1 (see §7).*

## 1. Two different things: agents and strategies

- **A strategy is a capital-bearing policy.** It owns a capital bucket, a set
  of markets, a schedule, a code module, versioned skill docs, and DB params.
  Its P&L, calibration, and drawdown are measured in isolation. Strategies are
  what the allocator funds and the risk engine constrains.
- **An agent is a role.** It has skills, a model tier, a run frequency, and a
  mailbox on the message bus. Agents *produce* knowledge (events, edges,
  predictions) or *operate* a strategy. Research agents are shared by all
  strategies; each strategy has exactly one operating agent (which may be
  plain code with no LLM at all).

Rule of thumb: **anything that moves money is a strategy; anything that
thinks is an agent; anything that says no is the risk engine.**

## 2. Agent roster

| Agent | Kind | Brain | Runs | Produces |
|---|---|---|---|---|
| Orchestrator | orchestrator | frontier (chat) / code (routing) | always-on worker | spawns research, routes messages, answers the dashboard chat |
| Ingest agents (one per source) | ingest | code, no LLM | per-source cadence (§4) | documents, bars |
| Triage | research | cheap tier | every 15 min on new documents | importance/novelty/market-relevance scores; `event.triaged` messages |
| Geopolitics & macro analyst | research | frontier | on trigger | events, edges, macro claims |
| Sector & company analyst | research | frontier | on trigger | filings-based claims, fundamentals notes |
| Flow analyst | research | cheap + code | daily after filings load | 13F/Form 4/congressional flow events |
| Chain-of-events analyst | research | frontier | on trigger | second-order edges (`causes`/`amplifies`), candidate predictions |
| Devil's advocate | research | frontier | paired with every candidate prediction | bear case, `contradicts` edges, confidence haircut |
| Synthesizer | research | frontier | end of a research swarm | **pre-registered predictions** with horizon + confidence + evidence |
| Strategy operators (one per strategy, §3) | strategy | varies | per strategy schedule | signals → decision requests |
| Allocation reviewer | strategy | frontier | monthly + on kill-switch | *proposed* allocation changes (never executes) |
| Retrospection scorer | risk | code | daily after close | matured predictions scored; calibration tables |
| Self-improvement reviewer | research | frontier | weekly | *staged* skill versions with evaluation evidence |

The **risk engine and allocator are deterministic code**, recorded as actor
kind `risk_engine`/`system`. They are intentionally not agents: no LLM ever
sits between a signal and the "no".

Model tiering (TradingAgents-derived): triage and flow parsing run on the
cheap tier (Bedrock Haiku-class or local Ollama); anything that writes a
prediction or an edge runs on the frontier tier. The tier is set per agent
in `agents.default_model` and overridable per run.

### The research swarm, step by step

1. Ingest writes a document. Triage scores it. Score ≥ threshold, or an
   entity on a strategy watchlist, or a link to an open prediction → the
   orchestrator opens a **research swarm** (an `agent_runs` tree with a parent
   run).
2. Analysts run in parallel on the same evidence and write claims/events/
   edges. Everything they write carries provenance (`extracted` vs `inferred`).
3. The chain-of-events analyst walks the graph 2–4 hops out from the trigger
   ("who pays more, who benefits, what's the timing") and drafts candidate
   predictions, each pointing at an instrument or entity, a direction, a
   magnitude band, and a horizon.
4. The devil's advocate attacks each candidate; the synthesizer resolves
   the debate into **pre-registered predictions** (immutable once written).
5. The orchestrator publishes `prediction.registered`; strategy operators
   subscribed to that instrument/market/horizon wake up.

A prediction is *not* a trade. It is a scoreable claim that a strategy may or
may not act on. Calibration is scored on predictions, P&L on strategies —
so an agent can be well-calibrated while a strategy using it loses money
(costs, sizing), and vice versa. Both are visible.

## 3. Strategy cohort and who operates each

| Strategy | Markets | Operator brain | Horizon | News-dependent | Primary schedule |
|---|---|---|---|---|---|
| Quant momentum US | US equities/ETFs | code only | weeks–months | no | daily after US close; rebalance weekly |
| Quant momentum India | NSE equities | code only | weeks–months | no | daily after NSE close (EOD data); rebalance weekly |
| Crypto momentum | BTC/ETH + top-N | code only | days–weeks | no | every 4h, 24/7 |

Each strategy is a Python module implementing one protocol —
`universe()`, `on_schedule()`, `on_event()`, `on_bar()` — plus a skill doc
the operator loads, plus params in `strategies.config`. Code-only strategies
simply never call the LLM. Every strategy loads the **domain seed pack**
(sectors, market calendars, instrument constraints, macro/commodity/forex
playbooks) so no agent starts financially illiterate.

Incubation: a new strategy starts with `status='backtest'`, needs a passing
`backtests` row to move to `paper`, and needs ≥ N paper trades with
calibration/Sharpe above the null baseline before the owner may grant it a
real allocation (P7). No exceptions for owner-authored strategies — they get
the same scoreboard, just closer monitoring on the dashboard.

## 4. Who runs when (the daily rhythm)

All times are stored in UTC; the calendar skill knows session hours
(NYSE 09:30–16:00 ET, NSE 09:15–15:30 IST, MCX 09:00–23:30 IST, forex
Sun 17:00 ET–Fri 17:00 ET, crypto 24/7) and exchange holidays.

| When | What | Who |
|---|---|---|
| continuous | RSS every 10–15 min, GDELT every 15 min, EDGAR every 30 min, ticker news hourly, macro (FRED/EIA) daily, bars at each session close + intraday for active hour-scale strategies | ingest agents |
| every 15 min | triage new documents → maybe open a swarm | triage, orchestrator |
| on trigger | research swarm (≤ ~10 min wall clock) | analysts, devil's advocate, synthesizer |
| 03:00 IST / 08:30 IST | overnight → India brief | analysts |
| 04:00 ET | overnight US brief (Asia/Europe sessions, futures, news) | analysts |
| 15:45 ET | intraday strategies flat; leveraged-ETF max-holding constraint enforced structurally | risk engine |
| session close (+15 min) | bars, snapshots, quant signals, position monitors | ingest, quant operators |
| 23:00 UTC daily | retrospection: mature predictions with `horizon_end` passed → score → calibration tables | scorer |
| Saturday | backtest refresh, calibration report, self-improvement review → staged skills | reviewer |
| 1st of month | allocation review → proposal to owner | allocation reviewer |

Concurrency: the worker runs strategies as independent scheduled jobs.
Strategies in different markets naturally run at different hours; when they
overlap (US momentum + crypto, say) they still never share a capital bucket, so
there's no contention except at the portfolio-level risk checks, which are
serialized per portfolio.

## 5. Fund allocation

Capital flows through **seven layers**, from most to least owner-controlled:

1. **Owner reserve** — `portfolios.reserved_capital`. Untouchable by any
   agent or strategy. Yours for manual decisions.
2. **Owner hard bounds per strategy** — `allocations.min_pct` / `max_pct`.
   Agents can never move a strategy outside these.
3. **Base targets** — `allocations.target_pct` set by you (sum ≤ 100 −
   reserve). This is the "when I put in X, this % goes here" view.
4. **Dynamic tilt within bounds** — the allocator (code) computes a score
   per strategy from **realized** evidence only: calibration (Brier) of the
   predictions it acted on, paper/live Sharpe vs the null baseline, current
   drawdown, recent hit rate, regime fit. Score maps to a tilt of ± a few
   points, clamped to [min, max], then renormalized. Self-reported confidence
   never enters this layer — only outcomes do. Every change writes an
   `allocations` row with `rationale` and `set_by_kind='system'`.
5. **Per-trade sizing inside the bucket** — the strategy's own rule (e.g.
   risk 0.5 % of its bucket per trade given stop distance; or equal-weight
   top-N for momentum). The risk engine checks it against instrument and
   exposure caps.
6. **Kill rules** — `loss_limit_pct` per strategy freezes it (`status='paused'`,
   open positions closed or handed to the owner per config) and pages you;
   `profit_limit_pct` optionally harvests gains back to reserve. A
   portfolio-level daily-loss circuit breaker sits above all strategies.
   Limits can be owner-set or *suggested* by the allocation reviewer — but
   suggestions are proposals until you accept them on the allocation view.
7. **Incubation** — unproven strategies hold a *virtual* allocation
   (paper P&L tracked, no real capital) until they clear §3's bar.

Worked example (paper): capital 100 000, reserve 20 %.

| Strategy | Base | Bounds | Tilt (month 3) | Effective |
|---|---|---|---|---|
| An event strategy | 20 | 10–25 | −3 (two misses, drawdown 6 %) | 17 |
| A strategy that reads the news | 25 | 15–35 | +2 (calibration 0.18 Brier, beats null) | 27 |
| A new strategy | 10 | 0–15 | incubating → virtual | 0 real / 10 virtual |
| US momentum | 15 | 10–20 | +1 | 16 |
| India momentum | 10 | 5–15 | 0 | 10 |
| **Total deployed** | 80 | | | 70 + 10 idle → reserve-adjacent cash |

Idle capital from incubating strategies sits as cash, not redistributed
automatically — redistribution is an owner decision the reviewer may propose.

Cross-strategy exposure: two strategies may both be long crude. The risk
engine aggregates exposure per instrument, per sector/theme, and per
currency across strategies before approving any decision, so buckets are
independent for *attribution* but not for *risk*. INR positions are
converted to the base currency at the latest FX bar for exposure math.

Conflicts: if two strategies emit opposite signals on the same instrument,
both are recorded and both may execute inside their own buckets — attribution
stays honest — but the risk engine's net-exposure check blocks the pair if
the round-trip would only pay fees. Netting is a P3 parameter, default on.

## 6. Self-improvement without self-deception

A strategy operator or the weekly reviewer may propose a new
`skill_versions` row (status `staged`) with an `evaluation` blob: the
backtest id it beat, the calibration delta, the paper window. Promotion to
`active` requires the evidence to beat the incumbent on the same window and,
for parameter changes, a walk-forward check. Nothing promotes itself — the
reviewer stages, the scoreboard decides, and you can veto from the
dashboard. Every signal and prediction records the exact `skill_version_id`
that produced it, so a regression is traceable to the version that caused it.

## 7. Schema additions made in P1

Per-strategy attribution needs `strategy_id` on `orders`, `lots`, and
`positions` (positions become unique per portfolio + strategy + instrument),
plus a `paused` strategy status for kill rules. Migration `0002` adds them.

## 8. How this looks on screen (P5 preview — to refine then)

- **Session ribbon** across the top: which markets are open right now, next
  open/close, and which strategies are "armed" in each.
- **Swimlane board**: one row per strategy, x-axis = today; cards are
  decisions/orders coloured by market, with pending/approved/rejected state
  and the risk checks on hover. This is how concurrent multi-market activity
  reads at a glance without mixing the books.
- **World map** (right): active events + money-flow arrows sized by
  importance, click → the event and its chain.
- **Prediction ledger rail**: open predictions with confidence, horizon
  countdown, and the agent that made them; matured ones fade to scored.
- **Portfolio view**: treemap capital → strategy → market → position; each
  strategy's equity curve against its null baseline; the calibration
  leaderboard.
- **Allocation view**: sliders with min/max locks, the reserve, the current
  tilt drawn as a delta on each slider, and a "what changed and why" log.
  Proposals from the reviewer appear as diffs to accept or reject.
- **Trade drawer**: the full chain event → prediction → signal → decision
  (with risk checks and reason) → order → fills → lots, plus the skill version.
- **Chat dock**: the orchestrator, with the same audit chain as its source of
  truth ("why did the crude strategy sell on Tuesday?").

## 9. How the risk engine and allocator say "No" (deterministic, no LLM)

Both are pure functions of database state. Each check reads inputs, returns
`RiskCheckResult(check, passed, detail)`, and the verdict is **all checks must
pass**. Nothing is weighed or averaged; there is no "overall confidence". The
results are written onto the `decisions.risk_checks` column and the audit log
so every "No" is explainable after the fact.

| Check | Reads | Fails when |
|---|---|---|
| `paper_mode` | proposal.mode | mode ≠ paper — raises `LiveTradingLockedError`, hard stop (ADR-0005) |
| `max_position_pct` | portfolio capital, `risk_limits` | proposal notional > X % of capital (default 10) |
| `reserved_capital` | portfolio.reserved_capital, cash | trade would dip into the owner's reserve |
| `strategy_bucket` | `allocations` effective targets, strategy's open exposure | strategy's exposure after the trade > its bucket (target ± tilt, clamped to min/max) |
| `instrument_exposure` | positions across *all* strategies | aggregate exposure in the instrument > cap |
| `theme_exposure` | positions + `entities`/sector tags | aggregate exposure in a sector/theme (e.g. crude complex) > cap |
| `currency_exposure` | positions + FX bars | INR (or other) exposure > cap in base currency |
| `instrument_constraints` | `instruments.constraints` | e.g. leveraged ETF held past `max_holding_days`, or opening a 3x ETF outside its allowed session window |
| `liquidity` | recent `bars` volume | order size > N % of average daily volume |
| `daily_loss_breaker` | today's realized+unrealized P&L | portfolio drawdown today > limit → **all** new buys fail until next session |
| `strategy_loss_limit` | strategy P&L vs `allocations.loss_limit_pct` | breached → strategy status `paused`; every proposal from it fails |
| `strategy_status` | `strategies.status` | not in {paper, live} (e.g. draft/backtest/paused) |
| `stale_data` | latest bar timestamp | pricing data older than the strategy's tolerance |

Phase 0 shipped `paper_mode` and `max_position_pct`; Phase 3 adds the rest as
the execution engine lands. Thresholds live in `risk_limits` (global or
per-portfolio) and are editable only by the owner; agents can *propose* a new
limit (written as a suggestion on the allocation view) but cannot write it.

The **allocator** never approves trades — it only produces target
percentages. Its "No" is arithmetic: a proposed reallocation that violates a
strategy's `min_pct`/`max_pct`, touches the reserve, or sums above 100 −
reserve is rejected and logged. Its dynamic tilt is a bounded formula over
*realized* metrics (Brier, Sharpe vs null, drawdown, hit rate); an LLM may
write a rationale for the owner to read, but the number comes from the formula.
