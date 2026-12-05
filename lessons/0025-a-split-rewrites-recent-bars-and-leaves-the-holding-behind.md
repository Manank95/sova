# 0025 — A split rewrites the recent bars and leaves the holding behind

**What happened (2026-11-30 to 12-05).** TECHM.NS split 2-for-1 on 2026-11-30. The
`momentum_india` buy of 31 shares had filled correctly on 2026-11-25 at 1,801.20. From the
ex-date the vendor (yfinance) served every bar split-adjusted, so the daily 7-day refresh
rewrote the last week at about 900 while the older bars stayed at about 1,750. Three things
were then wrong at once:
- the holding was still 31 shares at 1,801.20 and was marked at about 914, a false loss of
  about 296 USD, and every equity snapshot from 2026-11-30 to 12-05 is low by that amount;
- the stored history had a 49 % one-day drop, so momentum signals on it were wrong;
- the strategy saw half its target weight and queued another 31 shares for the next open.
It first looked like a fill booked at twice the open; the fill was right and the bars under
it had been rewritten later. ITA, SOXX (3-for-1, 2026-11-05) and RWM (1-for-2, 2026-11-19) had
the same seam in their bars with no holding.

**Why it was not caught.** `sova bars-audit` (lessons/0020) lists such jumps but nobody runs
it, and nothing tied a split to the ledger. `auto_adjust=False` does not mean "unadjusted for
splits": Yahoo's raw prices are always split-adjusted, retroactively.

**Rule.**
- A vendor's price history changes after the fact. Whatever is stored from it (bars, lots,
  positions, orders awaiting the open) has to be moved to the new share basis together, once,
  with a record (`corporate_actions` + audit row). Fills are history and stay as booked.
- Detection must run where the damage starts: right after the daily bar refresh and before
  each open (`sova/execution/corporate_actions.py`), not as a command someone remembers.
- When a fill "looks wrong" against the bars, check whether the bars were rewritten after
  the fill (`bars.source`, split record) before suspecting the fill.

**Not covered.** Cash dividends, bonus issues the vendor does not list as a split, mergers and
symbol changes. Splits older than 45 days are not applied automatically. A reverse split leaves
fractional shares instead of cash in lieu. Equity snapshots already written are not restated.
