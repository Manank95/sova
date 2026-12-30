# Strategy folders

A strategy is one folder. Everything the rest of Sova needs to know about it is inside, so it can
be added, switched off, or kept in a private repository without touching the core.

```
<root>/<key>/
  strategy.yaml   when it runs, what it writes, what may be tuned
  __init__.py     the code: one class with key = "<key>" under @register
  spec.md         what it does and why (its Spec tab)
  prompt.md       its prompt, if a model runs it
  jobs.py         its own jobs, if an ordinary run is not enough
```

## Where folders are read from

1. `private/strategies/` in the repository root. Git ignores `private/`: it holds your own
   repository (next section). The worker container mounts it read-only at the same place.
2. Any folder in `SOVA_STRATEGY_DIRS` (absolute paths, `:` between them). The worker container only
   sees such a folder if you mount it at the same path.
3. `backend/sova/strategies/`, the ones that come with Sova.

A private folder wins over a built-in one with the same name. `SOVA_STRATEGIES_OFF=a,b` leaves
strategies out.

Sova runs the code in these folders. A folder is refused, and none of its code is run, when it or a
file in it can be written by anyone on the machine or belongs to another user. If a private folder is
refused or broken, the built-in strategy of the same name does not run in its place.

A folder may not take a name that is in use: a job, prompt, agent, report directory or command of
another strategy or of Sova itself. So after copying a folder, change the key in both `strategy.yaml`
and the class, and every name under `schedule`, `prompts`, `agents`, `reports` and `commands`.

## Your own repository

Put its address in `.env`, then fetch it:

```
SOVA_STRATEGY_REPO=git@github.com:you/your-strategies.git
make strategies-pull     # clones it into private/ the first time, updates it after that
make worker-restart      # and restart sova gateway
```

It can hold any of these:

| Path | What Sova does with it |
|---|---|
| `strategies/<key>/` | Reads each folder as a strategy |
| `tests/` | `make test-private` runs them with Sova's fixtures |
| `CLAUDE.md` | Claude Code reads it after Sova's own |
| `drafts/<key>-spec.md` | Shows it as the Spec of a strategy that has no folder yet |
| `intake/` | `sova strategy list-intake` lists it with `docs/strategies/intake/` |
| `commands.mk` | Adds its targets to the Makefile |

If `drafts/` is there, `sova strategy elicit` writes new drafts to it.

## The smallest strategy

`private/strategies/my_fund/strategy.yaml`:

```yaml
key: my_fund
not_tunable: I decide its settings myself
```

`private/strategies/my_fund/__init__.py`:

```python
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec, StrategyContext


@register
class MyFund(CodeStrategy):
    key = "my_fund"
    name = "My fund: buys SPY and holds it"
    family = "custom"  # quant, algo, short_term, long_term, ai or custom
    markets = ["US"]
    default_config = {"universe": ["SPY"], "asset_class": "etf", "benchmark": "SPY"}

    def on_schedule(self, ctx: StrategyContext) -> list[SignalSpec]:
        if ctx.positions().get("SPY"):
            return []
        return [SignalSpec(symbol="SPY", action="buy", strength=1.0, horizon="months",
                           rationale="Buys the fund to hold it", size_pct_of_bucket=98)]
```

Add a `spec.md`, then:

```
sova doctor                          # "folders": is it read?
sova paper init                      # gives it a row (status backtest) and an allocation
sova backtest my_fund --start 2024-01-01 --end 2026-12-01
sova paper promote my_fund           # the owner's step; needs the backtest
make worker-restart                  # the worker reads folders when it starts
```

Restart `sova gateway` as well: the site also reads folders when it starts. After adding or changing
a prompt file, run `sova seed`. A change to a built-in folder needs `make worker-up`, because those
are inside the worker's image.

A strategy trades symbols Sova has daily prices for: those in
`backend/sova/knowledge/seed/instruments.yaml`. An order on a name without fresh prices is refused
(`stale_data`).

It then runs with the others on weekday evenings (`paper.run`, 21:30 UTC). `core_index` is the same thing
finished: read that folder first.

## strategy.yaml

Unknown fields are errors, so a typo cannot be silently ignored. Exactly one of `tuning` and
`not_tunable` is needed; everything else is optional.

| Field | What it says |
|---|---|
| `key` | The folder's name, and the strategy's key everywhere |
| `spec` | Its document, `spec.md` unless said otherwise. A sibling's is allowed: `../momentum_us/spec.md` |
| `schedule` | Its own jobs: `job` (unique, `my_fund.scan`), `cron` (UTC), `title` (what the Operations page calls it), `run` (`tick`, an ordinary run besides the evening's, or `jobs:my_function`), `recorded_as` when its runs are filed under another key |
| `runs_in` | Jobs of the core that also run it, for its "next run" (`etf.brief` and the like) |
| `prompts` | Prompt files seeded as versioned skills: `key`, `file`, and `reviewed_as` (the weekly review may draft changes) or `why_not` |
| `agents` | Its model-calling agents, for `sova agents` and the cost view |
| `notes` | Its agent reads the owner's notes: how that reader is named |
| `reports` | Markdown it writes under `data/reports/<directory>`: file-name `pattern`, `kind`, `tags` |
| `universes` | Its own symbol lists: a file like `backend/sova/knowledge/seed/universes.yaml` |
| `wording` | How its stored reasons read on screen: `words:REASONS`, a list of (pattern, function of the match) |
| `own_events` | Event types it stores as the data behind its own calls, so they are not taken for news |
| `tuning` | What the weekly review may propose to move, with bounds and where they come from |
| `not_tunable` | Why it may move nothing |
| `yardsticks`, `evidence` | Rules it is compared with, and when there is enough to judge it |
| `commands` | `sova <name>` commands it brings |

`SOVA_CRON_<JOB>` in `.env` moves one job without editing the file (`SOVA_CRON_MY_FUND_SCAN` for
`my_fund.scan`).

## When a folder cannot be used

It is left out and the others run. **What that strategy holds is then not managed**: no exits, no
stops. So it is loud: an error in the worker's log, a FAIL in `sova doctor`, and a red item on the
Desk that names it. The same item appears when a strategy is trading on paper but the worker finds
no folder for it. When only one of its jobs cannot be set up, the item is yellow and the rest runs.

What it holds can still be closed: Flatten on its page, or `sova paper flatten <key>`.

## Tests

A built-in strategy's tests are in `backend/tests/test_strategy_<key>.py`. A private repository keeps
its own in `tests/`; `make test-private` runs them. The shared tests must pass with no private
strategies present, so they use the built-in ones or make their own.
`tests/test_strategy_folders.py` checks that the core names no strategy; `call_follower` is the one
exception, because the calls pages are built on it.
