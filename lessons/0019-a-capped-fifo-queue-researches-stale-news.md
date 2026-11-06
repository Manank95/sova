**A capped FIFO work queue fed faster than it drains researches the oldest item, not the most important one — on 2026-11-04 the swarm studied Nov 2 earnings-call transcripts while the midterm sweep sat in the backlog.**

- Context: triage queues every event scoring ≥ 0.6 for a research swarm (9–16 a day); the
  consumer runs 3 passes × 2 swarms = 6 a day and took messages `ORDER BY created_at`. By
  2026-11-06 the backlog was 37 items and 2.5 days stale: "Stocks Slide With Dollar as
  Count Favors Democrats" (0.65, queued 02:05 UTC Nov 4) and "Stocks in Volatile Trading as
  Democrats Take Congress" (0.65, 11:05) were never researched, and no strategy saw a call.
  Triage also scored the sweep 0.55–0.65 — the "notable but bounded" band — because the
  importance scale had no anchor for a national election outcome.
- Lesson: when inflow exceeds the cap, FIFO is the worst ordering for a research queue:
  the budget goes to whatever was newest *two days ago*. A queue with a cap needs a
  priority and an expiry, or the cap is really a random sample of old news. And an
  importance rubric is only as good as its anchors: an outcome class the rubric does not
  name lands wherever the model's prior puts it.
- Apply: `take_messages(..., prioritize=True)` orders by `body.importance` then age;
  `expire_messages` retires anything queued longer than `SOVA_SWARM_MAX_AGE_H` (36) with
  `body.expired_at`, reported as `expired` in the consumer's run output. The triage skill
  names election/coalition outcomes at 0.7–0.85 and previews/polls at 0.3–0.45; the macro
  playbook has §9 for political outcomes. For anything the queue still misses, the owner
  runs `sova macro-event run --event "..."` (docs/strategies/macro-event.md). When adding
  any capped consumer: decide the order and the staleness rule on day one.
