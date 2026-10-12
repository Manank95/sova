# Operating Sova (owner runbook)

Everything here assumes the dev host. Times are UTC unless marked ET/IST.
Only one thing must be up for any command to work: the Postgres container
(`make db-up`; it now restarts itself after a host reboot). The API and the
dashboard are optional viewers. All CLIs talk to the database directly.

## What runs when (only if `make worker` is running)

Cadence is configuration: every cron string below is a `SOVA_CRON_*` setting
(`backend/sova/config.py`, `.env.example`). The defaults are the owner's decision of
2026-10-11 to run the LLM-touching jobs three times a day instead of twice an hour.

| UTC | Job | Setting | Manual equivalent |
|---|---|---|---|
| every 2 h at :00 | `ingest.news`: news/OSINT ingest | `SOVA_CRON_NEWS_INGEST` | `make ingest` (`sova ingest --hours N`) |
| 02:05 / 11:05 / 22:05 | `triage`: LLM triage of the newest ≤150 untriaged events (≈ $0.37 per full pass) | `SOVA_CRON_TRIAGE`, `SOVA_TRIAGE_LIMIT` | `sova triage --limit N` |
| 02:20 / 11:20 / 22:20 | `embed`: embeddings (≤500), duplicate collapse, history links | `SOVA_CRON_EMBED`, `SOVA_EMBED_LIMIT` | `make embed` |
| 02:25 / 11:25 / 22:25 | `swarm`: research swarms, ≤2 per run and ≤6 per UTC day (≈ $0.14 each) | `SOVA_CRON_SWARM`, `SOVA_SWARM_MAX_PER_RUN`, `SOVA_SWARM_DAILY_CAP` | `make swarm-smoke` / `sova swarm --max N` |
| 02:35 / 11:35 / 22:35 | `decision.shadow`: the Jev decision model answers the triage pre-filter questions for every event triaged since yesterday (one call per event, ≈ $0.00005) and records them NEXT TO triage's verdict — a shadow A/B that never changes a verdict; a no-op without `SOVA_TYPESAFE_API_KEY` (docs/research/jev-typesafe-2026-10.md) | `SOVA_CRON_DECISION_SHADOW`, `SOVA_DECISION_DAILY_CAP`, `SOVA_DECISION_SHADOW_ENABLED` | `make decision-shadow` (`sova decision shadow --limit N`); read it with `make decision-compare` |
| 00:10 daily | crypto + forex daily bars | `SOVA_CRON_BARS_24X7_DAILY` | `sova bars <symbol>` |
| 05 past every 4 h | crypto + forex hourly bars | `SOVA_CRON_BARS_24X7` | `sova bars <symbol> --timeframe 1h` |
| 10:15 Mon–Fri | India daily bars (after NSE close) | `SOVA_CRON_BARS_IN` | `sova bars <symbol>` |
| 14:35 Mon–Fri | `paper.fill`: reconcile broker fills, submit deferred orders at the open | — | `sova paper fill` |
| 21:15 Mon–Fri | US daily bars | `SOVA_CRON_BARS_US` | `sova bars <symbol>` (paper run/score also backfill on demand) |
| 21:30 Mon–Fri | `paper.run`: one strategy tick for every strategy in `paper` status | — | `make paper-run STRATEGY=<key>` |
| 23:00 daily | score matured predictions, calibration | `SOVA_CRON_SCORE` | `make score` |

Why three passes a day and not forty-eight (owner question: "at $3–10/day, once a day
or multiple times?"):

- **The passes sit where the consumers are.** 02:05 is before India opens (03:45 UTC);
  11:05 is before the US pre-market, so the **`etf.brief` at 12:30 UTC consumes the
  11:05 triage and the 11:20 embeddings**; 22:05 is after the US close, so overnight
  headlines are scored and swarmed before Asia trades. The :05 offset keeps a pass off
  the :00 ingest's `events` rows (lessons/0013).
- **An LLM can pull older items on demand.** The swarm's context pack is built from the
  knowledge graph and nearest-neighbour events by embedding, not from "what arrived in
  the last 15 minutes"; `sova research <event_id>` runs a swarm on any event at any time.
- **Ingestion still runs every two hours**, well inside the RSS/GDELT windows, so
  nothing is lost; only the LLM work is batched. Triage scores the newest 150 events
  per pass (450/day; a normal day ingests 400–800 events). Anything older stays stored,
  embedded and searchable; it is simply never scored — the 2026-10-11 catch-up day
  (835 events) is the kind of day where that bites, and `sova triage --limit 500` is the
  manual answer.
- **The swarm queue persists** (`event.triaged` messages, FIFO). The consumer reports
  `pending` in its run output; if it keeps growing, raise `SOVA_SWARM_DAILY_CAP` or the
  triage threshold (`open_swarm_threshold`, 0.6) rather than the cadence.

Old rhythm (news every 15 min, triage :10/:40, embed :20/:50, swarm hourly ≤3) in `.env`:
`SOVA_CRON_NEWS_INGEST="*/15 * * * *"`, `SOVA_CRON_TRIAGE="10,40 * * * *"`,
`SOVA_CRON_EMBED="20,50 * * * *"`, `SOVA_CRON_SWARM="25 * * * *"`, `SOVA_TRIAGE_LIMIT=60`,
`SOVA_SWARM_MAX_PER_RUN=3`, `SOVA_SWARM_DAILY_CAP=72`; restart the worker.

Phase 4 jobs (only tick strategies in `paper` status; everything is idle while a
strategy sits in `backtest`):

| UTC | Job | Manual equivalent |
|---|---|---|
| :20 past every 4 h | `crypto_momentum.tick` (after the 24x7 bars pull) | `sova paper run crypto_momentum` |
| 19:45 / 20:45 Mon–Fri | `etf.flatten` (15:45 ET): flat-by + leveraged max-holding enforcement | `sova intraday flatten` |

Nothing is installed in the OS crontab. If the worker is not running, nothing
happens until you run a command.

## What it costs, and the cap

Measured on the live runs so far (Claude Haiku 4.5 on Bedrock, list prices $1 / $5 per
M tokens, cache reads $0.10, cache writes $1.25): triage ≈ $0.0025 per event (15 events
per call, skill pack prompt-cached), one research swarm ≈ $0.14 (five or six calls,
~50k uncached + ~90k cached input, ~15k output), the ETF brief ≈ $0.03, embeddings
(Titan, $0.02 per M tokens) a fraction of a cent. The ceiling at the default cadence:

| Job | Per day | Arithmetic |
|---|---|---|
| triage | $1.13 | 3 passes × 150 events × $0.0025 |
| swarms | $0.84 | 6 swarms × $0.14 |
| `etf.brief` | $0.03 | 1 call per weekday |
| `decision.shadow` | ≈ $0.02 | 450 events × ~1,260 input tokens × $0.042 / M (Jev list price, output free; `SOVA_TYPESAFE_PRICE_IN_PER_M`) |
| embeddings | < $0.01 | 450 events × ~400 tokens × $0.02 / M ≈ $0.004 |
| **total** | **≈ $2.12/day, ≈ $64/month** at full utilisation; a quiet day lands at $0.50–1.50 |

For comparison, the previous cadence allowed triage twice an hour (bounded by
ingestion, ≈ 800 events/day ≈ $2) plus hourly swarms ≤3 (up to 72/day ≈ $10) — the
$3–10/day the owner saw.

Seeing it: `make cost` / `sova cost today|month [--by agent|model|day]` prints tokens
and dollars per agent (default), model or day plus today's position against the budget;
`GET /api/v0/cost?days=30` returns the same per day and per agent for the dashboard.
Prices live in `backend/sova/intelligence/cost.py::PRICE_TABLE` (model-id prefixes,
list prices — **verify against your Bedrock bill**); an unknown model id is priced at
`SOVA_LLM_DEFAULT_PRICE_IN/OUT_PER_M` and listed so the gap is visible. Runs recorded
before `output._usage` existed are priced from `tokens_in`/`tokens_out` as if uncached
(a slight over-estimate).

Changing cadence or budget: edit `.env` (`SOVA_CRON_*`, `SOVA_TRIAGE_LIMIT`,
`SOVA_SWARM_MAX_PER_RUN`, `SOVA_SWARM_DAILY_CAP`, `SOVA_LLM_DAILY_BUDGET_USD`,
`SOVA_LLM_BUDGET_HARD_STOP`) and restart the worker (`pkill -f sova.worker.main`, then
`nohup make worker > worker.log 2>&1 &`). Cron strings are UTC crontab syntax.

### News sources that decline

AlphaVantage NEWS_SENTIMENT answered with a premium upsell on 2026-10-11. The owner's
decision is to keep it **on** (`SOVA_ALPHAVANTAGE_NEWS_ENABLED=1`, the default) and fall
back: the adapter budgets the free tier (25 requests/day, 5/min), and a premium or quota
reply (`Information` / `Note`) raises `SourceNotEntitled`, which ingestion records on the
source row as `last_skip` and in the run summary as `skipped` — never as a failure, logged
once a day at INFO. `sova check-sources` shows it as `SKIP alphavantage.news not entitled:
...`. The other news sources cover; nothing to do unless you buy the plan.

### Jev shadow (decision-model trial)

While `SOVA_TYPESAFE_API_KEY` is set, `decision.shadow` runs at :35 after each triage pass and
asks TypeSafe's Jev the four atomic pre-filter questions (importance on a five-level described
scale, event type over our taxonomy, "contains instructions aimed at the reader/an AI",
"market relevant") about every event triage scored, one call per event (≈ 80–140 ms, ≈ 1,260
input tokens ≈ $0.00005 at the $0.042/M list price). Answers go to `decision_shadow`; triage's
verdict, the swarm queue and the predictions are untouched. Read it with `make decision-compare`
(`sova decision compare --days 14`, `GET /api/v0/decision/compare?days=14`): importance
correlation and mean |diff|, agreement / precision / recall on the ≥0.6 promotion band,
event-type and injection-flag agreement, Jev latency and cost per event against Haiku's, and —
the decisive line — Brier by importance band per provider plus `jev-only-high` /
`haiku-only-high` (the predictions on events only one of them would have promoted). Promote
Jev to the live pre-filter (a later change, not a setting) only if band agreement is high,
Brier in Jev's high band is no worse than in Haiku's, and the cost is lower. Knobs:
`SOVA_DECISION_DAILY_CAP` (600 events/day), `SOVA_DECISION_SHADOW_ENABLED=0` to pause,
`SOVA_TYPESAFE_MODEL=jev-1.13.0` to pin a release. `sova decision probe "<text>"` or
`--event <uuid>` runs one state through Jev and the LLM adapter side by side. The state sent
to Jev is public news text only — never owner portfolio data.

## Start, stop, pause

- Start the worker in the background: `nohup make worker > worker.log 2>&1 &`
  (or in tmux, or `docker compose up -d worker`).
- Stop it: `pkill -f sova.worker.main` (or `docker compose stop worker`). Pausing
  for days = just this. Leave the database running; nothing else is scheduled.
- Stop everything: `make down` (data persists in the Docker volume).
- Check what is running: `ps -ef | grep sova.worker`, `docker ps`.

## A manual day (if you do not run the worker)

Weekday, US pre-market (≈ 12:00–13:00 UTC / 08:00–09:00 ET):
1. `make ingest` (last 24 h by default; use `sova ingest --hours 72` after a gap)
2. `sova triage --limit 100` (≈ $0.25) → `make embed` → `make swarm-smoke` once or
   twice (≈ $0.14 each; the queue keeps the rest for later)
3. After the open (13:35 UTC): `sova paper fill` (submits yesterday's deferred orders)

Weekday, after the US close (≥ 21:15 UTC / 17:15 ET):
1. `make ingest`, triage, embed as above (news is latency-tolerant; once a day is fine)
2. `make paper-run STRATEGY=<key>` for each strategy in `paper` status
3. `make score`, then `make paper-status` and `make allocate-show`

India strategies (Phase 4): run their `paper-run` after 10:15 UTC.

Weekend: one ingest/triage/embed/swarm pass, `sova allocate review`, backtests
for anything you changed, and a look at docs/blockers-and-open-items.md.

### Owner pause points (nothing here runs on a schedule)

These steps wait for you; the worker never triggers them.

1. **Strategy intake.** Drop a questionnaire or prose strategy into
   `docs/strategies/intake/` (verbatim), then:
   - `sova strategy list-intake` (`make list-intake`) — every intake file and whether a
     spec already exists for it;
   - `sova strategy elicit docs/strategies/intake/<file>.md` (`make elicit FILE=...`;
     add `--provider echo` for a free offline dry run) — writes
     `docs/strategies/<key>-spec.md` + `.json`, creates the `strategies` row at status
     `draft`, prints the numbered **ambiguity list**. A `WARNING: injection suspected`
     line means the file contained instruction-like text (regex tripwire, any provider);
     read the source before trusting the spec. Nothing is implemented until you answer
     the ambiguities (docs/strategies/intake/README.md, step 2).
2. **Promotion.** `sova paper promote <key>` is the only way a strategy leaves
   `backtest`; every Phase 4 job is idle until then.
3. **Allocation.** `sova allocate review --apply` writes the proposal it printed.

## If the system is down for a week

- **Bars**: fully recoverable; yfinance history backfills on the next run.
- **Predictions**: nothing lost. Matured predictions are scored on the next `score`
  (bars are backfilled first); the 60 h grace only matters when bars are missing.
- **Swarm queue**: persists in the database; drains on resume.
- **News**: partially lost. RSS feeds only serve their latest 20–100 items; GDELT
  only its latest 15-minute file (backfill by timestamp is possible but not built);
  yfinance ticker news is latest-only. EDGAR, Massive, AlphaVantage and Marketaux
  honour a start time and recover within their quotas: run `sova ingest --hours 200`
  after the gap.
- **Paper orders**: deferred orders would execute at resume-time prices. Until
  order expiry lands (ledger B18), run `sova paper status` first and cancel stale
  decisions by hand before `paper fill`.

## Headless AWS credentials (least-privilege IAM user)

SSO tokens expire and need a human; the worker does not have one. Give the worker its
own identity that can do exactly one thing: call the two Bedrock models.

1. **Policy** — personal account → IAM → Policies → Create → JSON: paste
   `docs/ops/iam-bedrock-policy.json`, replace `ACCOUNT_ID` with your 12-digit account id
   (the `us.anthropic...` inference-profile ARN is what the cross-region model id resolves
   to). Name it `SovaBedrockInvoke`. Switching models later = adding their ARNs here, nothing else.
2. **User** — IAM → Users → Create `sova-worker`, no console access, attach
   `SovaBedrockInvoke` directly. Security credentials → Create access key (use case:
   "application running outside AWS"). The secret is shown once.
3. **Profile on the host** — append to `~/.aws/credentials`:
   ```
   [sova-worker]
   aws_access_key_id = AKIA...
   aws_secret_access_key = ...
   ```
   and to `~/.aws/config`:
   ```
   [profile sova-worker]
   region = us-west-2
   ```
   then `chmod 600 ~/.aws/credentials`.
4. **Point Sova at it** — in `.env` set `AWS_PROFILE=sova-worker` and leave
   `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` blank (the profile wins). `make check-llm`
   must print the chat + embed OK lines with no `aws sso login`. Keep SSO for your own
   interactive work; only the worker uses this profile.
5. **Hygiene** — rotate every 90 days (create the second key, update the credentials file,
   delete the old key); never commit it; the worker host is the only place it lives. CloudTrail
   shows every call the user makes; a leaked key can do nothing but run these two models.

When the stack moves onto AWS (Phase 6) delete the user: the worker's EC2/ECS role carries
the same policy and no long-lived key exists anywhere.

## Space

Today: database 32 MB (events with 1024-dim embeddings are the largest table),
about 1,000 documents+events per day of ingestion ≈ 10 MB/day ≈ 3–4 GB/year.
Intraday 5-minute bars for a handful of symbols add a few MB/month. Docker
images are the real consumer (20 GB, 8 GB reclaimable: `docker image prune`).
Alarm points: database above 5 GB or root disk above 85 % → apply a retention
rule (drop `documents.text` older than 6 months; keep claims/events/predictions).
Check: `docker exec fin-claude-db-1 psql -U sova -c "select pg_size_pretty(pg_database_size('sova'))"` and `df -h /`.
