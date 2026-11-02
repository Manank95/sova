# 0017 — Swap a model only with a baseline in hand, and never pool across the swap

**Date:** 2026-11-02 (TimesFM sidecar 2.5 → 3.0)

**What happened.** The forecast sidecar's model changed under the same agent key (`forecast.timesfm`).
Three things made the swap safe and reviewable, and one would have quietly broken the evaluation:

1. The HTTP contract stayed byte-compatible (same request/response keys), so the backend provider,
   the forecast agent and the scorer needed no change. Only `"mean"` became null — tolerated.
2. The old model's output on identical inputs was captured first (`--dry-run` on SPY/QQQ) and kept
   next to the new one: SPY median +0.71% → +1.14%, P(up) 0.56 → 0.64. Without that baseline a
   change in behaviour would have been indistinguishable from a bug.
3. Every prediction row already carried `attrs.model`, so 2.5-origin and 3.0-origin rows are
   separable after the fact.
4. **The gap:** `sova forecast compare` and the gate pooled rows by agent, not by model. The first
   40-row verdict would have mixed 18 rows from 2.5 with 3.0 rows and judged neither. Fixed the same
   day with a `--model <prefix>` filter and a per-model row count that always prints.

Also: the compose/pin test hard-coded the version string (`timesfm[torch]==2.0.2`). That is right —
a model bump IS a test change — but it means a swap always touches tests; budget for it.

**Rules.**
- Before swapping a model behind an agent key: capture a dry-run baseline on fixed inputs, keep
  the contract identical or version it, record the model id on every output row.
- Evaluation and gates must be able to split by model id; a pooled verdict across a swap is not a
  verdict. Start the new model's evaluation clock from the swap date.
- Licence is part of the model id: TimesFM 3.0 weights are non-commercial / non-production
  (acceptable for this personal R&D project; must be replaced before any hosted, commercial or
  real-money use — recorded in the Dockerfile header, compose, operations and the ledger R27).
