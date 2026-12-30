# Strategy intake (owner pause points)

Texts you want to keep private go in `private/intake/` instead: this folder is part of the public
repository. Their drafts are then written to `private/drafts/` (docs/strategy-folders.md).

Drop owner-authored material here. Plain text or Markdown is best; PDF/DOCX/images
are fine too (name them clearly). Nothing in this folder is executed — it is the
raw input for an elicitation pass that produces a reviewable spec.

```
docs/strategies/intake/
  my-questionnaire.md       # a questionnaire someone answered, verbatim (Q + A)
  my-notes.md               # anything else: examples of stocks bought or sold, and why
  my-strategy.md            # a strategy as you wrote it (any length)
```

## What happens next (per file)

1. **Elicitation** — `sova strategy elicit docs/strategies/intake/<file>` reads the
   text and produces `docs/strategies/<key>-spec.md`: universe, entry rules, exit rules,
   sizing, holding period, filters, data needed, and — most important — a numbered
   list of **ambiguities** with the default I would assume for each. Every heuristic
   is mapped to a deterministic proxy (see TEMPLATE-spec.md).
2. **You answer the ambiguity list** (edit the spec in place or reply in chat). Where
   you say "I don't know", the default stands and becomes a backtest parameter sweep.
3. **Code** — the strategy gets a folder (docs/strategy-folders.md) whose class implements the
   StrategyProtocol (code-only where possible; an LLM step only where the rule is
   genuinely qualitative, e.g. "management quality", and then the LLM output is
   scored like any prediction).
4. **Backtest** (`sova backtest <key> ...`) against null baselines, then `sova paper
   promote <key>` once a backtest row passes. Same scoreboard as every other strategy.

## Writing tips for the questionnaire / strategy text

- Concrete beats abstract: "P/E below 15" is codable; "cheap" needs a default.
- Say what makes you **sell**, not only what makes you buy. Most owner strategies
  under-specify exits.
- Name the universe: which exchange, market-cap range, sectors avoided.
- Holding period and how many positions at once.
- What would make you skip a candidate even if the rules say buy.
- If a rule depends on news or narrative, say so; that is where an LLM step is allowed.
