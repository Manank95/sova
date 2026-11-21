# Theme layer (2026-11-21, ledger B56)

**Problem.** Research was one swarm per event. Nothing said that "gold's worst week", "Nasdaq in
correction" and "bitcoin under $60k" were one move, and nothing connected this week's move to
the statement or decision weeks earlier that caused it. That linking is the mission (find the
theme, its main cause, the outlier, and the next sector or instrument to move).

**What it is.** `sova/intelligence/themes.py`, tables `themes` and `theme_events` (migration
0007), agent `theme.analyst`, skill `agent.theme_analyst`. Runs in every `intelligence.pass`
after embeddings and triage, before the research swarms (`themes.job`).

1. **Storylines** — code only. Triaged, embedded, non-duplicate news events of the last
   `SOVA_THEMES_WINDOW_H` (72 h) with importance ≥ `SOVA_THEMES_MIN_IMPORTANCE` (0.4), filings
   excluded, clustered by cosine distance ≤ `SOVA_THEMES_STORYLINE_DISTANCE` (0.45) to a
   growing centroid. One storyline = one story across outlets and days. Measured pairs: same
   story 0.28–0.34; a new development on the same subject 0.43–0.63; unrelated ≥ 0.65.
2. **Theme map** — one model call. Input: the top 45 storylines, a cross-asset price table
   (last close, 1/5/20-session change) and the themes already tracked. Output: which storylines
   are symptoms of which cause, reusing an existing theme's ref for continuity (including a
   dormant theme coming back) or starting a new one. Embeddings cannot do this step: the three
   headlines above share no vocabulary.
3. **Theme analysis** — at most `SOVA_THEMES_MAX_ANALYSES` (3) model calls per pass, for themes
   never analysed, re-activated, or with ≥ 3 new events. Input: the theme's events, its previous
   reading, the price table and **history**. Output: causal chain, affected instruments,
   outliers, precedents, what to watch next, and ≤ `SOVA_THEMES_MAX_CALLS` (2) scored
   predictions under `theme.analyst` for the *next* move the theme implies.

**How the past is linked to the present** (`theme_history`). The first two lists are strictly
older than the theme's own window (three days before its first event); the third holds themes
first seen before this one:
- *nearest*: older events closest to the theme's centroid embedding (pgvector), importance ≥ 0.45;
- *actors*: high-importance events of the previous 180 days about the entities the theme's
  events name most — who said or decided what, before the move;
- *earlier themes* near this one, with their readings.
The analyst may cite a precedent only by an id from those lists; cited ones are stored as
`theme_events.role = 'antecedent'` with the lesson. And themes **persist**: with no new event
for `SOVA_THEMES_DORMANT_DAYS` (7) a theme goes dormant, never deleted; a later storyline that
continues it re-activates the same row with its history and its previous "watch next" list in
front of the analyst. That list is how a theme's foresight can be checked later.

**Cost.** ≤ 4 calls a pass (a reply that fails validation is retried once, so up to 8 in the
worst case), ≈ 6–10k input and ≈ 2k output tokens each (reply cap 4,000): ≈ $0.02–0.04 a call
at Haiku 4.5 prices, measured $0.26–0.45 a day at three passes; budget-guarded like every LLM
job. A failed map call fails the `themes.job` run (visible in `sova worker status`).

**First live run (2026-11-21, 126 candidate events → 45 storylines):** four themes — the Nvidia
accounting probe and AI-capex doubt (history: the 2026-11-12 leadership crisis and downgrades),
the trilateral-talks letdown (history: a 2026-10-11 Trump statement and the October oil
premium), Iran/Hormuz and natural gas, and the Anthropic IPO. Limits seen: it did not name the
rates/liquidity cause that ties the equity, gold and crypto falls together as its own theme,
and two themes both claim the Friday selloff. The map prompt starts from prices to push the
other way; judge after a few weeks of passes.

**Not built yet.** Matching new events against a theme's stored "watch next" items (scoring
foresight directly); theme-level exposure in the risk engine; an API endpoint and dashboard
view (P5); a vector index on `events.embedding` (queries are sequential scans, fine at 75k rows).

**Known limits.** Only the top 45 storylines by summed importance reach the map; the run output
reports `storylines_total` and `events_not_shown`. Events arrive in the theme layer only after
triage scored them ≥ 0.4, so a story triage under-scores is invisible here too. Theme titles,
readings and watch lists are model text derived from untrusted news and are shown to later
prompts labelled as such.

