# 0030 — The model holds the tools, so the rules live in code, and every stop reason is an outcome

**What happened (2026-12-20, P5 M3, chat).** Two fresh-context reviews of the chat stack found
nothing the model could do on its own, and several things the code around it got wrong:

1. *A tool call from a truncated reply.* The Anthropic SDK's stream snapshot parses tool input
   permissively, so `{"limit": 3, "query": "abc` became `{"limit": 3}`. The adapter withheld tool
   calls only on `max_tokens` and `refusal`; `model_context_window_exceeded`, `pause_turn` and a
   missing stop reason let the partial call run.
2. *Text that says one thing and a payload that does another.* A proposal row's stored summary
   was shown in Review while accept executed its payload; an edited payload would have run a
   different strategy than the one shown.
3. *A limit per session, spent per user.* Five chats in parallel spent five times the monthly
   allowance because the lock was per conversation and a running turn had no usage row yet.
4. *A trusted tool that was not.* The report index was marked trusted, but its titles are the
   first heading of files that quote headlines; reading it and drafting an action in one turn was
   allowed.
5. *Model-written words inside our sentence.* A direction override in a theme title reversed
   "into" in the merge dialog title — on the one action that cannot be undone.
6. *A countdown that did not disable its button,* and a stop labelled "kept" that the server had
   not confirmed.

**Rule.**
- Every rule about what the model may do is enforced in code at the call site: tier, taint
  ("fetched text entered this turn"), one proposal per turn, confirmation in a later turn,
  per-user locks, budgets re-read between steps. The system prompt explains; it does not enforce.
- Run a tool call only when the provider says the model stopped to call a tool, parse its
  arguments strictly, and map every other stop reason to a visible outcome.
- Whatever the owner reads before confirming is derived from the payload that will run, at read
  time and at accept time; never from text stored beside it.
- Mark a tool's output untrusted unless every free-text field in it is written by our code or the
  owner. When in doubt, untrusted.
- Model or fetched text placed inside our own sentence is isolated (`<bdi>`, or stripped of
  direction controls) — build the sentence from our words and isolated parts.
- A state shown as text ("expired", "cancelled") must drive the control beside it from the same
  clock or flag, and claim only what the client knows.
