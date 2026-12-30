# Core index funds (`core_index`)

Status: built 2026-12-28 on the owner's ask; starts at `backtest`, PAPER ONLY. Code:
`backend/sova/strategies/core_index.py`.

**What it is for.** A yardstick with real paper fills: money simply left in the broad US market. A
strategy that does not beat it after costs has not earned its place.

**Rule.** Buy QQQ, VTI and VOO in equal shares with 98 % of the strategy's money at the next open,
then hold. A fund is brought back to its share only when it is more than 20 % (relative) away from
it, after a long run in one fund or when the strategy is given more or less money. Above about 30 %
of the book each buy would pass the 10 % limit per position and be refused. No model, no calls, no market view. The daily `paper.run` tick runs it.

| Parameter | Default | Meaning |
|---|---|---|
| `universe` | QQQ, VTI, VOO | The funds; any seeded fund works |
| `invest_pct` | 98 | Share of the strategy's money invested |
| `drift_pct` | 20 | How far a fund may drift before it is evened out |

**Read it with care.** VTI and VOO move almost as one (large US companies are most of both), and QQQ
overlaps them, so this is one bet on the US market with a tilt to technology, not three.

Tests: `backend/tests/test_strategy_core_index.py`.
