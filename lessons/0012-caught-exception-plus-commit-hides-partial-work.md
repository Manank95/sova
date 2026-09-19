**A caught exception followed by a normal commit silently persists partial work while the report says nothing happened — the first live embedding run reported `embedded=0`, yet ~1,400 vectors were committed.**

- Context: `sova embed` on 1,700 events hit one transient Bedrock
  `ModelErrorException` after ~5 minutes. `process_new_events` caught it,
  returned an error report (`embedded=0`), and `session_scope` committed the
  ORM attributes already assigned in the loop.
- Lesson: "report" and "state" diverged. Either roll back on failure or make
  the report reflect what was flushed; never let a summary be computed on a
  path that exits before counting. Also: one bad item must not cost a batch —
  per-item fallback plus a retry on transient provider errors turns a 5-minute
  loss into a logged skip.
- Apply: `embed_pending_events` flushes per batch, falls back item-by-item on a
  batch failure, appends to an `errors` sink and returns the true count;
  `BedrockLLM` retries `ModelErrorException`/throttling with backoff
  (`with_retry`). When a CLI reports zero work after a long run, check the DB
  before re-running — you may already be done.
