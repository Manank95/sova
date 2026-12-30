# Operating Sova (owner runbook)

Everything here assumes the dev host. Times are UTC unless marked ET/IST.
Only one thing must be up for any command to work: the Postgres container
(`make db-up`; it now restarts itself after a host reboot). The API and the
dashboard are optional viewers. All CLIs talk to the database directly.

## What runs when (only while the worker is running — see "Start, stop, pause")

Cadence is configuration: every cron string below is a `SOVA_CRON_*` setting
(`backend/sova/config.py`, `.env.example`). The defaults are the owner's decision of
2026-10-11 to run the LLM-touching jobs three times a day instead of twice an hour.
Cron strings use standard crontab weekday numbering: **0 or 7 = Sunday, 1 = Monday**
(`1-5` = Mon–Fri; names like `mon-fri` work too). APScheduler counts 0 = Monday and
`CronTrigger.from_crontab` does not translate — the scheduler adapter does
(`providers/scheduler/local.py`), after every weekday-only job had fired Tue–Sat for three
weeks (lessons/0015). Every "Mon–Fri" / "Sunday" below was re-checked against a next-fire
computation from Saturday 2026-10-31 in `tests/test_scheduler_cron.py`.

| UTC | Job | Setting | Manual equivalent |
|---|---|---|---|
| every 2 h at :00 | `ingest.news`: news/OSINT ingest | `SOVA_CRON_NEWS_INGEST` | `make ingest` (`sova ingest --hours N`) |
| 02:05 / 11:05 / 22:05 | `intelligence.pass`: ONE sequential job (2026-11-07, S1) — **since 2026-11-21 it starts with `prescore`** (Jev scores every fresh untriaged event, ≤2,000 per pass, ≈ $0.10) and triage takes the ≤150 highest-ranked events of the last 48 h, not the newest (see "Triage selection, swarm queue and order expiry"); then triage of ≤150 untriaged events (≈ $0.37 per full pass) → embeddings (≤500), duplicate collapse, history links → research swarms (≤2 per pass, ≈ $0.14 each; highest triage importance first, items queued > 36 h expire; lessons/0019) → Jev decision shadow (one call per triaged event, ≈ $0.00005, only with a TypeSafe key). Each step records its own agent run (`triage.job`, `embeddings.job`, `swarm.consumer`, `decision.shadow.job`); a failing step is recorded and the next still runs | `SOVA_CRON_TRIAGE`, `SOVA_TRIAGE_LIMIT`, `SOVA_EMBED_LIMIT`, `SOVA_SWARM_MAX_PER_RUN`, `SOVA_SWARM_MAX_AGE_H` | `sova triage --limit N` / `make embed` / `sova swarm --max N` / `sova decision shadow` |
| 00:10 daily | crypto + forex daily bars | `SOVA_CRON_BARS_24X7_DAILY` | `sova bars <symbol>` |
| 05 past every 4 h | crypto + forex hourly bars | `SOVA_CRON_BARS_24X7` | `sova bars <symbol> --timeframe 1h` |
| 01:10, 10:10, 21:10 daily | `themes.attention`: GDELT coverage and tone for the 8 largest active themes, 55 min before each intelligence pass; calls 40 s apart, six tries each, up to 50 min, no model call (lessons/0026) | `SOVA_CRON_THEMES_ATTENTION` | `sova themes attention` |
| 03:10 and 13:10 Mon–Fri | `corporate.actions`: stock splits for held / on-order / gapped equities and ETFs, applied once to stored bars and the paper ledger (before the NSE and US opens; also runs inside `bars.us` / `bars.in` right after the refresh) | `SOVA_CRON_CORPORATE_ACTIONS` | `sova splits sync` |
| 10:15 Mon–Fri | India daily bars (after NSE close) | `SOVA_CRON_BARS_IN` | `sova bars <symbol>` |
| 10:19 Mon–Fri | `paper.fill.nse`: NSE/BSE deferred orders, filled at that session's open right after `bars.in` (2026-11-22; before 2026-11-21 India orders had no slot and never filled) | — | `sova paper fill` |
| 21:20 Mon–Fri | `paper.fill.us`: US deferred orders, filled at that session's open right after `bars.us` | — | `sova paper fill` |
| 14:35 Mon–Fri | `paper.fill`: reconcile broker fills, cancel deferred orders older than `SOVA_PAPER_ORDER_MAX_AGE_DAYS` (5), submit the rest at the open | — | `sova paper fill` |
| 21:15 Mon–Fri | US daily bars | `SOVA_CRON_BARS_US` | `sova bars <symbol>` (paper run/score also backfill on demand) |
| 21:30 Mon–Fri | `paper.run`: one strategy tick for every strategy in `paper` status | — | `make paper-run STRATEGY=<key>` |
| 23:00 daily | score matured predictions, calibration | `SOVA_CRON_SCORE` | `make score` |

Why three passes a day and not forty-eight (owner question: "at $3–10/day, once a day
or multiple times?"):

- **News strategies are latency-tolerant by design.** Swarm predictions carry horizons
  of hours to months; `call_follower` acts on a 15-minute
  dispatcher; the momentum strategies never read news. A headline triaged four hours
  late changes nothing they would do, and a big event is caught at the longer interval
  anyway — it is still the most important item in the pass.
- **The passes sit where the consumers are.** 02:05 is before India opens (03:45 UTC);
  11:05 is before the US open, so the **`etf.brief` at 13:46 / 14:46 UTC consumes the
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
- **The swarm queue persists** (`event.triaged` messages). Since 2026-11-06 the consumer
  takes the **highest priority first** (importance × market relevance since 2026-11-21, was
  importance; oldest first within a tie) and expires
  anything queued longer than `SOVA_SWARM_MAX_AGE_H` (36 h) unresearched — it was FIFO, and
  on 2026-11-04 it researched Nov 2 earnings transcripts while the midterm sweep waited
  (lessons/0019). The run output reports `pending` and `expired`; a steadily non-zero
  `expired` means fresh high-importance events outrun the cap — raise
  `SOVA_SWARM_MAX_PER_RUN`, not the cadence. For an outcome you want researched *now*, run
  `sova research <event_id>` or the owner SOP `sova macro-event run --event "..."` (below).

Old rhythm (news every 15 min, an intelligence pass twice an hour) in `.env`:
`SOVA_CRON_NEWS_INGEST="*/15 * * * *"`, `SOVA_CRON_TRIAGE="10,40 * * * *"`,
`SOVA_TRIAGE_LIMIT=60`, `SOVA_SWARM_MAX_PER_RUN=3`; then `make worker-restart`. (The separate
embed / swarm / decision-shadow crons and the per-day swarm cap were removed on 2026-11-07,
S1/S2: the pass is sequential and the USD budget is the spend cap.)

Phase 4 jobs (only tick strategies in `paper` status; everything is idle while a
strategy sits in `backtest`):

| UTC | Job | Manual equivalent |
|---|---|---|
| every 15 min | `predictions.dispatch`: new registered predictions → `on_event` of subscribed strategies (call_follower) | `sova paper run call_follower` |
| :20 past every 4 h | `crypto_momentum.tick` (after the 24x7 bars pull) | `sova paper run crypto_momentum` |
| 13:46 / 14:46 Mon–Fri | `etf.brief`: one model call for each strategy that trades inside the day | `sova paper run <key>` |
| every 5 min 13:30–20:00 Mon–Fri | `etf.intraday`: refresh 5m bars, entries, stops | `sova intraday run <key>` |
| 19:45 / 20:45 Mon–Fri | `etf.flatten` (15:45 ET): flat-by + leveraged max-holding enforcement | `sova intraday flatten` |

A strategy's own jobs are in the `schedule` of its `strategy.yaml` (docs/strategy-folders.md), and
run only while its row is in `paper`/`live`. A run whose model call failed is
recorded as a **failed** job run (its report, audit and the strategy's own failed agent
run are kept), not as a success with an `error` field.

Nothing is installed in the OS crontab unless you chose the watchdog fallback
(`make worker-watchdog-install`, below). If the worker is not running, nothing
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
| **total** | **≈ $2.02/day, ≈ $61/month** at full utilisation; a quiet day lands at $0.50–1.50 |

For comparison, the previous cadence allowed triage twice an hour (bounded by
ingestion, ≈ 800 events/day ≈ $2) plus hourly swarms ≤3 (up to 72/day ≈ $10) — the
$3–10/day the owner saw.

The cap: `SOVA_LLM_DAILY_BUDGET_USD` (default **3.0**, UTC day, list prices summed from
`agent_runs`). Every LLM-calling worker job (`triage`, `swarm`, `etf.brief`,
`decision.shadow`, and the strategies' own) calls
`sova.intelligence.cost.budget_guard(session, job_name)` first — after its own
status/session checks, before any provider is built; when today's spend is at or over
the budget it writes one `llm.budget_exceeded` audit row per job per day and the job
records `{"skipped": ...}` instead of spending (`SOVA_LLM_BUDGET_HARD_STOP=1`, the
default) or runs anyway after auditing (`=0`). `0` disables the guard. Non-LLM jobs
(bars, paper, score, dispatch, ingest, embed) are never blocked, and owner-invoked CLI
commands (`sova triage`, `sova swarm`, `sova research`, `sova strategy elicit`) are not guarded — their spend counts, their swarms count
toward the daily cap, and they are how you spend more on purpose. New LLM jobs: call
`budget_guard` at the top. Every model-calling run writes `output._usage` and
`output._model`, so the ledger prices cache reads at ~10 % instead of the uncached
fallback from `tokens_in`.

Long jobs and transactions (lessons/0013): a job that fetches for minutes commits what it fetched
in batches BEFORE its model phase, so a model failure keeps the cached data and no concurrent
writer waits on a network walk.

Seeing it: `make cost` / `sova cost today|month [--by agent|model|day]` prints tokens
and dollars per agent (default), model or day plus today's position against the budget;
`GET /api/v1/ops/cost?range=30d&by=day|agent|model|user` returns the same for the dashboard's Operations page (owner only; `/api/v0/cost` was removed in P5 M7).
Prices live in `backend/sova/intelligence/cost.py::PRICE_TABLE` (model-id prefixes,
list prices — **verify against your Bedrock bill**); an unknown model id is priced at
`SOVA_LLM_DEFAULT_PRICE_IN/OUT_PER_M` and listed so the gap is visible. Runs recorded
before `output._usage` existed are priced from `tokens_in`/`tokens_out` as if uncached
(a slight over-estimate).

Changing cadence or budget: edit `.env` (`SOVA_CRON_*`, `SOVA_TRIAGE_LIMIT`,
`SOVA_SWARM_MAX_PER_RUN`, `SOVA_SWARM_DAILY_CAP`, `SOVA_LLM_DAILY_BUDGET_USD`,
`SOVA_LLM_BUDGET_HARD_STOP`) and restart the worker: `make worker-restart` (compose re-reads
`.env`); for a host-venv worker `pkill -f sova.worker.main` and let the watchdog restart it.
Cron strings are UTC crontab syntax, weekday numbering included (0 or 7 = Sunday, 1 =
Monday): write `1-5` for Mon–Fri exactly as you would in a crontab, never pre-shifted.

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
(`sova decision compare --days 14`, the API route was removed in P5 M7): importance
correlation and mean |diff|, agreement / precision / recall on the ≥0.6 promotion band,
event-type and injection-flag agreement, Jev latency and cost per event against Haiku's, and —
the decisive line — Brier by importance band per provider plus `jev-only-high` /
`haiku-only-high` (the predictions on events only one of them would have promoted). Promote
Jev to the live pre-filter (a later change, not a setting) only if band agreement is high,
Brier in Jev's high band is no worse than in Haiku's, and the cost is lower. Knobs:
`SOVA_DECISION_DAILY_CAP` (6,000 events/day since 2026-11-21, was 600), `SOVA_DECISION_SHADOW_ENABLED=0` to pause,
`SOVA_TYPESAFE_MODEL=jev-1.13.0` to pin a release. `sova decision probe "<text>"` or
`--event <uuid>` runs one state through Jev and the LLM adapter side by side. The state sent
to Jev is public news text only — never owner portfolio data.

## Start, stop, pause

What went wrong once (2026-10-14): the worker had been started with `nohup make worker &`,
the host rebooted, the `db` container came back on its own (`restart: unless-stopped`) and
the worker did not — nothing ran for two weeks. A background process is not a supervisor.
This host has no systemd user services (no D-Bus session, linger off), so the supervisor is
Docker, with cron as the fallback.

### Primary: the compose `worker` service

```bash
make worker-up        # docker compose up -d --build worker  (DOCKER_BUILDKIT=0 on this host)
make worker-status    # heartbeat age, next scheduled jobs, last run per job (exit 1 when stale)
make worker-logs      # docker compose logs -f --tail 200 worker
make worker-restart   # after editing .env (cadence, budget, model id): recreate, no rebuild
make worker-down      # docker compose stop worker — stays stopped across reboots until worker-up
```

What the service does (compose.yaml): `restart: unless-stopped`, so Docker restarts it
after a crash or a host reboot (a deliberate `stop` sticks); runs as **your uid:gid**
(`user: "${SOVA_UID}:${SOVA_GID}"`, exported by the Makefile from `id -u` / `id -g`) so
everything it writes into `./data` is yours; `env_file: .env` (the owner's keys and
`AWS_PROFILE`; the repo-root file must exist) with `SOVA_DATABASE_URL` overridden to the
in-network `db:5432`; `~/.aws` mounted read-only at `/aws` with `AWS_SHARED_CREDENTIALS_FILE=/aws/credentials`
and `AWS_CONFIG_FILE=/aws/config` so boto3 finds the headless `sova-worker` profile without
a home directory (`HOME=/tmp/home` gives yfinance/botocore a writable cache dir); `./data`
mounted at `/app/data` so `data/reports/*` and `data/worker-heartbeat.json` persist on the
host; no published ports (it serves nothing); a healthcheck (`python -m sova.worker.heartbeat`:
heartbeat younger than 3 min **and** the worker's own `health: ok`); `json-file` logs rotated
at 5 x 20 MB; `TZ=UTC`. Rebuild after a code change (`make worker-up` builds); `.env` changes
only need `make worker-restart`.

Inside the container the repo root is `/app` (`backend/Dockerfile` puts the code in
`/app/backend`), so every `<repo>/data/...` default lands in the bind mount. Files written
since 2026-10-31 are owned by you. The worker ran as root before that, so anything it left
behind (`data/worker-heartbeat.json`, `data/reports/...`) is
root-owned; the report writers and the heartbeat replace files atomically (tmp + rename,
which only needs write permission on the directory), so they keep working — but to delete or
edit those files from the host, or just to tidy up, run once:

```bash
sudo chown -R "$(id -u):$(id -g)" data        # reclaim files the root-running worker left
make worker-up                                 # rebuild + recreate as your uid (clears data/worker.paused)
```

Always start the worker through `make` (or export `SOVA_UID=$(id -u) SOVA_GID=$(id -g)`
first): a bare `docker compose up worker` falls back to uid 1000, which is not you on this
host and cannot write into `./data`.

Resilience built into `sova.worker.main`: it waits up to 5 min for Postgres at startup
(`SOVA_WORKER_DB_WAIT_S`) instead of dying on the reboot race, exits 1 only when that wait
runs out (Docker starts it again), and while running a database outage is one log line
per skipped job — the scheduler keeps ticking and the next fire retries. The heartbeat
file is written every minute from the main thread (`SOVA_WORKER_HEARTBEAT_INTERVAL_S`) and
carries the worker's verdict on itself: `health: unhealthy` with a `problems` list when the
scheduler has a job overdue by more than 5 minutes (the APScheduler thread stalled) or an
`agent_runs` row has been `running` for more than 3 hours (a wedged job). The compose
healthcheck fails on either, Docker marks the container `unhealthy`, and the cron watchdog
(below) runs `docker compose restart worker`; `make worker-status` prints the problems.
`sova worker health` is the same check the compose healthcheck runs (exit 1 when stale or
unhealthy).

Build note for this host: Docker Compose v5 wants buildx >= 0.17 and the host has 0.12, so
the Make targets set `DOCKER_BUILDKIT=0` (classic builder). If you run `docker compose
build` by hand and see "compose build requires buildx 0.17.0 or later", prefix it with
`DOCKER_BUILDKIT=0`.

### The cron watchdog (restarts an unhealthy container; fallback starter for the host venv)

Docker only *marks* a container unhealthy, it never restarts one, so the watchdog is worth
installing even when the compose service is the primary path:

```bash
make worker-watchdog-install   # crontab: */5 * * * * and @reboot -> scripts/worker-watchdog.sh
make worker-status             # heartbeat + the worker's own problems; works for either path
tail -f data/worker.log        # the watchdog logs restarts and `make worker` output here
make worker-pause              # data/worker.paused: the watchdog starts/restarts NOTHING
make worker-resume             # remove the sentinel
make worker-watchdog-remove    # uninstall the cron entries (does not stop a running worker)
pkill -f sova.worker.main      # stop a host worker (the watchdog restarts it within 5 min
                               #   unless you paused it or removed the entries first)
```

`scripts/worker-watchdog.sh`, every five minutes: (0) exits at once while
`data/worker.paused` exists — `make worker-down` creates that sentinel because a stop is
deliberate, `make worker-up` removes it; (1) if the compose `worker` service exists in **any**
state (created, restarting, running, exited, paused) compose owns the job and the script
never starts a host worker; if `docker inspect` reports the container `unhealthy` it runs
`docker compose restart worker` and logs it; (2) otherwise, if no `sova.worker.main` process
is alive, it starts `make worker` (host venv) under `nohup`/`setsid`. So installing it while
the container runs is harmless, and there is never a second worker. Do not run both paths on
purpose: two workers double every LLM job and fight over the same rows (lessons/0013).

### Checking what is running

- `make worker-status` (`sova worker status`): heartbeat age and verdict, pid/host, the
  database as the worker sees it, the next scheduled jobs, and the last `agent_runs` row per
  job with its status and error — works for either path, and with the database down.
- `docker compose ps worker` (health column: `unhealthy` = stale heartbeat, stalled scheduler
  or a job wedged > 3 h; the watchdog restarts it), `docker compose logs --tail 50 worker`.
- `pgrep -af sova.worker.main` for a host-venv worker; `crontab -l` for the watchdog.
- Stop everything: `make down` (data persists in the Docker volume). Pausing for days =
  `make worker-down`; leave the database running, nothing else is scheduled.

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
for anything you changed.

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
4. **An intraday strategy by hand:** `make intraday-run STRATEGY=<key>`
   for one `on_bar` dispatch over today's 5-minute bars, `make intraday-flatten` to
   force the 15:45 ET flat-by / leveraged-holding closes (both sim broker).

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

## Changing the model per agent (2026-10-31)

The configured default chat model is **Claude Haiku 5.5** (`SOVA_BEDROCK_MODEL_ID=us.anthropic.claude-haiku-5-5`,
owner decision 2026-10-31; cross-region inference profile, explicit prompt caching with 512-token
checkpoints). **The live default is whatever `sova agents list` shows** — Haiku 5.5 only once the
owner has applied `docs/ops/iam-bedrock-policy.json` to the `sova-worker` IAM user (ledger B33);
until then the running worker keeps the id its `.env` carries (Haiku 4.5) and a 5.5 call is an
`AccessDenied`. Every model-calling agent resolves its own model through one helper,
`sova.intelligence.models.resolve_model(session, agent_key, settings)`, so the owner question
"where do I change the model of one agent?" has one answer:

```
make agents-list                                   # sova agents list [--all] [--days 30]
make agents-set-model AGENT=research.synthesizer MODEL=us.anthropic.claude-sonnet-4-6
make agents-set-model AGENT=research.synthesizer MODEL=default   # clear the override
```

`sova agents list` prints, per agent, the DB override (`agents.default_model`), the model the agent
would call right now and where that comes from, runs and priced spend over the window. `sova agents
set-model <agent_key> <model_id|default>` writes `agents.default_model` and audits
`agent.model_changed`; the next run of that agent uses it (no restart). Two levels, first hit wins
(2026-11-07, S5: the env map `SOVA_MODEL_OVERRIDES`, a per-agent alias and the
per-strategy `config.llm_model` level were removed):

1. `agents.default_model` (DB; `sova agents set-model`)
2. the provider default: `SOVA_BEDROCK_MODEL_ID` on bedrock, `SOVA_OLLAMA_CHAT_MODEL` on ollama

Agent keys: `triage`, the six swarm roles `research.geopolitics_macro | sector_company | flow |
chain_of_events | devils_advocate | synthesizer` (each role can run on its own model),
the strategies' own agents,
`strategy_elicitor`, `decision.llm` (the LLM side of `sova decision probe`). The Jev decision model
is not an LLM id; it stays `SOVA_TYPESAFE_MODEL`.

Before switching: the IAM user may only invoke the ARNs in `docs/ops/iam-bedrock-policy.json`
(today: `anthropic.claude-haiku-4-5-20251001-v1:0`, `anthropic.claude-haiku-5-5` as foundation
model plus the `us.` and `global.` inference profiles, and Titan embeddings) — a new model id means
adding its foundation-model and inference-profile ARNs there first, then `make check-llm`. And the
cost ledger must know its price: `sova agents set-model` warns when the id has no
`cost.PRICE_TABLE` row (it is then priced at `SOVA_LLM_DEFAULT_PRICE_*`). **Haiku 5.5 is priced as a
placeholder at the Haiku 4.5 rates ($1 / $5 per M, cache read $0.10, write $1.25)**: the Bedrock
pricing page renders the Anthropic table client-side and the AWS model card only documents the tiered
structure (standard rates up to 100K-token prompts, higher above), so the Bedrock number could not be
read on 2026-10-31. Anthropic's first-party list for `claude-haiku-5-5` is $0.10 / $0.50 per M; if the
Bedrock bill matches that, lower the row in `backend/sova/intelligence/cost.py` (`anthropic.claude-haiku-5-5`)
— until then `sova cost` over-estimates Haiku 5.5 spend by up to 10x, which is the safe direction for
the budget guard.

## Forecast sidecar (removed 2026-12-05)

**What it was.** A CPU-only container (compose profile `ml`, `docker/ml.Dockerfile`,
`docker/ml/app.py`, `127.0.0.1:8100`) serving Google's TimesFM (2.5 from 2026-10-31, 3.0 from
2026-11-02, non-commercial weights) behind the `ForecastProvider` port. The worker's
`forecast.daily` registered its 5-session calls as agent `forecast.timesfm` next to the
persistence baseline.

**Why it went.** It failed both tests: the 5-session gate against the persistence baseline
(`sova forecast compare`) and the 12/24-month range study (ledger R58, R63). The owner switched
it off on 2026-11-22 and asked for the leftovers to be removed on 2026-12-05.

**What was removed.** The `ml` compose service and `timesfm_weights` volume, `docker/`,
`make ml-up|ml-down|ml-logs|ml-health`, `sova forecast health`, `--provider timesfm|both`,
`--url`, `backend/sova/providers/forecast/timesfm_http.py`, the settings `SOVA_FORECAST_URL`,
`SOVA_WORKER_FORECAST_URL`, `SOVA_FORECAST_TIMEOUT_S` (a leftover line in `.env` is ignored)
and `scripts/research/timesfm_long_horizon.py`.

**What stays.**
- Every stored `forecast.timesfm` prediction, score and agent row. `sova forecast compare`,
  `sova forecast show <symbol>`, `sova score --by agent`, `GET /api/v1/ops/forecast/compare` and
  `GET /api/v1/ops/forecast/gate` still read them (`--model google/timesfm-3.0` splits by model).
  Since 2026-12-27 the agent is retired (`agents.is_active = false`, migration 0019): the
  dashboard's scoreboard, call list and filters leave a retired agent out unless it is named.
- The persistence baseline, by hand only: `make forecast-run [SYMBOLS=SPY,QQQ] [HORIZON=5]
  [REFRESH=1] [DRY=1]` registers `forecast.persistence` calls for the `forecast_core` universe,
  `SOVA_FORECAST_HORIZON_SESSIONS` (5) sessions out. Its daily job (22:40 UTC) was removed on
  2026-12-27, with nothing left to compare it with, and the agent is retired (migration 0020).
- The `ForecastProvider` port (`backend/sova/providers/forecast/base.py`) and the like-for-like
  evaluator (`intelligence/forecast_eval.py`), so another forecaster can be added and judged
  the same way: subclass the port, add it to `get_forecast_provider` and give
  it a worker job (the removed one is in the commit "TimesFM leaves the forecaster lists":
  `backend/sova/worker/forecast_jobs.py`).
- The write-ups: docs/research/forecast-timesfm-2026-10.md (the 5-session gate and the 2.5 →
  3.0 swap), docs/research/timesfm-long-horizon-2026-11.md (the 12/24-month study),
  lessons/0017.

**To bring it back.** The last commit with the sidecar is `C=$(git log -1 --format=%h
--grep='^Calendar fallback past XBOM')`: `git show $C:docker/ml.Dockerfile`, `$C:docker/ml/app.py`,
`$C:backend/sova/providers/forecast/timesfm_http.py`, and that commit's docs/operations.md section "Forecast sidecar (TimesFM 2.5; optional, $0)" for the how-to. The
3.0 weights carry the TimesFM Non-Commercial License v1.0: not for a commercial or hosted Sova.

## One scheduler: the compose worker. `sova gateway` is the viewer (2026-11-08, S8)

Until 2026-11-08 `sova gateway` could also run the scheduler in-process, which needed an
owner guard (compose container, host process, another gateway, foreign heartbeat), a `--force`
override and a watchdog that read `data/gateway.json`. Two schedulers at once would have
doubled every LLM job and fought over the same rows (lessons/0013). That whole class of
problem is gone: **the compose `worker` service is the only thing that runs the schedule**, and
the gateway serves the API and the built dashboard, nothing else.

| | compose `worker` (`make worker-up`) | `sova gateway` |
|---|---|---|
| What runs | every scheduled job (`register_jobs`), heartbeat, health verdict | API + dashboard on `http://127.0.0.1:8000` |
| Stop | `make worker-down` (sticks across reboots until `worker-up`) | Ctrl-C / SIGTERM; the worker keeps running |
| Survives reboot / crash | yes (`restart: unless-stopped` + cron watchdog) | no; it is a viewer, start it when you want the UI |
| Code changes | `make worker-up` (rebuilds the image) | restart the gateway |

```
sova gateway [--port 8000] [--no-dashboard] [--dev] [--db-wait S]
```

Options: `--port` (default `SOVA_API_PORT`, 8000), `--no-dashboard` (API only), `--dev` (do not
serve `dashboard/dist`; prints the `VITE_API_PROXY=http://127.0.0.1:<port> pnpm dev` line for
the Vite dev server on :5173), `--db-wait` (seconds to wait for Postgres at start; default
`SOVA_WORKER_DB_WAIT_S`). The banner prints the URL, mode (paper), the model each agent would
call, the daily budget and today's spend, the dashboard build date (or `make dash-build` when
missing), **the worker heartbeat as `make worker-status` sees it** (fresh / stale / absent, so a
dead scheduler is visible from the gateway too) and how to stop. `data/gateway.json` records
pid, port and dashboard mode while it runs (removed on exit) so `sova doctor` can report it.
`--no-worker` and `--force` no longer exist; the hosted shape runs the same `create_app` under
any ASGI host (docs/design/deployment-shapes.md).

### `sova setup` (first run; safe to repeat)

`sova setup [--non-interactive] [--skip-llm] [--skip-dashboard]` checks docker + compose, uv,
node + pnpm; creates `.env` from `.env.example` when missing (never overwrites; lists the blank
keys grouped by what they unlock, names only) and, interactively, waits for you to fill it;
runs `docker compose up -d db` and waits for Postgres; `alembic upgrade head`; `sova seed`;
`sova check-llm` (reported, never fatal - fill AWS and re-run `sova doctor --llm`); builds the
dashboard when pnpm is present; prints the next steps. Exit 1 only when a required tool, the
database, the schema or the seed fails. `make setup` is the same.

### `sova doctor` (verify the install, exit 1 on any FAIL)

`sova doctor [--llm]` prints one OK / WARN / FAIL / SKIP row per check with a fix hint: python
and uv; docker, compose and buildx (the `DOCKER_BUILDKIT=0` caveat on this host); the db /
worker / ml / api containers with their port bindings (anything published beyond `127.0.0.1`
is a FAIL - loopback-only exposure rule); the database and `alembic` head vs current;
`.env` present, AWS credentials + Bedrock model/region set, optional keys summarised; the
Bedrock call (only with `--llm`: one tiny chat + embed, the `check-llm` probe; otherwise
SKIP so the doctor is free and offline); a live gateway and the heartbeat (fresh + `health:
ok` = OK, fresh but unhealthy = FAIL, stale/missing = WARN "nothing runs the schedule");
`data/` writable and owned by you; disk free; the last run per job (WARN lists jobs whose last
run failed); today's spend against the budget (WARN at 80 %, FAIL once the hard stop is
skipping jobs); strategies by status; the dashboard build; the `sova` launcher on PATH.
No network except the database (and the optional LLM call). `make doctor [LLM=1]`.

### The `sova` command from any directory

`make install-cli` symlinks `scripts/sova` (POSIX sh) into `~/.local/bin/sova`; it resolves
the repo from its own location and execs `uv run --project <repo>/backend sova "$@"`, so
`cd /tmp && sova doctor` works. If `~/.local/bin` is not on your PATH the target says so.

Bind address: the gateway (like `sova api`) binds `SOVA_API_HOST` (default `127.0.0.1`). A
non-loopback host (`0.0.0.0`, a LAN address) with `SOVA_API_AUTH=none` is **refused** (exit 2),
not warned about - it would expose the API and the dashboard to anyone who can reach the
machine (loopback-only exposure rule). Reach a remote gateway with `ssh -L
8000:127.0.0.1:8000 <host>`, or put the token gate in front (`SOVA_API_AUTH=token` +
`SOVA_API_TOKEN`; the bundle and `/health` stay public even then). `sova doctor` reports the
configured bind as `api bind` (FAIL when non-loopback and ungated). `make api` still only warns.

## Dependency hygiene (2026-11-02)

Nothing updates itself. The cadence is monthly, on a weekend, with the worker paused:

1. `make deps-outdated` — lists outdated Python packages (uv), dashboard packages (pnpm) and
   the pinned Docker base image versions to check by hand.
2. Python: `cd backend && uv lock --upgrade && uv sync`, then `make lint` and the full suite.
   Pin-sensitive packages: `yfinance` (API churn, see lessons), `alpaca-py`, `boto3`
   (new Bedrock model ids), `apscheduler` (cron semantics, lessons/0015), `sqlalchemy`/`alembic`.
3. Dashboard: `cd dashboard && pnpm update --latest` only for minor/patch; majors one at a time.
4. Containers: `docker/ml.Dockerfile` pins `timesfm[torch]==2.0.2` (TimesFM 2.5 weights,
   Apache-2.0). TimesFM 3.0 (`google/timesfm-3.0-pytorch`, PyPI 3.0.x since 2026-08-28) is
   under a **non-commercial, non-production licence** — deliberately not adopted; revisit only
   if the licence changes or a hosted/commercial shape is ruled out for good. Postgres/pgvector
   image tag and `python:3.12-slim` are bumped by editing compose/Dockerfiles, then `make worker-up`
   / `make ml-up`.
   - **2026-11-02 update (supersedes the 3.0 sentences above):** the sidecar now pins
     `timesfm[torch]==3.0.2` + `google/timesfm-3.0-pytorch` under the owner's standing licence
     condition (non-commercial / non-production only; switch to Google Cloud's managed TimesFM or
     back to `timesfm[torch]==2.0.2` + `google/timesfm-2.5-200m-pytorch` BEFORE any commercial or
     hosted use). See "Forecast sidecar" (dated note) and ledger R27. `make deps-outdated` still
     greps the `timesfm[torch]==` pin.
   - **2026-12-05 update (supersedes both notes above):** the sidecar, `docker/ml.Dockerfile`
     and `make ml-up` were removed; there is no TimesFM pin any more. The containers to bump by
     hand are the Postgres/pgvector image tag (compose.yaml) and `backend/Dockerfile`'s base.
5. After any upgrade: `sova doctor --llm`, `make worker-restart`, watch `make worker-status`
   through one full weekday of jobs.

## Run shapes cheat-sheet (2026-11-02)

Docker's role: Postgres (`db`) and the scheduler (`worker`) are
containers with `restart: unless-stopped`. That policy only works if the Docker daemon itself
starts at boot (`sudo systemctl enable docker`, done on the dev host 2026-11-02). "Unless
stopped" means: a container you stopped on purpose (`make worker-down`, `docker compose stop`)
stays down; one that was running when the host rebooted comes back by itself.

**A. New machine (one time).** Install Docker (+ compose plugin), `uv`, Node 20 + `pnpm`, `tmux`.
```
git clone <repo> sova && cd sova
cp .env.example .env            # fill AWS_PROFILE/keys, SOVA_BEDROCK_MODEL_ID, API keys
sudo systemctl enable --now docker
make install-cli                # ~/.local/bin/sova
sova setup                      # db container, migrations, seed, check-llm, dashboard build
sova doctor                     # all OK/WARN, no FAIL
```
Then pick ONE scheduler shape:
- **Always-on (recommended):** `make worker-up`. Survives
  reboots. Add `sova gateway` in tmux whenever you want the UI on
  http://127.0.0.1:8000; stop it with Ctrl-C without affecting the schedule.
- **Everything in one terminal:** `sova gateway` in tmux (needs the compose worker down:
  `make worker-down`). Killing it stops the schedule too; nothing survives a reboot.

**B. Restart after you stopped it (same machine).**
- Stopped with `make worker-down` → `make worker-up`.
- Stopped a `sova gateway` with Ctrl-C → run `sova gateway` again.
- Only `.env` changed → `make worker-restart` (no rebuild). Code changed → `make worker-up`.

**C. After a host reboot.**
- Always-on shape: nothing to run; check with `make worker-status` or `sova doctor`.
  (Without Docker enabled at boot you would have to run `make worker-up` by hand — B42.)
- Gateway shape: start the containers that are down (`docker compose up -d db` or `sova
  setup`, which is idempotent), then `sova gateway` in tmux again.

## Macro-event SOP and the bars audit (2026-11-06)

`sova macro-event run --event "what happened" [--symbols A,B] [--terms t1,t2] [--since-hours 36]
[--max-calls 4] [--dry-run]` (`make macro-event EVENT="..." [DRY=1]`) is the owner's on-demand
path from a macro outcome to scoreable, bull-or-bear calls on a fixed hedge universe (index,
sectors, rates, dollar, gold, defense, regions, TNA/TZA, SOXL/SOXS). One Haiku-tier call
(~$0.03); predictions registered under `agent.macro_event`, report under
`data/reports/macro-event/`; `--dry-run` rolls everything back and writes no file. Not
scheduled, not a strategy row: docs/strategies/macro-event.md. Run it when you catch news the
swarm has not reached yet (an election result, a central-bank surprise, an escalation).

`sova bars-audit [--days 150] [--threshold 0.35]` lists close-to-close jumps in the stored 1d
bars that look like unadjusted splits or bad prints; re-pull a hit with
`sova bars <symbol> --days 400` (Alpaca history is split-adjusted since 2026-11-06). Run it
after any bars backfill; `^VIX` and the 3x ETFs showing up on a crash day is normal.

Exchange holidays past the calendar library's coverage (2026-12-06, lessons/0024): XBOM
(NSE / BSE / MCX) ends 2026-12-31 in exchange-calendars. Later holidays come from
`backend/sova/knowledge/seed/holidays.yaml`; the steps to fill a year are at the top of that
file. `sova doctor` warns until the year after the coverage is marked `complete: true`.

Splits (2026-12-05, lessons/0025): `sova splits sync` asks yfinance for the split record of
every equity / ETF that is held, on order or shows such a jump in the last 10 days, and applies
each new split (ex-date within 45 days) once: re-pulls the stored bars, scales what is still on
the old share basis, scales open lots / positions / orders placed before the ex-date, cancels
orders sized against the unadjusted holding, and writes a `corporate_actions` row plus an
audit entry. Fills are never rewritten. `sova splits list` shows what was applied. The same
sync runs after every daily equity bar refresh and at 03:10 / 13:10 UTC. Not handled:
dividends, mergers, symbol changes, splits older than 45 days (re-pull bars by hand).

Code changes to the worker (jobs, risk engine, adapters) need `make worker-up` (rebuilds the
image); `make worker-restart` only re-reads `.env`.

## Simplifications landed 2026-11-07 (S1–S5, S9-alt)

- **S1** one `intelligence.pass` job instead of four minute-offset crons (table above).
- **S2** no per-day swarm cap: `SOVA_SWARM_MAX_PER_RUN` per pass + `SOVA_LLM_DAILY_BUDGET_USD`.
- **S3** baselines out of `paper-main`: `sova paper flatten <strategy>` closes every open paper
  position of one strategy through the normal engine path (the sim broker defers to the next
  open when the market is closed; `paper.fill` executes them), then `sova paper promote <strategy>
  --to retired`. Done for `baseline_momentum` (GLD/IWM/QQQ sells deferred to the 2026-11-09 open).
  `null_buy_hold`, `null_random`, `momentum_us` stay at `backtest` for the harness only.
- **S4** `sova worker status` (`make worker-status`) and `sova doctor` print a WARN for any
  (strategy, symbol, action, failing check) rejected 3+ times in 24 h — a stuck strategy, not a
  working safety net. The decisions table still records every rejection.
- **S5** model routing is two levels: `sova agents set-model` (DB) > `SOVA_BEDROCK_MODEL_ID`.
- **S9-alt** `neutral` forecast rows (persistence / TimesFM nulls) are no longer shown to the
  daily-picks, ETF-brief or macro-event model. They stay registered because the TimesFM-vs-null
  gate (`sova forecast compare`) scores them from the predictions table (R25).
- **B47** crypto entries are capped by notional (`liquidity_crypto_notional_usd`, default 5000,
  risk_limits field `usd`) instead of % of venue ADV; exits always pass.
- **S8** (2026-11-08) `sova gateway` no longer runs the scheduler; the compose worker is the one
  owner. Owner guard, `--force`, `--no-worker` and the watchdog's gateway check are gone.
- **S10** (2026-11-08) `sova seed` prints a count and a few example names for universe symbols
  without an instrument row instead of 477 symbols.

## Triage selection, swarm queue and order expiry (2026-11-21, lessons/0021)

What changed, and why, after the pre-P5 review measured the pipeline against the database.

**Which events triage reads.** Ingestion is 2,000–4,300 events a day; a pass scores 150. The
pass now begins with `prescore`: the decision model (Jev, `SOVA_TYPESAFE_API_KEY`) answers the
four pre-filter questions for every untriaged event discovered in the last `SOVA_TRIAGE_WINDOW_H`
(48) hours that has no row yet — at most `SOVA_PRESCORE_LIMIT` (2,000) per pass and
`SOVA_DECISION_DAILY_CAP` (6,000) per day, ≈ 45 ms and ≈ $0.00005 each (≈ $0.10 per 2,000). Triage
then takes the `SOVA_TRIAGE_LIMIT` events with the highest *importance × market-relevance
probability*, newest first within a tie, and does not send events under
`SOVA_TRIAGE_MIN_PRESCORE` (0.1) to the LLM at all. Measured on 8,583 events both models had
scored: the top 10 % by that product held 158 of the 184 events triage scored ≥ 0.6 (top 25 %:
179), and none of the 4,872 events under 0.1 was one. Without the key, or when the step is
skipped, triage is newest-first as before. `triage.job` output reports `prescored`,
`below_floor` and `not_relevant`; each triaged event keeps `attrs.triage.prescore`.
Events nobody pre-scored (the key is missing, the step was skipped or capped, or the provider was
down) get slots in proportion to their share of the pool, newest first — so a fully unscored pool
is the old newest-first order and a partly scored one does not starve the fresh events. The step
stops after five provider failures in a row or ten minutes, so an outage cannot hold up triage.
Since 2026-11-23 (ledger B61) the rank is that product × an outlet boost: +`SOVA_TRIAGE_SOURCE_BOOST`
(0.10) per extra outlet that reported the story, counted up to `SOVA_TRIAGE_SOURCE_BOOST_CAP` (4)
extra outlets — ×1.1 for two outlets, ×1.4 at most; 0 turns it off. Outlets are the distinct URL
hosts of the documents behind the event, a collapsed duplicate's included (not
`attrs.source_count`, which one feed repeating a title inflates). The floor is tested on the raw
pre-score. The same pass then links each event it scored ≥ 0.5 to similar events at least 30 days
older (`links_to` edges; `historical_links` in the `triage` run output) — at embed time, one step
earlier, importance does not exist yet. `sova doctor` has a `follower` row: WARN with the symbols
and how overdue when a `call_follower` position is still open after its call's horizon.
Knobs: raise `SOVA_TRIAGE_LIMIT` to read deeper into the ranking; lower it to save (the ranking
makes a smaller pass much less lossy than it was). `sova triage --limit N`, `sova swarm` and
`sova paper fill` use the same selection, guard and expiry settings as the worker.

**Which events get a swarm.** A swarm opens on importance ≥ 0.6 **and** market relevance ≥
`SOVA_SWARM_MIN_RELEVANCE` (0.5) — the triage skill's rule 1, now enforced (an injection-flagged
event still opens one, marked for review). The queue is ordered by `priority` = importance ×
market relevance × (1 + 5 % per extra source, at most 20 %), not by importance alone, which ties
at 0.65. Before a swarm runs, the consumer checks the event against the events researched in the
last `SOVA_SWARM_STORYLINE_WINDOW_H` (24) hours: within cosine distance
`SOVA_SWARM_STORYLINE_DISTANCE` (0.35) it is the same story from another outlet, the message is
consumed without a swarm (`skipped_storyline` in the `swarm.consumer` output, with the twin's id)
and the next message takes the slot. Set the distance to 0 to switch the guard off.

**What the swarm is shown.** Two new pack sections: *Market snapshot* — for every instrument in
scope the last stored daily close with its date, 1/5/20-session changes, the 20-session range and
daily volatility (only sessions that had closed: at the cutoff under retrodiction, at "now" live,
so a 24/7 bar still forming is not shown as a close) — and *Recent swarm calls* —
the swarm's own predictions on those instruments in the last 7 days with HIT/MISS once scored and
the trigger headline of each (live mode only). The chain and synthesizer tasks require every quoted level to come from the
snapshot or a source and `priced_in_check` to state the move already made. ≈ 2.7k extra input
tokens per role call (≈ $0.013 per swarm at Haiku 4.5 prices).

**Paper orders.** (Superseded on 2026-11-22 by the next-open fill model below: the NSE slot is
now 10:19 UTC.) `paper.fill.nse` ran the fill job at 03:50 UTC, inside the NSE session, for
NSE/BSE orders only (US orders are left to the 14:35 slot without a deferral audit row).
`paper.fill` (both slots) first cancels deferred orders that were never submitted and are older
than `SOVA_PAPER_ORDER_MAX_AGE_DAYS` (5; 0 disables) — **buys only**; a deferred sell is an exit
and still fills, however old: status `cancelled`, an `order.cancelled`
audit row with the age, the decision keeps `approved` with the reason appended. The strategy
re-emits at its next tick if it still wants the position. This closes B18 — the "cancel stale
decisions by hand before `paper fill`" step in "If the system is down for a week" is no longer
needed.

## 2026-11-21 (second milestone): themes, direct Anthropic API, paper learning mode

### Order of an intelligence pass

`prescore` → `embed` → `triage` → `themes` → `swarm` → `decision_shadow` (was prescore → triage →
embed → swarm). Embedding now runs first and covers up to `SOVA_EMBED_LIMIT` (2,000, was 500)
events a pass, so near-duplicates collapse before triage spends a slot on them and every event
the theme layer reads has an embedding. The older, never-embedded backlog (about 40,000 events
on 2026-11-21) is embedded newest-first over the following days (≈ $0.30 in total on Titan);
history linking gets better as it fills.

### Theme layer

Design and thresholds: docs/design/themes.md. `themes.job` runs in every pass: storylines (code)
→ theme map (1 model call) → up to `SOVA_THEMES_MAX_ANALYSES` (3) theme analyses with history →
at most `SOVA_THEMES_MAX_CALLS` (2) scored predictions per analysed theme under agent
`theme.analyst`. Themes persist and go dormant after `SOVA_THEMES_DORMANT_DAYS` (7) without a
new event. `sova themes` prints the active themes with cause, causal chain, affected
instruments, outliers, what to watch and the older events linked as history; `sova themes --all`
includes dormant ones; `sova themes update` runs one pass now (1–4 model calls, ≈ $0.03–0.10
at Haiku 4.5 prices). The swarm pack shows the active themes (live only).
`SOVA_THEMES_ENABLED=0` switches the step off.

### Stored news: nothing is deleted

Events are evidence for predictions and part of the audit trail; the database is under 500 MB.
What changed instead: up to `SOVA_EMBED_LIMIT` (2,000) of the newest events are embedded and
duplicate-collapsed before triage each pass (the owner's `.env` held 500 until 2026-11-21 and
was raised with this change); events the pre-score ranks under the floor never reach a model
(77 % of GDELT rows and 74 % of EDGAR rows on 2026-11-18..21); events typed `filing.*` and
events flagged for injection are excluded from themes. Still open (ledger B58): stop storing
EDGAR filings of companies outside the universe and GDELT's coded conflict rows at ingestion.

### LLM providers: Anthropic direct, Bedrock as embedder and backup

`SOVA_LLM_PROVIDER=anthropic` sends CHAT to the Anthropic API (`claude-haiku-5-5`, list $0.10 /
$0.50 per million tokens against $1 / $5 for the Haiku 4.5 that Bedrock bills while ledger B33
is open). EMBEDDINGS stay on Bedrock Titan v2 (the Anthropic API has no embedding endpoint;
`events.embedding` is vector(1024)), so `AWS_PROFILE`, `SOVA_AWS_REGION` and
`SOVA_BEDROCK_EMBED_MODEL_ID` are still required. `SOVA_LLM_PROVIDER=bedrock` works as before.

Owner steps to switch:
1. Create an API key in the Claude Console and make sure the account has credit.
2. In the repo-root `.env` add `ANTHROPIC_API_KEY=sk-ant-...` (no `SOVA_` prefix) and change
   `SOVA_LLM_PROVIDER=bedrock` to `SOVA_LLM_PROVIDER=anthropic`. Leave every `AWS_*` and
   `SOVA_BEDROCK_*` line as it is.
3. `sova doctor` (no call: expects `anthropic key OK`, `llm chat anthropic claude-haiku-5-5`),
   then `sova check-llm` (one tiny chat + one Titan embed).
4. `make worker-restart` (the image already has the `anthropic` package since the 2026-11-21
   rebuild). To switch back: `SOVA_LLM_PROVIDER=bedrock`, `make worker-restart`.

Backup (`SOVA_ANTHROPIC_BACKUP_BEDROCK=1`): when Anthropic cannot answer (missing or rejected
key, billing, 429 or 5xx after the SDK's two retries (for a chat stream or the report reader:
after one retry, and only while more than about 20 s of the turn remain), network failure) the call is answered by
the same model in Bedrock form (default `SOVA_BEDROCK_MODEL_ID`, which may itself fall back to
Haiku 4.5, lessons/0016) and Anthropic is skipped process-wide for
`SOVA_ANTHROPIC_BACKUP_COOLDOWN_S` (600), then probed once. A refusal, a 400 or a 404 never
falls back. Backup calls bill at Bedrock rates (about 10x), so the state is loud: the last
outcome is kept in `data/llm-provider-state.json`; `sova doctor` has an `anthropic state` row
(FAIL when the key or billing was rejected) and `sova check-llm` exits 1 in that case. Runs
record usage per model (`output._usage_by_model`), so `sova cost` prices what was billed even
when a run straddled the backup.

Model ids: Bedrock `us.anthropic.claude-haiku-5-5` = Anthropic `claude-haiku-5-5`;
`agents.default_model` may hold either form and is translated for the active provider. A
non-Claude override is refused on the Anthropic provider (`sova agents set-model <agent>
default` clears it). Knobs: `SOVA_ANTHROPIC_MODEL_ID`, `SOVA_ANTHROPIC_EFFORT` (low),
`SOVA_ANTHROPIC_MAX_TOKENS` (8192), `SOVA_ANTHROPIC_MAX_TOKENS_HEADROOM` (1024),
`SOVA_ANTHROPIC_MAX_TOKENS_SCALE` (1.3: callers' caps were tuned in Haiku 4.5 tokens),
`SOVA_ANTHROPIC_TIMEOUT_S` (120). Not verified without a key: that the request is accepted as
built, cache-hit behaviour, and the truncation rate at `low` effort. First day on the new
provider, look at: runs with a second attempt or "truncated at the output-token limit",
`cache_read` above zero on later calls of a pass, and compare a day of triage importance and
swarm output with the Haiku 4.5 days before trusting it (lessons/0017).

### Paper learning mode (`call_follower`)

Every live `up` / `down` call by `research.synthesizer`, `agent.daily_picks`,
`agent.macro_event` and `theme.analyst` takes one 1,000 USD paper position until the call's
horizon ends (backend/sova/strategies/call_follower/spec.md). Long-only: `down` calls go through an inverse
ETF where one is mapped (SH, PSQ, RWM, EUM, TBF, TZA, SOXS), futures / indices / FX through a
proxy ETF, and what cannot be expressed is recorded as such. One open position per (agent,
instrument, direction); a repeat is recorded `duplicate_call`. It has no job of its own: it
enters on `predictions.dispatch` (every 15 minutes), checks exits there and on the 21:30
`paper.run` tick, fills at `paper.fill` / `paper.fill.nse`.

Owner steps to enable (allocation and forced promotion are the owner's to run):
1. `cd backend && uv run sova calls init --target-pct 30` — creates the row at `backtest` and
   its allocation (30 % covers 30 concurrent positions).
2. `make promote STRATEGY=call_follower FORCE=1` — no backtest evidence, so the audited forced
   path (ledger B27).
3. Watch: `sova calls report [--since YYYY-MM-DD] [--calls]` — per agent: followed / not
   expressible / skipped / rejected, realised and open P&L net of fees, as `net` (simulator
   fills) and `net@ref` (entry re-priced at the first bar after the call). **Judge agents on
   `net@ref`** for trades made before 2026-11-22: until then the simulator filled at the last
   stored close, which predates the call (62 % of
   recent calls differ by ≥ 0.5 % between the two). `sova calls coverage` shows what the maps
   can express (about 73 % of the last 30 days' calls). `sova worker status` lists follower
   positions past their horizon with the failing check.
Stop: `make promote STRATEGY=call_follower TO=paused`, then `sova paper flatten call_follower`.

## 2026-11-22: paper fills at the next session's open; who is trading on paper

**Fill model (ledger B16 / B60).** An order decided while its market is closed is now filled at
the OPEN of the first session after the decision (`SOVA_PAPER_DEFERRED_FILL=next_open`, the
default), stamped at that open. It used to fill at the latest stored close — the price from
before the decision — so the overnight gap was credited to or charged against the trade (62 %
of recent followed calls differed by 0.5 % or more). The open is known once that day's bar is
stored, so the fill is booked later the same day:

| UTC | Job | What it does |
|---|---|---|
| 10:19 Mon–Fri | `paper.fill.nse` | NSE and BSE deferred orders, right after `bars.in` (10:15) |
| 14:35 Mon–Fri | `paper.fill` | reconcile broker fills, cancel deferred buys older than 5 days; fills only orders whose session bar is already stored |
| 21:20 Mon–Fri | `paper.fill.us` | US deferred orders, right after `bars.us` (21:15), before `paper.run` (21:30) |

(The 03:50 NSE slot added on 2026-11-21 is replaced by 10:19.) Intraday strategies and 24/7
markets are unaffected: they fill at the bar's close while the market is open.
`SOVA_PAPER_DEFERRED_FILL=last_close` restores the old model. Things that follow from the
new model: a buy sized at the decision price is trimmed at the fill (audited `order.trimmed`)
or cancelled if the gap would take cash below the reserve; an exit decided after the close
executes at the next open, so the overnight gap after a call's horizon is part of its paper
P&L (the scorer still judges the call at the horizon close); a vendor placeholder bar on a
holiday is skipped; futures venues stay on the old model (no strategy orders a future). `sova paper fill` uses the same
setting. Stops and targets on daily-bar strategies still act on closes, one session late.

### What EDGAR and GDELT store (ledger B58, 2026-11-22)

Stored rows are never changed; these settings decide what is ingested from now on.

- **EDGAR** (`SOVA_EDGAR_KEEP`, default `tracked_plus_critical`): every filing of a company
  whose ticker is an active instrument or in a seed universe, plus 8-Ks of any company with a
  ticker carrying an item in `SOVA_EDGAR_ANY_COMPANY_8K_ITEMS` (default 1.03 bankruptcy, 1.05
  cyber incident, 2.04, 2.05, 2.06 impairment, 3.01 delisting notice, 4.01 auditor change, 4.02
  non-reliance on financials, 5.01 change in control). `tracked_only` drops the second half;
  `all` restores the old behaviour. On eleven weeks of history the default keeps 3.2 % of rows
  and every row that was ever triaged ≥ 0.5. One item per filing, titled
  `<form> (<8-K items>) - <company> (<ticker>)`. CIK → ticker comes from the SEC's
  `company_tickers.json`, cached for a day under `<data>/cache/`; if it cannot be read and no
  copy exists the EDGAR sources fail visibly rather than storing nothing silently.
  `SOVA_EDGAR_FORMS` lists the feeds (Schedule 13D is `SCHEDULE 13D`; the old `SC 13D` feed had
  been returning nothing); `SOVA_EDGAR_MAX_PAGES` (4) pages per form per pass.
- **GDELT**: a coded row is kept when its CAMEO class is in `SOVA_GDELT_ROOT_CODES` (13, 15,
  16, 17, 19, 20: threats, force posture, reduced relations, coercion, fighting, mass
  violence), it has `SOVA_GDELT_MIN_MENTIONS` (5) and, with `SOVA_GDELT_ACTORS=international`,
  its two actors are different countries. Rows are merged to one item per article and one per
  actor pair / class / day, and titled with the article's own headline from the slice's GKG
  file. About 3–12 items per slice instead of 100. Measured: since 2026-11-01 GDELT produced 8
  events triaged ≥ 0.6 against 184 from the other sources, and most of the 8 were also in RSS;
  if a week of headline-titled rows still adds nothing, switching the source off is the
  owner's call.
- The triage skill has anchors for filing types (a 4.02 or 1.03 at a tracked large cap scores
  0.7–0.85; routine Form 4 / 13F 0.05–0.25). Check after a day: a few dozen rows per EDGAR
  form at most and under about 150 for GDELT.
- **EDGAR per-company path (ledger B63, 2026-11-23)**: source `edgar.companies` reads
  `https://data.sec.gov/submissions/CIK##########.json` for the companies Sova tracks (148 of
  the 744 tracked symbols have an SEC CIK) and stores the filings the feeds missed, under the
  same accession identity, URL and title, so a filing is stored once whichever path sees it.
  `SOVA_EDGAR_COMPANY_MAX_PER_POLL` (80; 0 = off) companies are read per pass, the ones read
  longest ago first (state in `<data>/cache/sec_company_rotation.json`), one request each with
  0.3 s between requests: about 80 requests and 30 s per pass, every company every second pass.
  `SOVA_EDGAR_COMPANY_FORMS` (4, 8-K, 10-K, 10-Q, SCHEDULE 13D, SCHEDULE 13G): a Schedule
  13D/13G is taken only where the company is the subject; a Form 4 only where it is the issuer
  (for a company that also reports its own holdings the filing's ownership XML is read, at
  most 25 a pass). Measured on 25 tracked companies over 2026-10-26..11-20: the feeds had
  stored 58 of 123 Form 4s, 20 of 28 8-Ks and 7 of 13 10-Qs; the record lists all of them.
  Only filings of the last three days are emitted, so nothing is back-filled.
  `SOVA_EDGAR_FORMS` no longer lists 13F-HR and S-1 (4,076 rows stored, none triaged above
  0.30); name them there to read those feeds again. `SOVA_EDGAR_ANY_COMPANY_FORMS` (blank)
  can keep a feed form for every listed company: `SCHEDULE 13D` keeps each new 5 %+ activist
  stake, about 7 filings a business day. A `.env` that sets `SOVA_EDGAR_FORMS` overrides the
  new default. Check after a day: `sova check-sources` shows `edgar.companies`, and
  `sources.config->'last_stats'` for it shows a handful of new documents per pass.


## Postgres 17 (2026-11-23)

The `db` service runs `pgvector/pgvector:pg17` on the volume `dbdata17` (ledger R64). It was moved
from 16 by dump and restore with the worker stopped: `pg_dump -Fc` to
`data/backups/sova-pg16-2026-11-23.dump`, new volume, `pg_restore --no-owner --exit-on-error`,
then per-table row counts and sequence values compared (`data/backups/counts-pg1{6,7}.txt`,
`seq-pg1{6,7}.txt`). Rollback: stop `db`, set the image back to `pg16` and the volume back to
`dbdata` in compose.yaml, start it (data written after 2026-11-23 08:34 UTC would be lost). The
old volume and the dump stay until the owner says to delete them. The same steps are the recipe
for a future move to a managed Postgres.


## Theme layer: watch-list scoring, news-theme risk cap, GDELT attention (2026-11-23)

Design, measurements and limits: `docs/design/themes.md`. Migration `0008_theme_watch_attention`
(three new tables, nothing altered) is applied to the dev database. The worker image carries
the code only after its next rebuild (`make worker-up`); until then the tables stay empty.

- **`themes.job` now does, in order:** GDELT attention readings (HTTP only, before the
  transaction opens) → watch-list rows for analyses not yet stored (the first pass back-fills
  the live themes: about 20 items, one embedding request per theme) → matching of the events
  that arrived since against open watch items, and a bounded priority boost for matched events
  already queued for a swarm → map and analyses as before. No extra model call. Run output
  gains `watch_items_new`, `watch_hits`, `watch_boosted` and an `attention` block
  (`themes`, `stored`, `failed`, `calls`, `stopped`, `errors`).
- **Time.** Attention adds up to 2 requests per active theme, 6 s apart: about 2 minutes for
  ten themes, about 20-30 s when GDELT throttles (two failures in a row end the step).
- **Commands.** `sova themes` shows per theme the attention line, each watch item with
  `[hit|open|miss]` and its matching headlines, and the hit rate. `sova themes attention` runs
  only the GDELT step (up to 50 min: calls are 40 s apart, six tries). `sova themes update` runs a full pass
  without it (the scheduled `themes.attention` job feeds the readings since 2026-12-05).
  `sova themes duplicates` lists similar active pairs; `sova themes merge --keep T-.. --drop T-..`
  retires one into the other.
- **Settings.** `SOVA_THEMES_WATCH_DAYS` (14; 0 = no matching), `SOVA_THEMES_WATCH_MIN_SIMILARITY`
  (0.50), `SOVA_THEMES_WATCH_MIN_SIMILARITY_OVERLAP` (0.42), `SOVA_THEMES_WATCH_BOOST` (0.15; 0 =
  off), `SOVA_THEMES_ATTENTION_ENABLED` (1), `SOVA_THEMES_ATTENTION_MAX_THEMES` (10),
  `SOVA_THEMES_ATTENTION_TIMESPAN` (7d).
- **Risk.** New check `news_theme_exposure` (14 checks now): gross exposure to one active theme
  across all strategies, pending buys included, <= 15 % of capital. Override per portfolio or
  globally with a `risk_limits` row, key `news_theme_exposure_pct`, value `{"pct": N}`. A
  rejected decision shows `theme T-xxxxxxxx '<title>' (affected|call) gross exposure a -> b`.
- **What to check.** After the first pass on the new image: `sova themes` lists watch items
  for the four analysed themes; `select count(*) from theme_watch_items` is about 20 and does
  not grow by 20 each pass. GDELT: on 2026-11-23 every probe returned HTTP 429 with the
  plain-text rate-limit message, at any request spacing; if `attention.stored` stays 0 for a
  week, set `SOVA_THEMES_ATTENTION_ENABLED=0`. Hit rates mean something from 2026-12-06, when
  the first 14-day windows close.

## P5 dashboard, milestone M0 (2026-12-20)

Plan: docs/design/p5-dashboard-plan.md. What exists after M0:

- **`/api/v1`** (`backend/sova/api/v1/`): `me`, `plans`, `users`, `users/{id}/access`,
  `markets/sessions`, `desk/summary`, `desk/attention`, `desk/timeline`, `strategies`,
  `activity`, `activity/stream`, `ops/health`. `/api/v0` was removed in M7 (only `/health` and `/version` remain outside `/api/v1`). Same bind and same gate as before: loopback, and
  `SOVA_API_AUTH=token` covers `/api/v1/*` too.
- **Who is calling.** With `SOVA_API_AUTH=none` or `token` the caller is the owner. Invited
  users are rows only (no login before P6); the owner previews one with the user menu's
  "View as", which sends `X-Sova-View-As: <user id>`. While previewing, every change is refused.
- **Access.** `user_access` holds a person's sections (`performance`, `portfolio`, `positions`,
  `calls`, `themes`, `news`, `reports`), report kinds, the hide-amounts flag and a plan;
  `plans` holds what a plan may spend on `chat`, `agents`, `intelligence`. Seeded plans:
  `owner`, `family` (no chat, no agents). Review, operations, controls and access admin cannot
  be granted (API check and a database CHECK). Migration `0010_access_plans`.
- **Live updates.** `GET /api/v1/activity/stream` (server-sent events) re-reads the activity
  feed every 2 s; the dashboard refetches what changed and falls back to polling
  `GET /api/v1/activity` every 15 s.
- **Dashboard** (`dashboard/`): `pnpm build` writes `dist/`, which `sova gateway` serves.
  Checks: `pnpm test`, `pnpm check:contrast` (every palette and mode at AA), `pnpm check:tokens`
  (no raw colours, radii or font names outside `src/styles/`), `pnpm size` (first load of the
  Desk: 180 KB gzip JavaScript, 66 KB fonts).
  `make api-types` regenerates `dashboard/src/api/schema.d.ts` from the API schema without a
  server; run it after changing `backend/sova/api/v1/schemas.py`.
- **Looking at it without a browser on the host.** `make dashboard-shots BASE=http://127.0.0.1:8000`
  runs headless Chromium in the Playwright image against a running gateway and writes PNGs to
  `/tmp/sova-shots` (first run pulls the image, about 2 GB).
- **Appearance.** Settings › Display switches mode, palette, fonts, corners and density; each is
  an attribute on `<html>` and a block of CSS variables in `dashboard/src/styles/`. A new
  palette or font set is one CSS file and one entry in `dashboard/src/theme/`.

## P5 dashboard, milestone M1 (2026-12-20)

- **Pages.** Strategies (`/strategies`, `/strategies/<key>`), Portfolio (`/portfolio`, tabs in
  the URL), instrument (`/instruments/<symbol>`), and the audit drawer on any page
  (`?chain=<kind>:<id>`). The command palette (`Ctrl K`) searches instruments, strategies,
  predictions and events through `GET /api/v1/search`.
- **Owner actions** (admin only, never while previewing): Pause, Resume, Flatten, Set target;
  guarded: Change bounds, edit a risk limit. What each does is in
  docs/design/p5-dashboard-plan.md "M1 as built". Each asks for a reason and writes one
  `audit_log` row (`strategy.status_changed`, `strategy.flattened`, `allocation.changed`,
  `allocation.bounds_changed`, `risk_limit.changed`); the Desk shows "limits changed" for 24 h
  after a guarded change. The CLI commands are unchanged and still work.
- **Dashboard pause differs from the CLI pause**: it also cancels the strategy's queued buys.
- **Idempotency.** Every mutation needs an `Idempotency-Key` header; keys live in
  `idempotency_keys` and are pruned after 7 days. Migration `0011_idempotency_search` also adds
  the `pg_trgm` extension and a trigram index on `events.title` for search.
- **Not exposed anywhere in the API:** promotion, orders for the fund, the owner reserve,
  `paper_mode`. The owner's manual account does take orders (see "Manual account").

## P5 dashboard, milestone M2 (2026-12-20)

- **Pages.** Intelligence: `/calls` (scoreboard and ledger), `/themes`, `/themes/<id>`, `/news`
  (stream and Sources); `/graph` and `/map` are placeholders until M6. `/reports` and
  `/reports/<kind>/<date>`; a strategy page has a Reports tab. The bottom ticker can be paused
  or switched off in Settings › Display.
- **Where the numbers come from.** The scoreboard is `scorer.calibration_table`, the same table
  `sova score --by agent` prints; followed P&L is `call_follower.follow_report` (`sova calls
  report`); watch hit rates are the ones `sova themes show` prints. If a screen and a CLI
  command disagree, that is a bug.
- **Theme merge** is offered to the owner under Themes › Possible duplicates. The dashboard
  refuses a merge that would uncap exposure; `sova themes merge` still does whatever it is told.
- **Reports** are read from `data/reports/` through `ReportStore`; a file over 5 MB is listed
  but not opened. Printing a report uses landscape A4.
- **Settings.** `SOVA_NEWS_TICKER_MIN_IMPORTANCE` (default 0.5) is the floor for the ticker and
  for `event.triaged` items in the activity feed.
- **Migration** `0012_news_stream_indexes`: six concurrent indexes on `events` (about 14 MB).

## P5 dashboard, milestone M3: chat (2026-12-20)

- **Using it.** The chat dock opens from the top bar, `Ctrl/Cmd + .` or the palette; `/chat`
  lists past conversations; `/review` holds action proposals waiting for you. Chat is the agent
  `chat.default` (model routing as for every agent: `sova agents set-model chat.default <id>`);
  reports are read by `chat.reader`. Skills `agent.chat` and `agent.chat_reader` are seed files.
- **What it costs.** Each turn is one `agent_runs` row with the user, tokens and cost; it counts
  toward `SOVA_LLM_DAILY_BUDGET_USD` and is refused when the budget is used up. Caps per turn:
  `SOVA_CHAT_MAX_TOOL_CALLS` (8), `SOVA_CHAT_MAX_STEPS` (6), `SOVA_CHAT_MAX_OUTPUT_TOKENS` (1200),
  `SOVA_CHAT_TURN_TIMEOUT_S` (90; 1200 is the answer budget, the cap sent to the Anthropic API is
  2,584 a call with thinking; the timeout is also each model call's own timeout). `SOVA_CHAT_OWNER_MONTHLY_USD` (0 = no monthly limit for the
  owner). `sova cost today --by agent` shows chat beside the other agents.
- **Research launches** from the dashboard, chat or `sova mcp --allow-launch` are queued on the bus
  for the worker's swarm consumer (owner priority; the worker's expiry and storyline guard still
  apply); at most `SOVA_RESEARCH_OWNER_DAILY_CAP` (6) per UTC day. A launch on an event triage
  already queued raises that entry (owner priority, fresh age) instead of adding one.
- **`sova mcp`** gives an MCP client (Claude Code, Kiro, a desktop app) the same tools over stdio as
  the owner; see README "sova mcp: what it exposes, and to whom". Every call writes an
  `mcp.tool_called` audit row.
- **Migration** `0013_chat`. New dependency `mcp` (MIT) and its packages in `backend/uv.lock`.
- **The compose worker image** was built on 2026-12-06 and does not contain the P5 code. Nothing
  in P5 needs it (the API runs from the host venv and the swarm message shape is unchanged), but
  the batched `call_follower.follow_report` and the other shared changes reach the worker only
  after `make worker-up` rebuilds it — the owner's call.

## P5 dashboard, milestone M4: owner notes (2026-12-20)

- **Using it.** Review › Owner notes: write a note (kind, who reads it, up to 500 characters),
  edit (a new version), delete (Undo, or restore later from Deleted). Notes an agent proposes wait
  under Review › Waiting. The audit drawer shows which notes a call saw; Calls has a "With owner
  notes" filter.
- **Who reads them.** Chat (`chat` scope) and, when the scope is that agent or "every agent", the
  research synthesizer, the theme analyst and the strategies that ask a model, and the direction
  brief. The worker's agents read notes only once the worker runs this code (`make worker-up`).
- **What they cannot do.** Change limits, allocations, trading, output formats or injection
  flags; a note asking for that is refused at write (`memory_refused:<category>`) and ignored if it
  slips through. See docs/design/p5-dashboard-plan.md "M4 as built".
- **Skills.** `sova doctor` warns when a seed skill file differs from the active version; fix with
  `sova seed`.
- **Migrations** `0014_memories`, `0015_memory_scope_words`.

## P5 dashboard, milestone M5: the weekly self-improvement review (2026-12-20)

- **What runs.** `review.weekly`, Saturday 06:00 UTC (`SOVA_CRON_REVIEW_WEEKLY`), budget-guarded:
  one model call (the reviewer agent `review.weekly`, routed like every agent: `sova agents
  set-model review.weekly <id>`) over figures Sova's code computed for the last 28 days (scores
  with baselines and the steered split, calibration bins, followed paper P&L, repeated risk
  rejections, strategy P&L, expired orders, theme watch hit rates, cost per agent, allocator
  metrics) and the active text of the role skills it may change. It drafts at most 2 staged skill
  versions, 4 parameter proposals and 3 allocation proposals; usually fewer, often none. The
  worker image predates P5: the job exists only once the worker is rebuilt from this code
  (`make worker-up`).
- **Cost.** Measured on the first live dry run (2026-12-20): 24,455 tokens in, 1,901 out,
  $0.0034 on Haiku 5.5 (Anthropic list price). The upper bound `--estimate` prints (every
  input token uncached, the whole 8,000-token reply, one retry) is $0.013; at the Bedrock
  Haiku 4.5 rates about $0.07 a call. Parameter proposals add backtests (seconds each, no
  model call).
- **Missed run.** `review.weekly.retry` fires hourly on Saturday 07:00-23:00 UTC and runs the
  review only when no scheduled run started that day or the last one found the lock taken;
  otherwise it writes nothing. Still one model call per ISO week.
- **By hand.** `sova review weekly --estimate` (input size and the upper-bound cost, no model
  call), `sova review weekly --dry-run` (the model call; writes nothing but its own run, which
  carries the output), `sova review weekly` (writes the drafts).
- **Deciding.** Review › Skill versions (diff against the version in force, the evidence, the
  trial once activated; Activate needs the "no measured comparison" tick for a reviewer draft;
  rollback = activate the retired version) and Review › Parameters & allocation (current →
  proposed, the bounds, the backtest of both values on the window and its earlier and later
  halves, with a noise margin; a value that stops trading is never called evidence). Accepting a
  parameter writes `strategies.config` through `controls.set_strategy_param` and audits
  `strategy.config_changed`; an allocation runs the same target change as the Portfolio control.
- **What it may touch** is code (`sova/intelligence/review_policy.py`): only the reviewer
  region (between `<!-- reviewer:begin -->` and `<!-- reviewer:end -->`) of the role skills of
  the synthesizer, theme analyst, macro-event SOP and the strategies that allow it —
  everything outside must equal the seed file, byte for byte; per-strategy
  parameter keys and ranges from each strategy's spec; allocation targets only where every
  realized input is measured and the allocator's ask passes its ±3 cap (the base moves by the
  excess only). Agents never see the markers.
- **After pulling this:** run `sova seed` once. It adds `agent.review_weekly` and activates a new
  version of each of the six skills (their files gained the two marker lines; the text agents
  read is unchanged). Until then no skill is offered to the reviewer.
- **Seed and the owner's choice.** `sova seed` keeps a version the owner activated and stages a
  changed seed file beside it (the note says so); `sova seed --force-skills` activates the seed
  text anyway. `sova doctor` no longer warns about an owner-chosen version; it still warns when a
  file's text is in no version at all.
- **Migration** `0016_skill_review` (`skill_versions.promoted_by`, `decided_*`, status `rejected`).

## P5 dashboard, milestone M6: graph and map (2026-12-20)

- **Pages.** `/graph` (start from an event, entity, theme or call; `?type=&id=&hops=&relations=&since=&until=&dups=1&view=list&node=`)
  and `/map` (`?layer=events|markets|themes&range=&window=&theme=&country=&view=table`). These
  replace the M2 placeholders. "Open in graph" sits on the audit drawer's event and call steps,
  the theme page, news rows and ledger rows; entity hits in the palette open the graph.
- **API** (reads only): `GET /api/v1/graph/neighborhood`, `/graph/search` (sections per node type:
  events and entities `news`, themes `themes`, calls `calls`), `/map/events` (`news`),
  `/map/markets` (`performance`: market data, no plan delay), `/map/links?theme=` (`themes`).
- **Migration** `0017_graph_rank_index`: one partial index on `events` in the graph's rank order,
  built CONCURRENTLY (the worker keeps writing). `make migrate` applies it.
- **Market move reference table** lives in one place, `MARKET_REFERENCES` in
  `backend/sova/api/v1/geo.py`. A country gets a value only when its instrument has stored daily
  bars; on 2026-12-20 that is US (SPY), India (^NSEI), Japan (EWJ) and China (FXI). Adding a
  country is adding its instrument to the seed pack and its daily bars to the bar jobs; nothing on
  the map fetches anything.
- **Country codes** are `backend/sova/api/v1/geo_codes.py` (ISO 3166-1, checked in). A
  `geo.country` value that is no ISO code (today only `EU`) is counted and named on the map, never
  drawn; `tests/test_graph_map.py` fails if a new one appears without an entry in `NOT_COUNTRIES`.
- **The canvas needs WebGL 2.** Without it the page says so and the list view carries the graph.
  Screenshots render it in the Playwright image (SwiftShader).
- **Flow sources** are evaluated, not built: docs/research/flow-sources-2026-12.md, ledger B70.
- **Screenshots without a registry.** `make dashboard-shots` installs Playwright from npm inside
  the container on every run. `make dashboard-shots-image` builds `sova-shots:1.49.1` once
  (docker/playwright/Dockerfile, the package baked in); after that `make dashboard-shots-offline
  BASE=http://127.0.0.1:8010 [ONLY=m6-]` takes the same pictures into /tmp/sova-shots with no
  network access beyond the gateway. Every non-GET request a shot makes is aborted by the script.
- **Read limit and compression.** API reads (GET, HEAD) run under `SOVA_API_STATEMENT_TIMEOUT_MS`
  (default 5000; 0 is off) through `SET LOCAL statement_timeout`; mutations, the chat stream,
  the worker, the CLI and migrations are not limited. Answers over 1 KB are gzip-compressed for
  clients that accept it (a graph is about 900 KB of JSON); event streams never are.

## P5 dashboard, milestone M7: Operations, access CLI, gateway service (2026-12-20)

- **Operations page** (`/ops`, owner only, read-only): Jobs, Doctor, Cost, Data quality, Audit
  log, Activity. Backed by `GET /api/v1/ops/{jobs, jobs/{key}/runs, doctor, cost, budget, agents,
  data-quality, audit-log, forecast/compare, forecast/gate}`. `/ops/doctor` runs the doctor
  checks without the model probe and without writing; the answer is cached 60 s.
- **People** are managed in a terminal until logins arrive (P6); every change needs a reason and
  writes an audit row with the owner as actor:
  `sova users list` · `sova users add --email E --name N --reason R` ·
  `sova users access <email> --sections a,b --hide-amounts on --reason R`.
  `/settings/access` lists people and what can be granted, read-only, with "View as".
- **Display** choices are stored per user (`users.display`, `PUT /api/v1/me/display`); the
  browser keeps a copy so the page paints in the right look.
- **Gateway**: `sova gateway` starts the compose `db` container when it is not running and says
  so (`--no-db-start` skips). To keep the gateway up across reboots:
  `sova service install` (crontab `@reboot` and `*/5` running `scripts/gateway-watchdog.sh`,
  always on 127.0.0.1), `sova service status`, `sova service pause|resume` (`data/gateway.paused`),
  `sova service remove`; `--dry-run` prints what would change. Make: `service-install`,
  `service-remove`, `service-status`, `gateway-pause`, `gateway-resume`. Not installed by default.
- **Migration 0018** is applied by `alembic upgrade head` (one index is built CONCURRENTLY).
- **`/api/v0` is gone**; only `/health` and `/version` remain outside `/api/v1`.
- **Worker**: the B72 change in `risk/engine.py` and the chat heartbeat reach the worker at its
  next rebuild (`make worker-up`). Nothing needs it sooner: no strategy has a loss limit set.
- **Chat**: a reply stuck in a tool is released about 60 s after its last heartbeat once
  cancelled; `SOVA_CHAT_HEARTBEAT_S` (default 20, 0 switches the heartbeat off).

## Manual account (2026-12-30)

The owner's own paper account, traded by hand on the dashboard's **Manual** page (owner only).
Code: `sova/execution/manual.py`, `api/v1/manual_routes.py`, `ingestion/marketdata/quotes.py`.

- **Its own money.** A second paper portfolio named `manual`, opened from the page with an amount
  (10,000 USD unless changed). Nothing is taken from the strategies. It is not a strategy of the main
  book because that book cannot value a name without stored bars: its daily loss check fails closed
  on one, and that check guards every strategy.
- **Prices are live and not stored.** yfinance first; Alpaca when Yahoo does not answer and the
  symbol is one Sova already knows. A price stays in memory for 15 seconds. What is stored: each
  trade (time, symbol, side, shares, price, fee, note), the position and its lots, and one total
  account value a day for the chart. A symbol Sova did not know gets an `instruments` row with
  `is_active = false`, which keeps every bar and news job away from it.
- **What can be traded.** US and NSE / BSE stocks and funds, and coins priced in USD. Long only. No
  indexes, futures, currencies, options or other exchanges (Sova has no trading hours for them).
- **Orders.** At the live price, limit or stop. With the market closed an order waits for the open. The
  worker checks waiting orders once a minute (`manual.orders`); a price touched between two checks
  is missed. Fills are at the live price with the usual fees and no added slippage. Nothing trades
  on a price older than 30 minutes, or when it moved over 1 % since the screen showed it.
- **Jobs.** `manual.orders` every minute (a run is recorded only when something happened),
  `manual.value` at 21:10 UTC with a second try at 21:40 (skipped while a holding has no live price).
  Both need a worker built from this code: until `make worker-up`, waiting orders do not fill.
- **Cash** is what each trade moved at the exchange rate of that moment, so it does not drift with
  the rupee; a holding's gain includes the currency's move. (The main book restates at today's rate.)
- **Splits** are applied by the daily `corporate.actions` job, as for the strategies' holdings. Before
  the first check of a symbol's waiting orders each day, the worker looks its splits up again; while
  that fails the orders wait, so a stop never sells the old share count at the new price.
- **A lost answer.** The page keeps an unanswered order and only lets it be repeated under the same
  Idempotency-Key; the server answers a repeat before it asks for a price. One order, one trade.
- **Privacy.** The account is in no user's `portfolio_ids`, and names only it has met are left out of
  search and instrument pages. When the fund starts to track such a name, the same row is switched on.

## Strategy folders (2026-12-30)

Each strategy is one folder: docs/strategy-folders.md. The worker's jobs for strategies come from
their `strategy.yaml`; `SOVA_CRON_<JOB>` in `.env` still moves one. `sova doctor` has a `folders` row,
and the Desk shows a red item when a strategy that should trade is not running.

The private strategies are in their own repository, cloned at `private/` (`SOVA_STRATEGY_REPO` in
`.env`). `make strategies-pull` fetches updates; then `make worker-restart` and restart the gateway.
Without that clone their jobs do not run and what they hold is not managed.

**The live site runs from this checkout.** A change that moves or deletes files breaks its pages until
it is restarted, because parts of the code are imported on first use. Do such work in a separate
checkout (`git worktree add`) and merge it with the gateway stopped (lessons/0038).
