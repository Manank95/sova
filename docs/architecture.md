# Architecture

## Shape

```
                 ┌───────────────────────────────────────────────┐
                 │                 dashboard/ (React 19)         │
                 └───────────────────────┬───────────────────────┘
                                         │ HTTP
                 ┌───────────────────────▼───────────────────────┐
                 │              backend API (FastAPI)            │
                 ├───────────────────────────────────────────────┤
                 │  services: audit • (P1 ingestion) • (P2 research)
                 │  risk engine (deterministic, no LLM)          │
                 ├───────────────  ports  ───────────────────────┤
                 │ LLMProvider │ MarketDataSource │ BrokerAdapter │ SchedulerPort
                 │  ollama/echo│   (Phase 1)      │ sim (paper)   │ APScheduler
                 └───────┬───────────────────────────────────────┘
                         │ SQLAlchemy
                 ┌───────▼───────────────────────────────────────┐
                 │  PostgreSQL 16 + pgvector — single store for: │
                 │  relational core • event graph (typed edges)  │
                 │  embeddings • bars • append-only audit        │
                 └───────────────────────────────────────────────┘
```

The worker process (`finclaude.worker.main`) runs scheduled jobs (agents at
their configured frequencies). Agents communicate over the `agent_messages`
table (DB-backed bus, `FOR UPDATE SKIP LOCKED` polling) and share the event
graph as common memory.

## The audit chain

Every position is traceable end to end:

```
document → claim → event ─(evidence)→ prediction → signal → decision → order → fill → lot/position
```

- `predictions` registration fields are immutable (DB trigger) — scoring can't be gamed.
- `fills` and `audit_log` are append-only (DB triggers).
- `orders.mode` has a DB CHECK allowing only `'paper'` until the live gate (ADR-0005) opens.
- Every `decisions.reason` is NOT NULL — no portfolio change without a recorded why.
- `risk_checks` on the decision records exactly what the deterministic risk engine evaluated.

## Validation loop (Phase 2+)

Predictions carry `horizon_end` (the estimated future time). A retrospection
job matures and scores them (hit/miss, Brier), building per-agent/per-strategy
calibration. Allocation weighting uses realized calibration, never
self-reported confidence. A retrodiction harness replays historical episodes
with time-cutoff data as a regression suite for the intelligence layer.

## Deployment posture

Portable containers (compose.yaml) on any Docker host. AWS-managed deployment
later = swap adapters (EventBridge for SchedulerPort, Bedrock for LLMProvider,
ECS for compose), never rewrite the core (ADR-0004).
