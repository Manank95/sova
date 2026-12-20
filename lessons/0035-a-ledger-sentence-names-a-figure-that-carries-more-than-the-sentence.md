# 0035 — A ledger sentence names a figure that carries more than the sentence meant

**What happened (2026-12-20, P5 M7).** Both halves passed their builders' own gates and the
fresh-context verifiers found no must-fix, but four of the should-fixes had one shape: a short
instruction was carried out to the letter and the thing it named did more than the instruction
knew.

1. *B72 said "read the effective target".* The effective target is base plus tilt, clamped,
   and then scaled to the budget. Used as the loss-limit denominator it moved with the reserve:
   the same loss read 18 % of the bucket at a 20k reserve and 37 % at 60k. What B72 meant was
   base plus tilt. The Desk, switched to the same figure, then disagreed with the strategy
   page, the allocation view and the weekly review's fact, which kept the base.
2. *"Keep the turn alive while a tool runs".* The heartbeat did, including after the owner
   pressed cancel: a wedged turn blocked the next message for up to 840 s instead of 150 s.
3. *"Search the audit log from the palette".* Every owner query scanned 36,740 rows.
4. *The screen described the server.* The dashboard wrote its own sentence for what a spent
   hard-stop budget does, from code that was deleted in the same milestone, and its own
   10-minute guess for a dead reply. Both were replaced by a field the server computes with
   the rule it enforces (`hard_stop_effect`, `alive`).

**Rules.**
- When a ledger row or plan line names a figure to use, write down what goes into that figure
  before using it, and test the case where each input moves alone.
- A change that keeps something alive needs the test for the way it is ended.
- A sentence on screen about server behaviour is sent by the server, from the function that
  enforces it, with a test per clause.
- A new reader of a number is checked against every other screen that prints it
  (lessons/0034's sibling rule, for figures).
