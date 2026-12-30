**A job that re-reads a sliding window and writes immutable rows will write the same row every pass unless something stops it: the theme layer, as first built, produced ten identical open predictions in four scripted passes.**

- Context: 2026-11-21. The theme layer reads the last 72 hours of events three times a day
  and may register predictions, which a database trigger makes immutable. As written, the map
  step was not told which storylines already belonged to a theme, an invented or mis-cased
  `theme_ref` silently became a new theme, one theme named by two drafts was analysed twice,
  and nothing checked for an open call on the same instrument and direction. My own tests and
  the first live run (one pass) looked fine. A fresh-context reviewer ran four passes with a
  scripted model and counted the duplicates. The same review found the mirror image in a weekly
  screen (a prediction registered every week for a verdict that had not changed, so two open
  theses a name) and in the call follower (61 of 141 expressible calls were repeats of an open one).
- Lesson: one pass cannot show a repeat. For anything on a schedule that reads overlapping
  windows, the test that matters is "run it N times on the same input and count the outputs".
  And when the output cannot be edited or deleted, the guard belongs in code before the first
  live run, not in the prompt: a model asked "do not repeat yourself" will, eventually.
  Also: the author of a piece is the worst judge of it — the reviewer found this in the two
  pieces I wrote myself.
- Apply: `themes.storyline_owners` + `apply_map` (a storyline stays with its theme; an unknown
  ref starts nothing; a theme is analysed once per pass); `apply_analysis` refuses a call on an
  (instrument, direction) the analyst already has open and caps open calls per theme; the
  weekly screen carries an unchanged verdict forward without a new prediction; `call_follower` records
  a repeat as `duplicate_call`. New scheduled writers of predictions, orders or audit-visible
  rows get an idempotence test over repeated passes before they are deployed.
