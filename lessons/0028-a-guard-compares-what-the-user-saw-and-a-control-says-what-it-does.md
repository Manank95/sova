# 0028 — A guard compares what the user saw, and a control's label must match what the code does

**What happened (2026-12-20, P5 M1).** Three findings from the fresh-context reviews of the
first dashboard controls, each invisible to the tests the builders had written.

1. *Stale-screen guard.* Changing a risk limit or allocation bounds sends `expected` (the value
   being replaced) so the server can refuse a change made from a stale screen. The dialog read
   `expected` from live query data, which refetches on window focus. With the dialog open, a
   refetch silently changed both the diff on screen and `expected`; the 409 could never fire and
   a submit would have reverted someone else's change.
2. *Pause.* The dialog said the engine skips a paused strategy. Pause only wrote the status;
   `fill_pending` has no status filter, so orders already queued (four buys on the live book)
   would still have filled at the next open.
3. *Flatten.* It cancelled queued buys only for symbols the strategy already held; a queued buy
   in a new symbol survived and the response did not mention it.

Also: the first risk-limit validation accepted values that switch a check off (a 100 % daily
loss breaker) or block all trading (a 0 % position cap), and a global limit set under a
portfolio row reported success while changing nothing.

**Rule.**
- An optimistic-concurrency value is captured when the form opens, never read at submit time.
  If the live value moves while the form is open, say so and require a reopen.
- Before writing a control's label or confirm text, read the code path to the end: what happens
  to queued orders, pending jobs and rows written by other processes. Test the state the label
  promises (after pause: no buy fills), not the field the handler sets.
- An action named for an outcome (flatten, pause) must act on everything that would undo that
  outcome, and its result lists what it could not touch.
- Validating the shape of a safety setting is not enough: bound it to values at which the check
  still works, and report the value actually in force after the write.
- Review each half with a reviewer that did not build it; both halves here passed their own tests.
