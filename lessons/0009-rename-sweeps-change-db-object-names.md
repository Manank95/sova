**A repo-wide rename sweep also rewrites migration files, so DB object names (trigger functions, constraints) change — new migrations must reference the swept names, and a CREATE OR REPLACE on the old name silently creates an orphan.**

- Context: Phase 2 migration 0003 extended `finclaude_prediction_immutable()`;
  the P0 rename had turned it into `sova_prediction_immutable()` in the DB, so
  the trigger kept running the old, narrower function and a test caught the
  new fields being mutable.
- Lesson: after any rename, `grep` the migration history AND query
  `pg_trigger`/`pg_proc` before touching triggers or constraints.
- Apply: migrations that replace functions must assert the function is bound
  to a trigger (or tests must prove the new rule bites, as ours now does).
