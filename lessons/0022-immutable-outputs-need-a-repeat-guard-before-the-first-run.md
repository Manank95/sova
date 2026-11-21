**A job that re-reads a sliding window and writes immutable rows will write the same row every pass unless something stops it: the theme layer, as first built, produced ten identical open predictions in four scripted passes.**

- Lesson: one pass cannot show a repeat. For anything on a schedule that reads overlapping
  windows, the test that matters is "run it N times on the same input and count the outputs".
  And when the output cannot be edited or deleted, the guard belongs in code before the first
  live run, not in the prompt: a model asked "do not repeat yourself" will, eventually.
  Also: the author of a piece is the worst judge of it — the reviewer found this in the two
  pieces I wrote myself.
