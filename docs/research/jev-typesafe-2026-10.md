# Jev (TypeSafe.ai) — evaluation for Sova (2026-10-11)

Source: docs.typesafe.ai (introduction, quickstart, primitives/score). Owner's claim:
"decision model, 3 question types, 100x cheaper and faster than an LLM."

## What it is (verified from the docs)

- `POST https://api.typesafe.ai/v1/systemone`, `Authorization: Bearer <key>`; Python SDK
  `typesafe-sdk` (`client.system_one(...)`, env `TYPESAFE_API_KEY`, default model `jev-latest`).
- One request = one `state` (a string) + a dict of named questions, evaluated in parallel and
  in isolation; response carries `model` (e.g. `jev-1.13.0`), `answers`, `usage`
  (`input_tokens`, `output_tokens`).
- Three primitives, typed outputs, no free text:
  - **Choice**: `instructions` + `criteria` {label: description} → `choice`, `probabilities`, `confidence`.
  - **Score**: `instructions` + ordered `criteria` (2–10 described levels) → `score` (probability-weighted
    level, may fall between levels), `probabilities`, `confidence`, `legend`.
  - **Noul**: `instructions` → `noul` in [0, 1] (truth of a statement).
- Guidance that matters for us: one judgment per question; describe situations, not degrees;
  confidence describes the spread of the answer, **not** its correctness.
- **Not in the docs**: pricing, free tier, rate limits, latency numbers, state size limit,
  whether it is zero-shot or tuned. The "100x cheaper/faster" claim is therefore unverified
  here; it has to be measured with a key.

## Where it would fit (and where it would not)

| Sova step | Today | With Jev | Why it fits |
|---|---|---|---|
| Triage first pass (≈1,000 events/day) | Haiku, 15 events/call, ~$0.0024/event, writes rationale + symbols | Jev Score "market importance" on a 5-level described rubric + Choice `event_type` over our taxonomy + Noul "contains instructions aimed at the reader" (injection) → only events above a threshold go to Haiku for rationale/symbols | Atomic judgments on a short state; exactly the primitive shape; could cut Haiku triage volume 60–80% |
| Noise/duplicate detection | pgvector cosine (free) | no change | embeddings already free and good |
| DeepSeek-style monthly stock scoring | not built | Score per name on a described rubric (balance-sheet strength, catalyst quality, valuation vs peers) with the research pack as `state` | Scoring, not reasoning — Jev's sweet spot; cheap enough to score 500 names monthly |
| Risk engine, allocator | deterministic code | never | design §9: no model in the "No" |

## Verdict: ADOPT-TRIAL behind a port, calibration-gated

1. Add a `DecisionProvider` port (`decide(state, questions) -> answers`) with two
   implementations: `JevDecisionProvider` (SDK) and `LLMDecisionProvider` (Haiku structured
   output producing the same typed shape) so either can run the pre-filter.
2. Run a 2-week **shadow A/B** on triage: both providers score every event; the swarm keeps
   following Haiku's verdict; we log Jev's importance/type/injection answers next to Haiku's
   and compare (agreement rate, cost, latency, and — the real test — whether the events Jev
   would have promoted/demoted lead to better or worse Brier for the predictions that follow).
3. Promote Jev to the live pre-filter only if agreement on the ≥0.6 band is high and cost is
   lower; keep Haiku for rationale and affected symbols regardless.

Owner action needed: sign up, put `SOVA_TYPESAFE_API_KEY=` in `.env` (gitignored), and tell
me the plan limits/pricing shown in the dashboard. Nothing is built until the key exists;
news text sent to Jev is public data, but the state must never include owner portfolio data.
