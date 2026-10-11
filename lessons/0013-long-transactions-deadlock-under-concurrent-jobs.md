**A five-minute single transaction (triage over 150 events) deadlocked against a concurrent writer and the whole batch was lost — commit per batch and retry a job once after a deadlock.**

- Context: resuming after a three-week gap (2026-10-11), `sova triage --limit 150`
  ran while other CLIs (scoring, promotion, elicitation) wrote to the same database.
  Postgres reported `DeadlockDetected`; the run was recorded as failed and none of
  the 150 LLM-scored events were saved (~$0.35 of Bedrock calls wasted).
- Lesson: anything that holds row locks for minutes will eventually collide with
  another writer — in the worker, triage (:10/:40, up to 5 min) and embed (:20/:50,
  which also sets `events.triaged_at` on duplicates) overlap by design. Lock
  duration, not lock count, is what makes deadlocks likely.
