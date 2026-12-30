# 0023 — An output cap below a compliant reply doubles the output

**What happened (2026-11-23).** The owner said a weekly report had grown too large and
suggested lowering the output tokens. Measuring first showed the opposite problem: the
per-assessment cap (1,000 tokens) was *below* what a reply that obeys every limit
in the skill needs (about 1,250 tokens for a buy). 12 of 15 calls were cut off and retried, so
the run spent 22,223 output tokens, roughly double. The skill also contradicted its own budget
(method steps asked for every check as evidence against a two-item limit for a reject; the one
worked example broke the limit it was meant to illustrate), so 14 of 15 replies overran.
The report's size itself came from rendering (three views of the same numbers, ids and
inference lists in every block).

**Rules.**
1. Before changing a token limit, compute the size of a reply that follows the instructions
   exactly, field by field, and set the cap above it with headroom. A cap that truncates costs
   a retry, not a saving.
2. A word budget in a skill must be consistent with the method steps and the worked examples
   in the same file; include an example of the short case (a reject), not only the long one.
3. "The report is too long" is a rendering question first: measure bytes per section before
   touching the model.
4. Keep the full text in the stored run and clip only in the compact view, so shortening a
   report can never lose evidence or change a verdict.

**A second, unrelated measurement from the same day:** GDELT's DOC API answered every request
from this host with its rate-limit message regardless of our pacing, while the same query from
another network returned data. A throttle can be about the shared address, not about us —
record the real response shape from wherever it can be fetched and make the feature fail
quietly rather than conclude the API is dead.
