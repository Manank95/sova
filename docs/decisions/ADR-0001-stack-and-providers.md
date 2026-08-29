# ADR-0001: Stack and provider ports

**Status:** accepted (2026-08-15); amended 2026-08-24 — project renamed Sova,
Bedrock made the default LLM provider, no employer-specific tooling ever.

Python 3.12 + FastAPI + SQLAlchemy backend (the quant/backtesting ecosystem is
Python), React 19 + Vite + TypeScript + Tailwind v4 dashboard (pnpm), Docker
Compose packaging, uv for Python tooling. Everything is vanilla open tooling —
Sova must build and run on any machine with Docker, Python 3.12, and Node.

All environment-dependent concerns sit behind ports (`sova/providers/base.py`):

- **LLMProvider** — default: **AWS Bedrock** via the model-agnostic Converse
  API (personal AWS account, standard credential chain), so Claude, Nova,
  DeepSeek, etc. can be compared behind one adapter before committing to a
  direct provider API (Anthropic/OpenAI/z.ai/...). Ollama remains the $0 local
  fallback (Docker on this host, lessons/0001); `echo` is the deterministic
  test fake. Hybrid tiering stays the goal: cheap models for triage volume,
  frontier models for deep research, per agent via `agents.default_model`.
  Embeddings: Titan v2 (Bedrock) or mxbai-embed-large (Ollama), both 1024-dim.
- **MarketDataSource** — implementations land in Phase 1; yfinance is the
  universal last-resort fallback for every market during the paper phase
  (see docs/research/phase1-source-list.md).
- **BrokerAdapter** — paper only (sim now; Alpaca paper/Tradier sandbox in
  Phase 3). Real-money path later: DhanHQ (India/most assets), Binance
  (crypto), others per asset class — all behind the same port, hard-gated
  per ADR-0005.
- **SchedulerPort** — APScheduler now, EventBridge later.

Consequence: an AWS-managed deployment is an adapter swap, not a rewrite.
