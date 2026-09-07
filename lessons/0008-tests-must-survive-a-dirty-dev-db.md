**Integration tests run inside a rolled-back transaction but still SEE committed rows — never assert absolute counts or `scalar_one()` on shared tables; scope queries by a per-test nonce or source id.**

- Context: after live ingestion filled the dev DB, tests asserting "3 documents
  exist" and `scalar_one()` on `energy.supply` events started failing.
- Lesson: the dev DB is a living dataset by design (live probes, seeds);
  tests must be state-independent, not run against an empty DB.
- Apply: unique nonces in fixture titles/URLs, filter by the test's own
  source_id, compare before/after deltas instead of absolutes.
