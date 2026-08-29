# Data model (31 tables)

Tenancy is built in from day one: portfolios belong to users; `portfolio_grants`
gives invited users scoped access (`view` / `trade` / `manage`). World knowledge
(events/entities/edges) is deliberately global — shared brain, not per-tenant.

## Tenancy
| table | purpose |
|---|---|
| users | owner + invited users |
| portfolios | paper/live mode, initial + reserved capital (agent-untouchable) |
| portfolio_grants | scoped multi-user access |

## Knowledge graph (the brain)
| table | purpose |
|---|---|
| sources | feeds/APIs with learned reliability score |
| documents | raw ingested items, content-hash deduped, kept for audit |
| events | canonicalized happenings; embedding, geo, importance, tags |
| claims | atomic statements tied to source documents |
| entities | companies/people/countries/commodities/… with canonical IDs |
| event_entities | who/what an event involves |
| edges | typed weighted links between events/entities/predictions (causes, affects, contradicts, …) |

## Predictions ledger (pre-registered; see ADR-0003)
| table | purpose |
|---|---|
| predictions | scoreable claims: direction, magnitude band, horizon window, confidence. Registration fields immutable via trigger; outcome fields (status, outcome, brier) mutable |
| prediction_evidence | events backing each prediction |

## Agents & skills
| table | purpose |
|---|---|
| agents | registry incl. run frequency in config |
| skills / skill_versions | versioned SOPs/prompts; staged→active promotion with evaluation evidence |
| agent_runs | every run: trigger, status, tokens, cost, output |
| agent_messages | DB-backed inter-agent bus |

## Trading (audit chain)
| table | purpose |
|---|---|
| instruments | symbols with structural constraints (e.g. leveraged ETF max holding) |
| bars | OHLCV market data |
| strategies | registry: family, markets, lifecycle status, is_custom |
| signals | strategy output, linked to prediction + skill version |
| decisions | approval point; NOT NULL reason; risk_checks recorded |
| orders | DB CHECK: paper mode only |
| fills | append-only (trigger) |
| lots | tax-lot tracking — future tax-strategist hook (wash_sale_flag, cost basis) |
| positions | current holdings |
| allocations | per-strategy capital split with history, user-reserved buckets, loss/profit limits |
| portfolio_snapshots | equity curve |
| risk_limits | deterministic risk engine config (global or per-portfolio) |
| backtests | evidence register: metrics + artifacts per strategy/skill version |

## Audit
| table | purpose |
|---|---|
| audit_log | append-only (trigger); actor_kind ∈ user/agent/system/risk_engine |

## Conventions
- String + CHECK constraints instead of PG enums (evolving taxonomies migrate cheaply).
- Embeddings are `vector(1024)` — fits Bedrock Titan v2 and Ollama mxbai-embed-large; changing dimension is a migration + re-embed (ADR-0002).
- UUIDs everywhere except high-volume append tables (bars, audit_log: bigserial).
