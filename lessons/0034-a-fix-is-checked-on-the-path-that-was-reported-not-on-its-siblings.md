# 0034 — A fix is checked on the path that was reported, not on its siblings

**What happened (2026-12-20, re-review of P5 M3 fixes through M6).** That work was built,
reviewed and fixed while the session ran on another model, then only spot-checked. Seven
fresh-context reviewers on the current model, one per area, found 5 must-fixes, one wrong
legend and about 40 should-fixes in code whose gates were green (1,472 backend tests, 330
dashboard tests) and whose earlier reviews had each been "all fixed".

1. *The fix covered the reported path only.* M6's first review said "links not read" counted
   rows a viewer may not know of. The fix and its live-book test covered mentions; stored edges,
   the sibling query, kept the bug (530 shown, 381 possible).
2. *One endpoint forgot a rule its neighbours kept.* The graph, the theme page and
   `/themes/{id}/events` all require `news` for event titles; `/map/links`, written later, gave
   event ids and rationales to `themes` alone.
3. *A rule stated in prose was implemented narrower.* "Every realized input measured" left out
   drawdown; "base moves by the excess only" rounded the sum, not the move, so an off-grid base
   flipped the direction; "no evidence twice" held for one accept, not for the next cool-down.
4. *Copy described a mechanism nobody re-read.* The target dialog (M1) said the allocator's tilt
   is dropped until its next review. The bucket is sized from base plus the live tilt on every
   run. The M5 card repeated the opposite claim, a reviewer "fixed" the card to match the wrong
   dialog, and only reading `risk/allocation.py` settled it.
5. *A word list is not a boundary.* The reviewer-region filter refused 48 known attacks and
   passed setext headings and synonyms. Adding words also refused honest notes ("only",
   "above"), which had to be taken out again.
6. *An unbounded regex in front of every lock.* The redaction pattern ran before the session
   check and was cubic: 2,000 characters, 10 s, with the GIL held.

**Rules.**
- When a review finding is fixed, list the sibling code paths (other queries in the same
  function, other endpoints over the same rows, other kinds of the same proposal) and extend the
  test to each. "Fixed with a test" means the class, not the instance.
- A new endpoint over rows another endpoint already serves copies that endpoint's section
  requirement; the verifier compares them side by side.
- A rule in the plan gets a test at its edges written from the sentence, not from the code:
  off-grid values, missing inputs, the second time round.
- On-screen copy that explains a mechanism is checked against the function that implements it,
  and the test names that function.
- Filters over free text are defence in depth; say which control is the boundary (here the
  owner reading the diff) and keep honest inputs in the test set so tightening cannot break them.
- Any regex over user input is bounded and timed on adversarial input at the maximum length.
- Work coordinated on one model and resumed on another gets a full fresh-context review, not a
  spot check: both the builder's and the verifier's blind spots travel together.
