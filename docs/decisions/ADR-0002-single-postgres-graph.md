# ADR-0002: Single Postgres for relational + graph + vectors + bars

**Status:** accepted (2026-08-15)

One PostgreSQL 16 instance with pgvector holds the relational core, the event
knowledge graph (`events`/`entities`/`edges` typed-edge tables), embeddings,
and OHLCV bars.

Why not a graph DB (Neo4j) now: at our scale, recursive CTEs over an indexed
edges table answer every traversal we need; one store means one backup, one
migration system, transactional writes across graph + trading tables, and zero
extra operational load on a $0 budget. The graph access pattern is isolated in
the service layer, so a dedicated graph DB can slot in later if traversal
depth/perf ever demands it.

Embeddings are `vector(768)` matching `nomic-embed-text` (Ollama). Changing
embedding models = Alembic migration + re-embed job; the dimension is a code
constant (`models/_common.py`), not runtime config, to make that explicit.

Graph conventions adopted from research (docs/research/ai-agents.md): edges
carry provenance in `evidence` (extracted vs inferred) so calibration can
discount inferred links.
