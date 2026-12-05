# 0026 — An empty answer is not a throttled one, and a list shorter than the set repeats it

**What happened (2026-11-24 to 12-05).** Two things in the theme layer were explained wrongly
for two weeks.

1. *GDELT readings.* Eighteen `theme_attention` rows, none with data. The hand-off notes said
   "this host is throttled". The rows said `status = empty`: GDELT had answered, with zero
   points. The queries were the theme analyst's `search_terms` quoted as exact phrases
   (`"US jobs miss November payrolls" (...)`), and no article contains such a phrase. A
   keyword query from the same host returned 74 points on the first try. The host IS also
   throttled (HTTP 429 on two calls in three to seven in eight, even 45 s apart), which is why the wrong
   explanation was believable.
2. *Theme count.* 5 active themes became 37 in twelve days. The map prompt listed the tracked
   themes with `.limit(25)`. Once there were more than 25, the model could not reuse the ones
   it was not shown and started them again under new titles.

**Rule.**
- Before blaming the network, read the stored status: `empty`, `throttled` and `error` are
  three different faults. Test the request by hand with the simplest input that should work.
- Text written by a model for people ("search terms") is not a query. Reduce it to what the
  target system matches (single keywords, two-word names) and check a live answer is non-empty.
- Any `LIMIT` on a list a model must choose from has to be larger than the set, or the code
  must say what was left out. A cap that is silently reached turns "reuse" into "create".

**What changed.** Queries are built from keywords; the readings run in their own job
(`themes.attention`, 40 s between calls, six tries); the map sees up to 80 themes; a
would-be new theme whose events sit within 0.65 cosine of a tracked theme joins it; themes
under 8 events go dormant after 3 quiet days; `sova themes duplicates` / `merge`.
