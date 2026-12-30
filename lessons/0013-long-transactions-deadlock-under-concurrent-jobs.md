**A five-minute single transaction (triage over 150 events) deadlocked against a concurrent writer and the whole batch was lost — commit per batch and retry a job once after a deadlock.**

- Context: resuming after a three-week gap (2026-10-11), `sova triage --limit 150`
  ran while other CLIs (scoring, promotion, elicitation) wrote to the same database.
  Postgres reported `DeadlockDetected`; the run was recorded as failed and none of
  the 150 LLM-scored events were saved (~$0.35 of Bedrock calls wasted).
- Lesson: anything that holds row locks for minutes will eventually collide with
  another writer — in the worker, triage (:10/:40, up to 5 min) and embed (:20/:50,
  which also sets `events.triaged_at` on duplicates) overlap by design. Lock
  duration, not lock count, is what makes deadlocks likely.
- Apply: `triage_pending(commit_each_batch=True)` commits every 15-event batch;
  `_record_run` rolls back and retries a job once (3 s pause) when `is_deadlock(exc)`.
  Keep new long-running jobs in the same shape: small transactions, idempotent
  batches, retry-once on deadlock. Do not run two LLM batch jobs on the same table
  in one transaction each. Applied again 2026-10-11 to the strategies' own jobs: a
  weekly screen commits its fundamentals cache every 50 symbols before the LLM phase, a daily
  job commits the 1d bar refresh before the research and the model call, and one job moved to
  11:40 so it never overlaps the 11:25 swarm pass.
