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
docs/        Plan, architecture, data model, ADRs, design, research reports, blockers ledger
lessons/     Project memory: one lesson per file (see lessons/README.md)
compose.yaml Postgres 16 + pgvector, API, worker, optional Ollama
```

## First-time setup

Requirements: Docker (compose v2), Python 3.12 via `uv`, Node 22 (pnpm via corepack),
an AWS profile on your **personal** account with Bedrock model access
(Claude Haiku 4.5 + Titan Embed v2) in `SOVA_AWS_REGION`.

```bash
cp .env.example .env     # fill in keys; blank keys just disable that source
make db-up               # Postgres 16 + pgvector on localhost:5433
make migrate             # apply schema (alembic)
make seed                # sources, instruments, entities, versioned skills
make check-sources       # probe every configured data/news source
make check-llm           # one tiny Bedrock chat + embedding call
```

`.env` lives at the repo root and is gitignored. `AWS_PROFILE` / `AWS_*` set there
are exported for boto3 at startup (lessons/0010). If `make check-llm` fails with an
expired token: `aws sso login --profile <your-profile>`.

## Running it

Two long-lived processes plus an optional UI. Everything else is ad-hoc.

| Command | What it does |
|---|---|
| `make worker` | Scheduler: news ingest every 15 min; triage :10/:40; embeddings :20/:50; swarm consumer hourly at :25 (≤3 swarms); US bars 21:15 UTC, India bars 10:15 UTC, crypto/forex every 4 h; scoring daily 23:00 UTC |
| `make api` | FastAPI on :8000 (`/health`, `/api/v0/summary`, `/events/recent`, `/predictions`, `/calibration`, `/calendar`) |
| `make dash` | Dashboard dev server on :5173 |
| `make up` / `make down` | Same stack via Docker Compose |

If the worker is running, nothing needs to be triggered by hand: predictions are
scored automatically once their horizon ends and the daily bar exists (a 60 h grace
period protects against weekends and late bars). Without the worker, run the
ad-hoc commands below yourself — `sova score` backfills missing bars on demand.

Run the worker detached, e.g. `nohup make worker > worker.log 2>&1 &` or in tmux,
or `docker compose up -d worker`.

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
| `sova check-sources` / `sova check-llm` / `sova bars` / `sova seed` | Diagnostics and data loading | free |

Costs assume Claude Haiku 4.5 on Bedrock ($1 / $5 per M tokens; cache reads $0.10).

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
the worker caps a tick at 3.

## Tests and lint

```bash
make test        # backend suite (SOVA_REQUIRE_DB=1 uses the live dev Postgres)
make lint        # ruff
```

Tests run inside rolled-back transactions and are written to survive a dirty dev
database (lessons/0008).

## Architecture in one paragraph

Everything environment-dependent sits behind a port (hexagonal architecture):
`LLMProvider` (Bedrock now, Ollama as local fallback, direct APIs later),
`MarketDataSource` (fallback chain ending in yfinance), `NewsSource`,
`BrokerAdapter` (paper only; live adapters gated), `SchedulerPort`.
A single PostgreSQL instance stores the relational core, the event knowledge
graph (typed edge tables), embeddings (pgvector), and market bars. The audit
chain is `document → claim → event → prediction → signal → decision → order →
fill → lot`, append-only or field-immutable where it matters, so every trade can
be traced back to the evidence that motivated it. See `docs/architecture.md`,
`docs/project-plan.md` (phases and status) and `docs/blockers-and-open-items.md`.
