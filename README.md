# Sova

Personal intelligent trading platform: an OSINT-driven research engine feeding a
trading engine, with an auditable prediction-validation loop at its core.
Independent of any employer-specific tooling — plain Python, Node, Docker, Postgres.

**Execution is paper-trading and backtesting only.** Live trading is hard-gated in
code and requires explicit per-session owner approval (see `docs/decisions/ADR-0005`).

## Layout

```
backend/     Python 3.12 (uv) — FastAPI API, worker, domain models, providers, intelligence, risk
dashboard/   React 19 + Vite + TypeScript + Tailwind (pnpm) — operating picture UI
docs/        Architecture, data model, ADRs, design, operations, research reports
private/     Not in this repository: your own strategies (docs/strategy-folders.md)
lessons/     Project memory: one lesson per file (see lessons/README.md)
compose.yaml Postgres 17 + pgvector, API, worker, optional Ollama
```

## Quick start (one terminal runs everything)

Requirements: Docker (compose v2), Python 3.12 via `uv`, Node 22 (pnpm via corepack),
an AWS profile on your **personal** account with Bedrock model access
(the chat model in `SOVA_BEDROCK_MODEL_ID` + Titan Embed v2) in `SOVA_AWS_REGION`.

```bash
make install-cli         # ~/.local/bin/sova -> scripts/sova; `sova <cmd>` from any directory
sova setup               # tools, .env from .env.example, db up, schema, seed, check-llm, dashboard build
sova doctor              # OK / WARN / FAIL table with fix hints (add --llm for a real Bedrock call)
make worker-up           # the scheduler (compose worker; survives reboots and crashes)
sova gateway             # API + dashboard in THIS terminal -> http://127.0.0.1:8000
```

The compose `worker` is the scheduler (every job runs on its cron while the container is up);
`sova gateway` is the viewer: the API and the dashboard in one foreground process (run it in
a tmux pane), Ctrl-C stops it and the worker keeps running. The only URL you need is
`http://127.0.0.1:8000` (dashboard; `/health`, `/api/v1/...`, `/docs` on the same port).
Everything else is monitored and configured from the UI and `.env`. `sova setup` is
idempotent and never overwrites `.env`; fill in the blank keys it lists (names only, grouped by
what they unlock), then `sova doctor --llm`. The manual equivalent of `sova setup`:

```bash
cp .env.example .env     # fill in keys; blank keys just disable that source
make db-up               # Postgres 17 + pgvector on localhost:5433
make migrate             # apply schema (alembic)
make seed                # sources, instruments, entities, versioned skills
make check-sources       # probe every configured data/news source
make check-llm           # one tiny Bedrock chat + embedding call
make dash-build          # dashboard/dist, what `sova gateway` serves
```

`.env` lives at the repo root and is gitignored. `AWS_PROFILE` / `AWS_*` set there
are exported for boto3 at startup (lessons/0010). If `make check-llm` fails with an
expired token: `aws sso login --profile <your-profile>`.

**Laptop without Docker?** `make worker` runs the same scheduler process in the host venv
(`make worker-watchdog-install` restarts it from cron); there is still exactly one scheduler
per machine. Hosted shape (API on a host, dashboard on S3 behind a login):
docs/design/deployment-shapes.md.

## Running it

Owner runbook (schedule, pausing, manual day, downtime effects, space): `docs/operations.md`.

The compose worker runs every scheduled row below; `sova gateway` serves the API and the
dashboard. Everything else is ad-hoc.

| Command | What it does |
|---|---|
| `sova gateway` (`make gateway`) | API + built dashboard on `http://127.0.0.1:8000`; banner with model, budget and the worker heartbeat as `make worker-status` sees it; Ctrl-C stops the gateway only. The scheduler is the compose worker (S8, 2026-11-08: no in-process scheduler, no owner guard) | free |
| `make worker-up` (compose; `make worker` = same process in the host venv) | Scheduler (every cron string is a `SOVA_CRON_*` setting): news ingest every 2 h; three LLM passes a day — a decision-model pre-score of fresh events, then triage of the ≤150 highest-ranked at 02:05/11:05/22:05 UTC, embeddings +15 min, swarm consumer +20 min (≤2 per run, ≤6 per day); US bars 21:15 UTC, India bars 10:15 UTC, crypto/forex every 4 h (+ daily 00:10); scoring daily 23:00 UTC; paper loop weekdays — `paper.fill` 14:35 UTC and `paper.fill.nse` 03:50 UTC (reconcile in-flight orders, cancel deferred buys older than 5 days, submit the rest) and `paper.run` 21:30 UTC (reconcile, then one strategy tick); and the jobs a strategy brings in its own folder. `decision.shadow` 02:35/11:35/22:35 UTC shadows every triaged event through the Jev decision model when `SOVA_TYPESAFE_API_KEY` is set (≈ $0.00005 per event; never changes a verdict). Every LLM job checks the daily budget (`SOVA_LLM_DAILY_BUDGET_USD`, default $3) first; ≈ $2/day at full utilisation |
| `make api` | FastAPI on :8000 (`/health`, `/version`, `/api/v1/...`; `/api/v0` was removed in P5 M7) |
| `make dash` | Dashboard dev server on :5173 |
| `make up` / `make down` | Same stack via Docker Compose |

If the worker is running, nothing needs to be triggered by hand: predictions are
scored automatically once their horizon ends and the daily bar exists (a 60 h grace
period protects against weekends and late bars). Without the worker, run the
ad-hoc commands below yourself — `sova score` backfills missing bars on demand.

Run the worker as the compose service (`make worker-up`; `restart: unless-stopped`, so it
survives reboots), check it with `make worker-status`, follow it with `make worker-logs`.
Prefer the host venv? `make worker-watchdog-install` adds a cron watchdog that restarts
`make worker` when it is not running. Both paths: docs/operations.md "Start, stop, pause".
A bare `nohup make worker &` dies with the host and nothing restarts it.

## Ad-hoc commands (all `cd backend && uv run sova <cmd>`; Make wrappers noted)

| Command | Purpose | Cost / time |
|---|---|---|
| `sova ingest [--hours N] [--source NAME]` (`make ingest`) | Pull news/filings/OSINT from every active source into documents → events | free; ~20 s |
| `sova triage --limit N` (`make triage-smoke` = 10) | LLM scores untriaged events (importance, horizon, symbols); ≥0.6 queues a swarm | ~$0.0024/event; 15 events per call, ~30 s per call |
| `sova embed --limit N` | Titan embeddings, near-duplicate collapse, historical links | negligible; ~0.2 s/event |
| `sova swarm --max N` (`make swarm-smoke` = 1) | Drain queued `event.triaged` messages: one research swarm each | ~$0.14/swarm with caching; 2–4 min each, sequential |
| `sova research <event_id>` | Force a swarm on one event (no queue) | same as above |
| `sova score [--by agent\|strategy] [--mode live\|retrodiction]` | Mature and score predictions past horizon; print calibration | free (bars via yfinance fallback) |
| `sova retrodict --as-of 2026-06-10T12:00Z --hours 6 ...` | Replay a historical moment with a time cutoff and score the swarm's own predictions | swarm cost × events |
| `sova calendar [--market US\|NSE\|...] [--year 2027]` | Session status, next open/close, holidays | free |
| `sova skills list\|promote <key> <version>` | Versioned skill pack management | free |
| `sova review weekly [--estimate] [--dry-run] [--since YYYY-MM-DD]` | The weekly self-improvement review now (the worker runs it Saturdays 06:00 UTC): drafts staged skill versions and parameter / allocation proposals for Review; `--dry-run` writes nothing but its run; nothing it writes changes behaviour | one model call, ~$0.01 on Haiku 5.5; backtests seconds each |
| `sova check-sources` / `sova check-llm` / `sova bars` / `sova seed` | Diagnostics and data loading | free |
| `sova broker check\|account\|positions [--broker sim\|alpaca_paper]` (`make broker-check`) | Read-only probes of the paper broker (Alpaca paper when keys are set, else the in-process sim); never places an order | free; ~1 s |
| `sova paper init [--capital 100000 --reserve 20000 --target-pct 10]` (`make paper-init`) | Create the default paper portfolio, strategy rows and a base allocation per strategy | free; instant |
| `sova backtest <strategy> --start YYYY-MM-DD --end YYYY-MM-DD [--universe SPY,QQQ] [--persist] [--no-backfill]` (`make backtest`) | Deterministic 1d backtest: next-session-open fills, strict marks (no lookahead), null baselines; writes a `backtests` row | free (bars backfilled via the market-data chain, yfinance fallback); seconds to ~1 min |
| `sova paper promote <strategy> [--to paper]` | Move a strategy to status `paper` (requires a succeeded backtest) or `paused` / `retired` | free; instant |
| `sova paper run <strategy> [--broker sim\|alpaca_paper] [--allow-closed]` (`make paper-run STRATEGY=…`) | Reconcile in-flight orders, submit deferred ones, then one `on_schedule` tick through risk engine and broker | free; seconds (Alpaca: a few API calls, 200/min budget) |
| `sova paper fill [--broker sim\|alpaca_paper]` (`make paper-fill`) | Reconcile + submit deferred orders without ticking a strategy (what the worker's `paper.fill` does) | free; seconds |
| `sova paper status [--last N]` (`make paper-status`) | Equity, cash, positions, pending and in-flight orders, last decisions | free; instant |
| `sova calls report [--since YYYY-MM-DD] [--calls]` / `sova calls coverage [--days 30]` / `sova calls init [--target-pct 30]` (`make calls-report`) | Paper learning mode (`call_follower`, backend/sova/strategies/call_follower/spec.md): per source agent, calls followed / not expressible / skipped / rejected and realised + open P&L net of fees (at the simulator's fills and at a call-time reference entry), plus positions past their horizon; `coverage` shows what the proxy / inverse maps can express; `init` creates the strategy row (backtest) and its base allocation | free; instant |
| `sova allocate show` / `sova allocate review [--apply]` (`make allocate-show` / `make allocate-review`) | Allocator: base/tilt/effective targets per strategy; dry-run (or write) a rebalance proposal | free; instant |
| `sova strategy elicit <intake-file> [--provider echo]` / `sova strategy list-intake` | Turn an owner questionnaire or prose strategy into a spec: verbatim rules, measurable proxies with sweep ranges, numbered ambiguity list; creates a `draft` strategy row | ~$0.08 per file on Haiku; 1–2 min |
| `make strategies-pull` / `make test-private` | Clone or update your private strategies from `SOVA_STRATEGY_REPO` into `private/` / run their tests (docs/strategy-folders.md) | free; seconds |
| `sova intraday bars SPY,IWM --timeframe 5m [--sessions N]` | Fetch IEX 5-minute (or 1h) bars for the current/last session into `bars` | free; seconds |
| `sova intraday run <key> [--now ISO] [--dry-run]` / `sova intraday flatten [<key>]` / `sova intraday backtest <key> --start --end` | Dispatch `on_bar` over today's intraday bars; force flat-by/leveraged-holding closes; 5-minute replay backtest | free (sim); seconds |
| `sova cost today\|month [--by agent\|model\|day]` (`make cost [PERIOD=month] [BY=model]`) | LLM spend summed from `agent_runs` at list prices (tokens, cache reads/writes, USD) and today's position against the daily budget; also `GET /api/v1/ops/cost` and `/ops/budget` (owner only) | free; instant |
| `sova agents list [--all] [--days N]` / `sova agents set-model <agent_key> <model_id\|default>` (`make agents-list`, `make agents-set-model AGENT=… MODEL=…`) | Model routing for every model-calling agent (triage, the six swarm roles, the strategies that ask a model, `strategy_elicitor`, `decision.llm`): `list` shows the DB override, the model each agent would call right now and where it comes from, runs and spend over N days; `set-model` writes `agents.default_model` (audited `agent.model_changed`; `default` clears it). Precedence DB override > `SOVA_BEDROCK_MODEL_ID` (two levels since 2026-11-07) | free; instant |
| `sova macro-event run --event "what happened" [--symbols A,B] [--terms t1,t2] [--since-hours 36] [--max-calls 4] [--dry-run]` / `sova macro-event list` (`make macro-event EVENT="..." [DRY=1]`) | On-demand macro-event SOP (docs/strategies/macro-event.md): the stored events matching your words, open predictions by other agents and the latest 1d features for a fixed hedge universe (index, sector, rates, dollar, gold, defense, regions, TNA/TZA, SOXL/SOXS) go into ONE model call that returns bull-or-bear calls with a chain, a size, a horizon and a falsifier; valid calls are registered as predictions (`agent.macro_event`, scored like every other) and the report lands under `data/reports/macro-event/`. Run it when you catch news (an election result, a central-bank surprise, an escalation); `--dry-run` rolls everything back. Advisory, never an order | one Haiku call ≈ $0.03 |
| `sova paper flatten <strategy>` | Close every open paper position of one strategy through the normal engine path (close decisions → orders; deferred to the next open when the market is closed and executed by `paper.fill`), then `sova paper promote <strategy> --to retired` to take it out of `paper-main`. Owner tool for a strategy holding positions nobody manages (S3) | free |
| `sova bars-audit [--days 150] [--threshold 0.35]` (`make bars-audit`) | Close-to-close jumps that look like unadjusted splits or bad prints in the stored 1d bars; re-pull a hit with `sova bars <symbol> --days 400` (Alpaca history is split-adjusted since 2026-11-06) | free; instant |
| `sova splits sync` / `sova splits list` | Look up stock splits for held / on-order / gapped equities and ETFs and apply each once to the stored bars and the paper ledger (also runs 03:10 and 13:10 UTC Mon–Fri and after each daily equity bar refresh); list what was applied | free; ~1 min |
| `sova themes duplicates [--min-similarity 0.55]` / `sova themes merge --keep T-.. --drop T-..` | Active theme pairs with similar centroids; file one theme's events under another and retire it (kept as dormant history) | free; instant |
| `sova decision probe "<text>" \| --event <uuid>` / `sova decision shadow [--limit N]` / `sova decision compare [--days N] [--band 0.6]` (`make decision-probe TEXT=…`, `make decision-shadow`, `make decision-compare`) | Jev (TypeSafe) decision-model trial behind the `DecisionProvider` port: `probe` runs one state through Jev AND the LLM adapter; `shadow` answers the four triage pre-filter questions for triaged events and stores them next to triage's verdict (never changes it); `compare` prints importance correlation, ≥0.6-band precision/recall, type and injection-flag agreement, latency and cost per event, and Brier by importance band (docs/research/jev-typesafe-2026-10.md) | Jev ≈ $0.00005 and ~0.1 s per event (list price $0.042/M input tokens); probe's LLM side ≈ $0.002 |
| `sova forecast run [--symbols A,B] [--horizon 5] [--refresh] [--dry-run]` / `sova forecast show <symbol>` (`make forecast-run`, `make forecast-show SYMBOL=…`) | Model-only forecasts behind the `ForecastProvider` port: the persistence baseline registers one 5-session prediction per `forecast_core` name (always `neutral`, confidence = its probability of staying inside the 0.5 % band, 10–90 % band in attrs); the worker's `forecast.daily` runs it at 22:40 UTC Mon–Fri; `show` lists calls and outcomes. The TimesFM sidecar that also ran here (`forecast.timesfm`) was removed on 2026-12-05; its stored rows stay (docs/operations.md "Forecast sidecar (removed 2026-12-05)") | $0; instant, bars refresh ≈ 5 s |
| `sova forecast compare [--days N] [--symbols A,B] [--json]` (`make forecast-compare [DAYS=…] [SYMBOLS=…]`); also `GET /api/v1/ops/forecast/compare?days=` and `GET /api/v1/ops/forecast/gate` (owner only) | The TimesFM-vs-null gate over the stored rows (TimesFM stopped writing on 2026-11-22, sidecar removed 2026-12-05), like for like (ledger B36): per agent and per symbol over scored rows a **3-way Brier** from P(up/neutral/down) read off each model's stored decile paths, **CRPS** of the quantile path at the horizon (in % of the last close), 10–90 % band coverage and directional hit rate; the paired TimesFM − persistence difference with a bootstrap 90 % CI; the verdict `NOT_READY` (< 40 scored per agent) / `PASS` (both metrics better, CI excludes 0) / `FAIL`. With no scored rows yet it says so and lists the open predictions' standing labelled *unscored*. Computed on read, nothing stored; `sova forecast show <symbol>` prints each row's context, deciles at h, derived probabilities and the registered call (docs/research/forecast-timesfm-2026-10.md) | $0; instant |
| `sova users list` · `sova users add --email E --name N --reason R` · `sova users access <email> --sections a,b --hide-amounts on --reason R` | People and what each sees (sections, report kinds, hide amounts, plan); audited with the owner as actor. The Access screen arrives with logins in P6 |
| `sova service install\|remove\|status\|pause\|resume [--dry-run]` (`make service-install` …) | Cron watchdog (`@reboot`, `*/5`) that keeps `sova gateway` up on 127.0.0.1; not installed by default |
| `sova mcp [--allow-launch]` | Sova's tool registry as an MCP server on stdin / stdout, for an MCP client on this machine (e.g. `claude mcp add sova -- sova mcp`): the same read tools the dashboard chat uses, plus `propose_action`, which only drafts a proposal for Review. It opens no socket, runs as the owner and audits every call (`mcp.tool_called`). `--allow-launch` adds `launch_research` (queues a research swarm for the worker). Risk limits, allocation bounds, promotion, orders and user admin are not tools | free (the client's model pays) |

Costs assume Claude Haiku 4.5 on Bedrock ($1 / $5 per M tokens; cache reads $0.10) —
list prices, verify against your bill. Daily ceiling at the default cadence and the budget
guard: `docs/operations.md` ("What it costs, and the cap").

### `sova mcp`: what it exposes, and to whom

- **Stdio only.** The process talks on stdin / stdout to the MCP client that started it. It
  opens no socket and listens on nothing. Whoever can start it already has the repository, the
  database and `.env`; it runs as the owner.
- **Read and propose by default.** Read tools have no effect; `propose_action` only drafts a
  proposal the owner accepts or rejects in the dashboard, and is refused once the session has
  returned fetched text (as launches and note proposals are). Risk limits, allocation bounds,
  promotion, orders and user admin are not tools, with any flag.
- **`read_report` hands the raw report text to the external agent**, labelled as untrusted
  data, one part per call. The dashboard chat puts a no-tools reader in between; an MCP client
  reads the text with its own model, so its own handling of untrusted text is what protects it.
- **Launch needs `--allow-launch`** and queues a research swarm at once (your client's approval
  of the tool call is the confirmation). It is capped per UTC day for every door together
  (`SOVA_RESEARCH_OWNER_DAILY_CAP`, default 6) and is refused once the session has returned any
  untrusted tool output.
- **Every call is audited** (`mcp.tool_called`: tool, tier, ok; never the arguments).
- **Dashboard chat transcripts are plain rows** (`chat_messages`). Anyone with access to the
  database can read them; deleting a chat hides it from the API and does not erase it.

### What a research swarm is

One swarm = one trigger event, five or six LLM calls in sequence, each a role with
its own versioned skill on top of a shared, prompt-cached baseline:

1. **Geopolitics & macro analyst** and **sector & company analyst** (plus a
   **flow analyst** for filings) write atomic claims, affected entities/instruments
   and typed graph edges from the event pack (claims, linked entities, instruments
   in scope, historical analogues, market clock).
2. **Chain-of-events analyst** builds the 2–4 hop link table and drafts candidate
   predictions with base rates and falsifiers.
3. **Devil's advocate** attacks each candidate (priced-in, weakest link) and
   assigns a confidence haircut.
4. **Synthesizer** resolves the debate into ≤5 pre-registered predictions or
   abstains with a reason.

Everything is persisted: claims, edges, per-role `agent_runs` (tokens, cache usage,
timings), rejected candidates with reasons, and immutable predictions with
evidence links. Resources: Bedrock tokens (~50k uncached + ~90k cached reads in,
~15k out), a few dozen Postgres rows, negligible CPU. Swarms run one at a time;
the worker caps a run at 2 and a UTC day at 6 (`SOVA_SWARM_MAX_PER_RUN`,
`SOVA_SWARM_DAILY_CAP`), and skips the run when the daily LLM budget is spent.

### Paper loop (execution is paper-only, ADR-0005)

```
sova paper init                                   # portfolio (100k, 20k reserve) + strategy rows, status 'backtest'
sova backtest baseline_momentum --start 2025-01-01 --end 2026-09-01    # evidence: a `backtests` row
sova paper promote baseline_momentum              # backtest -> paper (refused without a succeeded backtest)
make worker                                        # paper.fill 14:35 UTC + paper.run 21:30 UTC, weekdays
#   or by hand: make paper-run STRATEGY=baseline_momentum [BROKER=alpaca_paper]; make paper-fill
sova paper status                                 # positions, pending/in-flight orders, last decisions
```

How an approved order becomes a position depends on the broker:

- **`sim`** (default, no keys): strict market hours. A strategy ticks after the
  close, so its orders are left `new` and submitted by the next `paper.fill`/`paper run`
  once the market is open, priced at the open of the first session after the decision (booked once that day's bar
  is stored; `SOVA_PAPER_DEFERRED_FILL=last_close` restores the old stale-close fill). If that
  day is a holiday the order simply stays pending (audited once). Sizing reserves
  room for slippage *and* the sim's per-asset-class fee (25 bps on crypto) so a fill
  can never dip into the owner's reserve.
- **`alpaca_paper`** (`SOVA_ALPACA_API_KEY/_SECRET`, US equities/ETFs only): order
  placement is **asynchronous**. `POST /v2/orders` answers `accepted`; the order is
  stored as `submitted` with its Alpaca id and the fill arrives later. The worker
  (`paper.fill`, `paper.run`) — or a manual `sova paper run|fill` — performs the
  **reconciliation**: it polls `GET /v2/orders/{id}`, books only the quantity not yet
  recorded (idempotent), turns partial fills into `partially_filled` (decision stays
  `approved` until fully filled) and closes cancelled/expired/rejected orders with the
  broker's reason on the decision. Nothing is booked until Alpaca confirms it. The
  adapter only ever talks to `paper-api.alpaca.markets`: any other host, or a redirect
  away from it, raises `LiveTradingLockedError` before the keys travel.

## Tests and lint

```bash
make test        # backend suite, on the dev Postgres after `make seed` and `sova paper init`
make lint        # ruff
```

Tests run inside rolled-back transactions and are written to survive a dirty dev
database (lessons/0008).

## Architecture in one paragraph

Everything environment-dependent sits behind a port (hexagonal architecture):
`LLMProvider` (Bedrock now, Ollama as local fallback, direct APIs later),
`MarketDataSource` (fallback chain ending in yfinance), `NewsSource`,
`BrokerAdapter` (paper only; live adapters gated), `SchedulerPort`,
`DecisionProvider` (typed choice / score / noul judgments: TypeSafe Jev or the LLM),
`ForecastProvider` (quantile-path forecasts: the persistence baseline; the TimesFM sidecar adapter was removed 2026-12-05).
A single PostgreSQL instance stores the relational core, the event knowledge
graph (typed edge tables), embeddings (pgvector), and market bars. The audit
chain is `document → claim → event → prediction → signal → decision → order →
fill → lot`, append-only or field-immutable where it matters, so every trade can
be traced back to the evidence that motivated it. See `docs/architecture.md`.

Notes like "B52", "R86" or "P5" in the code and the documents are the maintainer's open items,
resolved items and build phases; that list is not published.

## License

Copyright 2026 Manank Valand. Licensed under the [Apache License 2.0](LICENSE). Files from others keep
their own licence, named next to them (the country outlines in `dashboard/src/assets/`).
