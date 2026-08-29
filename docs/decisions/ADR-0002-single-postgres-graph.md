# ADR-0002: Single Postgres for the graph brain (vs Neo4j / dedicated vector DB)

**Status:** accepted (2026-08-15); expanded with full rationale + embedding dim
changed to 1024 (2026-08-24)

## Decision

One PostgreSQL 16 instance with pgvector holds everything: the relational
trading core, the event knowledge graph (`events`/`entities`/`predictions` as
nodes, a typed `edges` table), embeddings, and OHLCV bars.

## Why not Neo4j (or another graph database)?

**1. Our workload is mixed; a graph DB only serves one shape of it.** Sova is
four databases' worth of shapes at once: a transactional ledger (orders, fills,
lots — needs ACID and foreign keys), time series (bars, snapshots), vectors
(semantic search over events), and a graph (event linkage). Neo4j is excellent
at exactly one of those. Choosing it means running *two* databases, and every
cross-shape question — "show me trades caused by events linked to this
entity" — becomes an application-level join across systems.

**2. Atomicity across graph + ledger is non-negotiable for an audit-first
system.** Registering a prediction writes the prediction row, its evidence
links, and graph edges in ONE transaction — all-or-nothing. With Postgres
that's free. With Postgres+Neo4j it's a dual-write: if one write succeeds and
the other fails, the audit trail lies. Dual-write consistency bugs are among
the hardest to detect, and for us an inconsistent audit trail is a
falsified-validation risk, not an inconvenience.

**3. Graph databases win on deep, unbounded traversals — ours are shallow and
bounded.** Neo4j's advantage (index-free adjacency) matters when queries walk
5+ hops with high fan-out over billions of edges, or run whole-graph algorithms
(PageRank, community detection) in-database. Our event chains are 2–4 hops
("conflict → oil supply → India import cost → fuel prices"), explicitly typed,
and our scale is thousands-to-millions of rows. A recursive CTE over an indexed
`edges(src, dst, relation)` table answers those in milliseconds. The crossover
point where SQL recursion hurts is orders of magnitude beyond a personal
platform's data volume.

**4. Same logic for "vector DB".** pgvector gives exact + ANN (HNSW) indexes
inside Postgres. Dedicated vector stores (Qdrant, Pinecone, ...) earn their ops
cost at hundreds of millions of vectors or extreme QPS. We embed events and
entities — even years of aggressive ingestion stays in single-digit millions.

**5. Operations at $0.** One store = one backup/restore, one migration tool
(Alembic), one connection pool, one thing to secure. Neo4j Community is
JVM-heavy, single-instance, and lacks fine-grained access control (relevant for
the multi-user phase); Enterprise costs real money.

**6. The "brain" quality lives in the schema, not the engine.** What makes the
graph useful is semantics we control: typed relations (causes/amplifies/
contradicts...), edge weights, provenance (extracted vs inferred — mined from
Graphify), temporal validity (valid_from/valid_to), and evidence links. All of
that is columns. The storage engine underneath is interchangeable.

## Escape hatches (if we're ever wrong)

- Graph access is isolated in the service layer, not scattered SQL — a Neo4j
  read-replica projection could be synced later without moving the source of
  truth.
- Whole-graph algorithms (community detection over narratives) can run in
  Python (NetworkX/igraph/Leiden) on subgraphs pulled from Postgres — at our
  scale that is seconds, not hours.
- Triggers to reconsider: traversals routinely >5 hops, edges >100M rows, or
  graph-algorithm jobs that no longer fit in memory.

## Embeddings

Embedding columns are `vector(1024)`: Bedrock Titan Text Embeddings v2 (1024)
and Ollama `mxbai-embed-large` (1024) both fit, so cloud and local providers
share one schema. The dimension is a code constant (`models/_common.py`) —
changing embedding models to a different dimension is deliberately loud: an
Alembic migration plus a re-embed job.
