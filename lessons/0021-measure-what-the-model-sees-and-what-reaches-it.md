**A pipeline can be green end to end and still feed the model the wrong things: on 2026-11-16 every job succeeded while triage read 15 % of the news chosen by arrival time, the swarm had no prices, the queue order was a tie at 0.65, and one strategy had never filled an order.**

- Context: the pre-P5 review (2026-11-16, fixed 2026-11-21). `sova doctor` 0 FAIL, 712
  tests green. Measured against the database instead:
  - Ingestion was 2,000–4,300 events a day (the runbook said 400–800); triage scored the
    newest ~550. GDELT and EDGAR took 59 % of the calls for 7 of 159 high-importance events.
  - The swarm pack had a clock but no closes. Roles wrote "Brent $75.40" at a stored close of
    $98 and "gold $2,035" at $4,075, and `priced_in_check` had nothing to check: nine "Brent
    up" calls while Brent fell 117 → 92. 141 scored swarm predictions: 28 % hits, Brier 0.246.
  - Importance bunched at 0.60–0.70, so "highest importance first" was arbitrary. The
    2026-11-12 Nvidia CEO resignation (0.65) lost its slot to a diplomat's remark (0.65);
    the same Nebius story was researched twice, the same Iran story daily.
  - `paper.fill` ran only at 14:35 UTC, when NSE is closed: `momentum_india` was promoted on
    2026-10-11 and filled 0 of 9 orders; eight sat deferred for 16 days.
- Lesson: job success measures the plumbing. For each stage ask three questions with a query,
  not a status line: what share of the input did it see and how was that share chosen; what
  facts was the model given, and which did it have to invent; did the output reach the next
  consumer (a filled order, a researched event). A selection rule nobody chose (newest
  first, FIFO, a tie) is still a selection rule. And check a ranking before trusting it:
  ranked by the decision model's importance alone, GDELT's coded "Russia fought Ukraine" rows
  took 58 of 150 triage slots; importance × market-relevance left 11.
- Apply:
  - Triage selection: `prescore` step (Jev, ~$0.00005/event) scores fresh untriaged events;
    `triage.select_untriaged` takes the top `SOVA_TRIAGE_LIMIT` by importance × relevance
    within `SOVA_TRIAGE_WINDOW_H`, skipping those under `SOVA_TRIAGE_MIN_PRESCORE`. On
    8,583 paired events the top 10 % held 158 of triage's 184 high-importance events.
  - Swarm pack: `intelligence/market_context.py` adds stored closes with 1/5/20-session
    changes and the swarm's own calls of the last week with outcomes; the chain and
    synthesizer tasks forbid price levels from memory.
  - Queue: priority = importance × market relevance (+5 % per extra source); a swarm needs
    relevance ≥ 0.5; an event within cosine 0.35 of one researched in the last 24 h is
    skipped. Triage skill v3 names index-heavyweight crises and index moves at 0.7–0.85
    and wraps/explainers at 0.0–0.25.
  - Orders: a fill slot per market (since 2026-11-22 right after each market's daily bars:
    `paper.fill.nse` 10:19 and `paper.fill.us` 21:20 UTC, filling at that session's open);
    deferred orders older than
    `SOVA_PAPER_ORDER_MAX_AGE_DAYS` (5) are cancelled with an audit row.
  - Any new market needs its own fill slot (after its bars job); any new LLM stage needs a
    line in the review that says what share of its input it reads and what it is not shown.
