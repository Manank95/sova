# 0016 — Bedrock AccessDeniedException has two meanings

**Date:** 2026-11-01

**What happened.** After the owner attached the Haiku 5.5 ARNs to the `sova-worker` IAM policy and set
`SOVA_BEDROCK_MODEL_ID=us.anthropic.claude-haiku-5-5`, `sova check-llm` still failed with
`AccessDeniedException`. The IAM policy was correct. The message was the tell:
`anthropic.claude-haiku-5-5 is not available for this account ... contact AWS Sales` — an
**account-level entitlement** refusal. `list-foundation-models` and `list-inference-profiles` showed the
model and both profiles as ACTIVE, which is irrelevant: the catalogue is global, the entitlement is per account.

**Two shapes, two owners.**
- `User: arn:... is not authorized to perform: bedrock:InvokeModel ...` → IAM. Fix the policy. Never mask it.
- `<model> is not available for this account ... contact AWS Sales` → entitlement. No IAM/SCP/model-access
  change fixes it; the owner needs the first-time-use form, payment method, then AWS Support.

**What we changed.** `BedrockLLM` falls back to `bedrock_fallback_model_id` (Haiku 4.5) only on the
entitlement shape, remembers the refusal for `bedrock_fallback_cooldown_s` (hourly re-probe), reports
`raw["fallback_from"]`, and returns the model actually billed so cost rows stay honest. IAM denials still raise.

**Rule.** Read the AccessDenied *message*, not just the code, before touching IAM. Keep a working
fallback model configured so a new-model switch never takes the worker down.
