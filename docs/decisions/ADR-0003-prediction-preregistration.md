# ADR-0003: Predictions are pre-registered and immutable

**Status:** accepted (2026-08-15)

Every prediction is registered BEFORE its outcome exists, as a scoreable claim:
instrument/entity, direction, magnitude band, horizon window (`horizon_end` is
the estimated future time for retrospection), confidence, rationale, and
evidence links to events.

A database trigger (`finclaude_prediction_immutable`) rejects any UPDATE that
touches registration fields — including rationale and attribution
(agent/strategy/skill version), so reasoning can't be retroactively polished
and calibration can't be re-attributed; only outcome fields (status, outcome,
brier, scored_at) are mutable. `prediction_evidence`, `fills`, and `audit_log`
are append-only via triggers.
This is enforced in the database, not just the application, because the whole
value of the validation loop rests on scoring being ungameable.

Scoring (Phase 2): a retrospection job matures predictions past `horizon_end`,
scores hit/miss + Brier, and maintains per-agent/per-strategy calibration.
Fund allocation weights strategies by realized calibration, never by
self-reported confidence. Null baselines (buy-and-hold index, random direction)
are tracked so "the system works" means "beats the null".
