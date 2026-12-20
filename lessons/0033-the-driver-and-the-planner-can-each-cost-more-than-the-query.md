# 0033 — The driver and the planner can each cost more than the query

**What happened (2026-12-20, P5 M6, the graph explorer).** A two-hop walk from "United States"
(15,212 events name it) took 620 ms against a 300 ms target. The SQL was not the main cost, and
where it was, the fix was not an index alone.

1. *Expanded `IN` lists.* `column.in_(ids)` with a few thousand UUIDs is one bound parameter per
   value. psycopg spent ~100 ms splitting those statements, more than Postgres spent running them.
2. *ORM rows for structure.* Loading ~3,000 `Edge` objects (with rationale text) to rank them,
   when 1,200 are kept, cost ~150 ms of row conversion.
3. *The planner's average entity.* Ranking an entity's events and keeping the top 12 joined and
   sorted all 15k mentions. A partial index in rank order lets Postgres walk events in order and
   stop at the cap (169 ms → 15 ms for ten such entities), but only when the planner knows the
   entity is a hub: with the ids in `unnest(:array)` it plans for the average entity (1,235
   mentions) and joins everything again. One query per busy entity, its id written into the SQL
   (`literal_execute`), gets the walk.
4. *Bound constants break a partial index.* `coalesce(importance, :p)` and `attrs ? :key` match
   the index `coalesce(importance, 0.25)` / `WHERE NOT (attrs ? 'duplicate_of')` only in a custom
   plan. psycopg prepares a statement after five runs, and a generic plan would quietly stop using
   the index. The expressions are SQL text (`graph.EVENT_RANK`, `NOT_COPY`).

Also: sigma 4 measures node sizes in layout units by default (`itemSizesReference:
"positions"`), so pixel sizes drew 50-pixel blobs until it was set to `"screen"`.

**Rule.**
- Profile the whole request before adding an index: driver time and row conversion show up as
  Python time, not in `EXPLAIN`.
- Pass id lists as one array parameter (`col = ANY(:ids)` with an `ARRAY` type), never `IN` with
  thousands of parameters.
- Read columns, not ORM objects, for anything ranked and mostly thrown away; read the text only
  for what is kept.
- When one value of a filter is much more common than the rest (a hub), give the planner that
  value: a query per hub with the value inline, and assert the plan in a test.
- An expression that must match an index is written as SQL text, not bound, and a test reads the
  plan (`EXPLAIN`, not a stopwatch).
- A figure about what was left out ("links not read") is computed with the read's own filters
  (delay, folded copies, dates). Counting the unfiltered rows to save a join leaked rows a delayed
  viewer must not know of (the review's must-fix): make the cheap count exact instead (raw count
  minus the few excluded rows, found from their side), and test it against an uncapped read.
