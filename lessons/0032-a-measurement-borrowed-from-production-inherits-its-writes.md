# 0032 — A measurement borrowed from production inherits its writes, and a bar must be checked against every kind of thing it judges

**What happened (2026-12-20, P5 M5, the weekly self-improvement review).** Three things found
while building the review, each invisible in the code that looked finished:

1. *The backtest harness is also promotion evidence.* A parameter proposal is measured by running
   the 1d harness for the value in force and the proposed one, on a window and its two halves:
   six runs. Every `run_backtest` writes a `backtests` row and a `backtest.*` audit row, and
   `sova paper promote` judges a strategy by its LATEST backtests row. Six evaluation rows a
   week would have become each strategy's promotion evidence, including runs of a value the
   owner never accepted. The evaluation now runs each harness call inside a savepoint that is
   rolled back and keeps only the figures.
2. *A dry run that relies on flags.* The first version passed `dry_run` down to every writer. That
   is a promise every future writer must keep. The dry run now executes inside a savepoint that
   is rolled back whatever the code inside wrote; only its own run row, flushed before the
   savepoint, survives (so the model call's cost is on the ledger). The test counts rows of
   every table the review can write.
3. *A bar written from one formula's inputs.* The allocation bar first required ten scored
   predictions, ten closed trades and twenty days of realized P&L. Measured on the live book,
   no code strategy could ever clear it: momentum and crypto register no predictions at all.
   Brier now counts only for a strategy that has scored calls. (On 2026-12-20 nothing clears the
   bar anyway: the most trades any strategy has is call_follower's 67, on 18 days of P&L.)

The fresh-context review then found three more of the same family (all fixed with tests):
moving an allocation base by the allocator's tilt counts the same evidence twice, because the
allocator applies its tilt on top of the base every month (base change now only when the
formula is at its ±3 cap, with the resulting effective target shown, and one accepted change
per 28 days); a trial counted every call ever made under a version, so a version rolled back
into force showed "25 scored since activation" with none made since (now from `promoted_at`);
and a rollback to an older reviewer draft skipped the content check that staging had made.

A second fresh-context review then broke the skill-edit check itself: protecting single lines
of a skill by pattern (lines that mention "untrusted", the JSON shape, fenced examples) let 48
drafted edits through on the live texts — the injection rule of one skill phrased without the
keyword, an output field's meaning flipped in a sentence beside it, the rule moved into a
"superseded" appendix or an HTML comment, a `</skill>` break, homoglyphs, invisible characters,
and an added line that would itself have been protected next week. The fix is structural: the
reviewer may edit only an explicit region the owner-curated seed file marks, everything outside
must be the seed file's bytes, and the region accepts plain calibration prose only. The same
review found the backtest verdict calling "0 trades vs 2" a better Sharpe, and halves of one
window described as a walk-forward.

Also: appending functions to `cli.py` below its `if __name__ == "__main__"` guard broke
`python -m sova.cli` (the MCP subprocess tests caught it; the `sova` entry point worked). In an
append-only file the guard has to move to the end.

**Rule.**
- Before reusing a production function to measure something, list every row it writes and who
  reads those rows. If any of them is evidence for a decision, run the measurement in a savepoint
  that is rolled back.
- "Writes nothing" is a structural property, not a flag: put the whole run inside a rolled-back
  savepoint and keep only what must survive, written outside it.
- An evidence bar is checked on the real population before it is trusted: for every kind of
  strategy it applies to, can it ever pass? A bar nothing can clear is a switch that is off.
- A proposal to change an input of a formula says what the formula then does with it; a
  measurement of "since X" filters on X, not on the version's id.
- To let a model edit owner text, give it a marked place to write and check everything else
  for byte equality with the owner's copy; do not try to recognise the dangerous lines.
- A comparison of two backtests first asks whether both traded and both are complete, then
  whether the difference is larger than its noise; only then does it name a winner.
