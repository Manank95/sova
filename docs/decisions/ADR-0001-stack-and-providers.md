# ADR-0001: Stack and provider ports

**Status:** accepted (2026-08-15)

Python 3.12 + FastAPI + SQLAlchemy backend (the quant/backtesting ecosystem is
Python), React 19 + Vite + TypeScript + Tailwind v4 dashboard (pnpm), Docker
Compose packaging, uv for Python tooling.

All environment-dependent concerns sit behind ports (`finclaude/providers/base.py`):
- **LLMProvider** — Ollama (local, $0) now; Bedrock and Anthropic adapters planned.
  Hybrid tiering: cheap local models for triage volume, frontier models for deep
  research, chosen per agent via `agents.default_model`.
- **MarketDataSource** — implementations land in Phase 1 (see docs/research/).
- **BrokerAdapter** — paper only (sim now; Alpaca paper/Tradier sandbox in Phase 3).
- **SchedulerPort** — APScheduler now, EventBridge later.

Consequence: an AWS-managed deployment is an adapter swap, not a rewrite.
