# Theme layer (2026-11-21)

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

**Who reads themes.** Live only (under retrodiction the table is the future): the swarm pack
(`## Active market themes`) and in strategy briefs. `sova themes [show|update]
[--all]` prints them with chain, outliers, watch list and history links.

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

**Not built yet.** An API endpoint and dashboard view (P5); a vector index on
`events.embedding` (queries are sequential scans, fine at 75k rows); a hit raising triage's
own selection or market relevance (see "Hooks" below).

## Watch-list matching: scoring a theme's foresight (2026-11-23)

Each analysis ends with "watch next" items. Since migration 0008 they are rows
(`theme_watch_items`: text, the analyst's `by_when`, `issued_at`, `expires_at`, embedding of the
text, the entity names and symbols the text names) and the events that later matched them are
rows too (`theme_watch_hits`: theme, item, event, similarity, when; unique per item and event).
Code only, no model call; one embedding request per analysis for the item texts.

- **Stored once** (`sync_watch_items`). Runs after every analysis and once per pass for every
  active theme; `attrs.watch_synced_at` makes a repeat a no-op. The first pass after the
  migration back-fills the live themes from `attrs.watch_next`. An item listed again - same text
  or embedding similarity >= 0.88 to a live item - is the same row with its original
  `issued_at`: re-listing neither multiplies an item nor moves its deadline. An item the next
  analysis drops gets `retired_at` and stays scoreable until it expires (the claim was made).
- **Matched** (`match_watch_items`, each pass before the map call, so a failed map does not cost
  it). An event can hit an item only if it was discovered after the item was issued and before
  it expired (`SOVA_THEMES_WATCH_DAYS`, 14), is triaged, embedded, not a collapsed duplicate, not
  injection-flagged and not a retrodiction fixture; the theme must be active. A hit needs
  similarity >= `SOVA_THEMES_WATCH_MIN_SIMILARITY` (0.50), or >=
  `..._MIN_SIMILARITY_OVERLAP` (0.42) when the event also names an entity or symbol the item
  names. At most 10 hits are stored per item. Under retrodiction (`as_of`) nothing is read or
  written.
- **Thresholds, measured** on the 20 live watch items x 2,005 triaged events of five days
  (2026-11-23, read-only): item-to-headline similarity is far lower than headline-to-headline.
  Median 0.07, 99th percentile 0.27, 99.9th 0.37, maximum 0.56. All 5 pairs at >= 0.50 were the
  development the item named ("Europe has already drained 11 % of its summer gas injections"
  for the gas-storage item, 0.56; "Russian missiles hit Poland: could NATO respond?" for the
  NATO item, 0.56). 0.42-0.50 held on-topic pairs next to loose ones. Those events predate the
  items, so this calibrates the scale, not the foresight; no item has a scored hit yet.
- **Shown.** `sova themes show`: each item with `[hit|open|miss]`, its window, up to three
  matching headlines, and `watch hit rate: 3/7 issued (43%); 1 missed, 3 still open; of closed
  items 75%`. The next analysis prompt carries the analyst's earlier items with the same status
  and the best matching headline (labelled untrusted), and the skill tells it to write items
  as the headline it expects and to read misses as evidence against the theme.
- **Boost** (`boost_watch_hits`). A hit event that triage queued for a swarm gets its queue
  priority x (1 + `SOVA_THEMES_WATCH_BOOST`, 0.15), capped at 1.0, once (`body.watch_boost`
  records the old value and the theme). It works by rewriting the unclaimed `event.triaged`
  message, which the theme step can do because it runs between triage and the swarm consumer;
  `triage.py` is not involved.

**How to judge it.** `rate` = hit / issued understates while items are open; `rate_resolved` =
hit / (hit + missed) is the number to read, and only after two to three weeks (the first
windows close 2026-12-06). A rate near 100 % with vague items means the items are too broad,
not that the analyst sees ahead: read the matched headlines. **Limits.** An event triage never
scored cannot be a hit (about 85 % of ingested events), so the rate is a floor. Items that
describe a price move or a data level ("credit spreads widen beyond ...") rarely match a
headline. Thresholds come from one day of data. A compound item ("CPI release; Fed commentary;
ECB language") embeds as a blend and matches each part weakly.

**Hooks left for files this change did not own.** (1) `triage.py`: a hit does not open a swarm
triage declined (importance < 0.6 or relevance < 0.5) and does not affect which events triage
reads; `themes.match_watch_items` returns the hits if triage should ever consult them.
(2) `execution/engine.py`: `ProposedTrade.prediction_id` exists and is optional; passing
`prediction_id=spec.prediction_id` in `make_proposal(...)` would replace the risk check's
lookup of the undecided signal (below) with the exact link.

## News-theme exposure limit (2026-11-23)

`risk/engine.py`, check `news_theme_exposure` (after `theme_exposure`, which keeps capping the
static sector-style tags at 30 %). For each ACTIVE theme, gross exposure across all strategies
and manual positions must stay <= `news_theme_exposure_pct` of capital, default **15**
(`risk_limits` key `news_theme_exposure_pct`, `{"pct": N}`; portfolio-specific wins over global,
like every other limit). Why 15: if everything tied to one theme moves 10 % against the book
together, the loss is 1.5 % of capital - half the 3 % daily-loss breaker - so one theme being
wrong cannot trip the breaker by itself.

A position counts toward a theme when its instrument is in the theme's `affected` list (latest
analysis) or it holds an open lot bought for a call whose prediction carries the theme's id
(`attrs.theme_id`). The second link is read off the audit chain prediction -> signal -> decision
-> order -> fill -> lot, and the order is on the instrument actually bought, so a proxy or an
inverse ETF `call_follower` bought for a theme call counts although the analysis never lists
it. Gross, not net: the long, the proxy and the inverse all lose when the reading is wrong.
Buy orders not yet filled (`new`, `submitted`, `partially_filled`) count at quantity x limit
price or latest close. Sells and closes always pass. Dormant themes do not count, nor does a
theme first seen after the evaluation time (a backtest in the past). An instrument in several
themes is checked against each; the verdict names the largest and lists those over the cap.
The proposal's own call is taken from `ProposedTrade.prediction_id` or, without it, from the
strategy's newest undecided buy signal on that instrument (the execution engine writes the
signal before asking for approval). A leg that cannot be valued fails the check closed.

**Limits.** A position with any theme-linked open lot counts whole (lots are not split). The
`affected` list is model output: a theme that lists SPY or QQQ makes every broad-market buy
count toward it. Swarm calls carry no theme id, so only the affected list ties them to a
theme. Today (2026-11-23, `paper-main`, capital 100,000, read-only
`RiskEngine.news_theme_exposures`): one open position, 16 pending orders; T-774142e6 (AI-capex
unwind / real yields) 2.0 % (pending IEF 1,000 + TLT 1,000), T-de37934f (Iran / natural gas)
1.0 % (pending TLT 1,000, affected and via a theme call), the other three themes 0 %.

## GDELT DOC 2.0 attention per theme (2026-11-23)

Until now only GDELT's raw 15-minute event files were read (`gdelt_source.py`, unchanged). The
DOC 2.0 API is a different service: full-text search over the news GDELT monitors, returning a
timeline. `ingestion/news/gdelt_doc.py` is the client, `intelligence/theme_attention.py` the
logic, table `theme_attention` one row per theme per pass.

- **Query.** `first (second OR third OR fourth)`: the analyst's `search_terms` (new analysis
  field, 2-4 names or phrases, most distinctive first), else the entities the theme's events
  name most. Terms are reduced to letters, digits and a few joiners before they reach the query
  (no quotes, brackets or operators from model or news text), 3-40 characters, futures symbols
  dropped, multi-word terms quoted.
- **Calls.** `mode=timelinevol` then `mode=timelinetone`, `timespan`
  `SOVA_THEMES_ATTENTION_TIMESPAN` (7d), at most `SOVA_THEMES_ATTENTION_MAX_THEMES` (10) themes,
  serialised process-wide with 6 s between the end of one call and the start of the next
  (GDELT's limit is one per 5 s), in-process budget 10/minute and 400/day. The calls run before
  the theme transaction opens, with no session open (lessons/0013). A theme read less than 4 h
  ago is skipped.
- **Reading.** Volume is the percentage of all coverage GDELT monitored in a time step that
  matched; tone is the average GDELT tone of the matching coverage (about -10 .. +10). Stored:
  mean of the last 24 h of the series, mean of everything before it, ratio; tone the same way,
  weighted by volume so empty hours do not pull it to zero, and the difference; the series
  window, point counts, the query and terms. Shown as `coverage 2.3x its 7-day average, tone
  1.4 lower (-3.2 vs -1.8)` in `sova themes show` and as one line in the analysis prompt under
  a heading that says it is untrusted context and informs the stage only.
- **Failure is soft.** HTTP 429, the plain-text "Please limit requests ..." body, any non-JSON
  body, a timeout: recorded in the job output under `attention`, nothing stored, the theme pass
  continues. Two failures in a row end the step for that pass.

**Live probe, 2026-11-23 08:40-09:20 UTC: the API never answered with data.** 17 requests
(queries `Hormuz`, `(Nvidia OR "SEC probe")`, ...; gaps of 7 s, 45 s and one after 4 minutes of
silence; the project User-Agent and curl's own; this host and one request from a second
network) all returned HTTP 429 after about 10 s with a 444-byte plain-text body beginning
"Please limit requests to one every 5 seconds or contact ...". That body is the test fixture
`gdelt_doc_throttled.txt`. So the throttle was not caused by our request rate; whether it is
per address (a shared corporate egress) or service-wide was not established. **Not verified
live, taken from GDELT's documentation:** the JSON shape (`query_details.date_resolution`,
`timeline[0].series`, `timeline[0].data[].date` as `YYYYMMDDTHHMMSSZ` and `.value`), the units
above, and the reach of the search (a rolling window of about three months for `timespan`;
`startdatetime`/`enddatetime` reach back to 2017). The two JSON fixtures are built to that
shape with made-up numbers. The first successful pass must be read against this section; if
the shape differs the parser returns no points and the row says `empty`, it does not crash.

**How to judge it (owner's keep-or-drop decision).** (1) Does it answer at all from where the
worker runs: `sova themes attention`, then the `attention` block of the `themes.job` run. If a
week of passes stores nothing, drop it (`SOVA_THEMES_ATTENTION_ENABLED=0`). (2) If it answers:
over three to four weeks, does a coverage ratio above about 2 precede or only accompany the
theme's price moves, and does falling coverage precede a theme going dormant?

**What tone exists without GDELT (live DB, 2026-11-23).** RSS items carry none. Triage stores
`importance`, `market_relevance`, `horizon`, `affected_symbols`, `affected_entities`, `why`,
`model` (and `prescore`): no sentiment and no direction field on any of 10,603 triaged events.
The stored tone that does exist is unused by triage, themes and the swarm: the GDELT event
files' `raw.tone` on every GDELT document (27,011 rows, average -2.62), and Massive's
per-ticker `raw.insights[].sentiment` label with a reason on all 7,770 Massive news rows of
the last 30 days. Marketaux rows have a `sentiment` key that is null on all 337.

**What keeps themes and calls from multiplying** (review of 2026-11-21: a scripted run produced
ten identical open calls in four passes before these rules). A storyline with at least half
its events already in a theme is marked `already in T-…` and stays there — a draft without a
ref made of such storylines updates that theme instead of creating a second one; a `theme_ref`
that names no tracked theme is rejected, never turned into a new theme; a theme is analysed
once per pass however many drafts touched it; the analyst is shown its open calls on the
theme and code refuses a call on an (instrument, direction) it already has open, with at most
`SOVA_THEMES_MAX_CALLS` open per theme. Events triage flagged as carrying instructions are
never candidates. Out-of-range numbers and unknown stage labels are clamped, not rejected.
Theme calls are followed on paper by `call_follower`; other strategies ignore them, and a
strategy brief shows themes once (as themes), not again as predictions.

**Known limits.** Only the top 45 storylines by summed importance reach the map; the run output
reports `storylines_total` and `events_not_shown`. Events arrive in the theme layer only after
triage scored them ≥ 0.4, so a story triage under-scores is invisible here too. Theme titles,
readings and watch lists are model text derived from untrusted news and are shown to later
prompts labelled as such.


## Addendum 2026-11-23 (after the fresh-context review)

- **The affected list does not count toward the cap by default.** `risk_limits` key
  `news_theme_count_affected` (`{"pct": 0}` default, `{"pct": 1}` to switch on). The five live
  themes list broad instruments (SOXX, QQQ, EEM, IWM, TLT, IEF, BTC-USD ...), symbol matching
  ignores direction, and the whole position counts, so counting the list would cap unrelated
  strategies' buys. By default only money put on a theme's own calls — and the proxies or
  inverse ETFs `call_follower` buys for them — counts toward `news_theme_exposure_pct` (15).
  `news_theme_exposures` still reports the affected-list exposure. Swarm calls carry no theme
  id yet, so the cap is narrow until they do; revisit once the book is fuller.
- The execution engine passes the proposal's `prediction_id`, so a buy is attributed to the
  theme of its own call, never to an earlier undecided signal.
- GDELT attention: one process-wide request budget (400 a day), 15 s timeout, and a 180 s
  wall-clock ceiling on the HTTP phase so the swarm never waits long behind it. From this host
  the API has answered only with its rate-limit message so far (the response shape was
  confirmed from another network); the step stores nothing and fails quietly until that lifts.
- Known and accepted: embedding calls for watch items run inside the themes transaction, like
  the model calls; a manual swarm run during a themes pass would skip just-boosted messages.

## Addendum 2026-12-05: why themes multiplied and why GDELT read nothing (lessons/0026)

- **Count.** 5 active themes on 2026-11-23, 37 on 2026-12-05. Cause: the map prompt listed at
  most 25 tracked themes, so the others could not be reused and were started again. Now 80.
  Not the cause: thin themes at birth (almost every small theme already had 3+ events over
  2+ days when created, so a stricter creation floor would have removed nothing).
- **Repeat guard.** A draft with no `theme_ref` whose events' centroid is within 0.65 cosine
  of an active theme's centroid joins that theme (`themes_merged` in the report). 0.65 is a
  first setting: the closest live pair was 0.67 (labour market "deterioration" vs
  "resilience"), the 99th percentile of all pairs 0.55, the median 0.17. Watch
  `themes_merged` and `sova themes duplicates` and tune `SOVA_THEMES_MERGE_SIMILARITY`.
- **Direction is not a theme.** The map prompt now says contradicting news belongs in the
  tracked theme.
- **Small themes** (under 8 events) go dormant after 3 days without an event instead of 7.
  Dormant themes are still offered to the map and come back when their story does.
- **Existing look-alikes are not merged automatically.** `sova themes duplicates` lists
  them; `sova themes merge` is the owner's call (similar is not the same: chip export
  controls and the Nvidia governance story score 0.67 and are different causes).
- **GDELT.** The first 18 readings were `empty`, not throttled: queries were exact phrases.
  They are now keywords (acronyms first, then names, then the longest words of each term)
  and the analyst is asked for keywords. Readings moved to their own job: 8 largest themes,
  40 s between calls, six tries, three runs a day. This host's address is shared and is
  answered on only 1 call in 3 to 1 in 8, so a run is slow and may still miss themes; a host
  with its own address would not have this problem.
