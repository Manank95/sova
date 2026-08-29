# Sova

Personal intelligent trading platform: an OSINT-driven research engine feeding a
trading engine, with an auditable prediction-validation loop at its core.
Independent of any employer-specific tooling — plain Python, Node, Docker, Postgres.

**Execution is paper-trading and backtesting only.** Live trading is hard-gated in
code and requires explicit per-session owner approval (see `docs/decisions/ADR-0005`).

## Layout

```
backend/     Python 3.12 — FastAPI API, worker, domain models, providers, risk engine
dashboard/   React 19 + Vite + TypeScript + Tailwind (pnpm) — operating picture UI
docs/        Architecture, data model, ADRs, research reports
lessons/     Project memory: one lesson per file (see lessons/README.md)
compose.yaml Postgres(pgvector), API, worker, optional Ollama
```

## Quick start

```bash
cp .env.example .env
make db-up        # start Postgres 16 + pgvector (port 5433)
make migrate      # apply schema
make api          # FastAPI on :8000
make worker       # scheduler/agent worker
make dash         # dashboard dev server on :5173
make test         # backend test suite
```

Requirements: Docker, Python 3.12, uv, Node 22 (pnpm provisioned via corepack).

## Architecture in one paragraph

Everything environment-dependent sits behind a port (hexagonal architecture):
`LLMProvider` (Bedrock now, Ollama as local fallback, direct APIs later),
`MarketDataSource`,
`BrokerAdapter` (paper simulators; live adapters gated), `SchedulerPort`.
A single PostgreSQL instance stores the relational core, the event knowledge
graph (typed edge tables), embeddings (pgvector), and market bars. The audit
chain is `event → prediction → signal → decision → order → fill → lot`, all
append-only or field-immutable where it matters, so every trade can be traced
back to the evidence that motivated it. See `docs/architecture.md`.
