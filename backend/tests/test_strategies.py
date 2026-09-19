"""Pure tests for the reference strategies (no DB): momentum ranking, rebalance
signals, null baselines. Contexts are duck-typed SimpleNamespaces."""

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

from sova.execution.registry import available
from sova.execution.strategy import SignalSpec, StrategyProtocol
from sova.strategies.baseline_momentum import (
    DEFAULTS,
    BaselineMomentum,
    momentum_scores,
    rank_symbols,
)
from sova.strategies.null_baselines import BuyAndHold, RandomDirection, random_direction_series


def _linear(start: float, step: float, n: int) -> list[Decimal]:
    return [Decimal(str(round(start + step * i, 4))) for i in range(n)]


def test_momentum_scores_rank_and_skip_recent_month():
    n = 260
    up = _linear(100, 1.0, n)  # +~250% over the window
    flat = [Decimal("50")] * n
    down = _linear(300, -0.5, n)
    # `up` crashes in the last 21 sessions: 12-1 momentum must ignore that.
    crashed = up[:-21] + [Decimal("10")] * 21
    scores = momentum_scores({"UP": crashed, "FLAT": flat, "DOWN": down}, lookback=252, skip=21)
    assert scores["UP"] > 0 > scores["DOWN"]
    assert abs(scores["FLAT"]) < 1e-9
    assert rank_symbols(scores, top_n=3, positive_only=False) == ["UP", "FLAT", "DOWN"]
    assert rank_symbols(scores, top_n=3, positive_only=True) == ["UP"]
    # exact arithmetic: end = closes[-22], start = closes[-253]
    expected = float(crashed[-22]) / float(crashed[-253]) - 1
    assert abs(scores["UP"] - expected) < 1e-12


def test_momentum_scores_omit_insufficient_history():
    scores = momentum_scores({"SHORT": _linear(100, 1, 100)}, lookback=252, skip=21)
    assert scores == {}
    # skip >= lookback is meaningless and omitted rather than crashing
    assert momentum_scores({"X": _linear(100, 1, 300)}, lookback=20, skip=25) == {}


def _ctx(bars_by_symbol, positions, now, config=None):
    cfg = {**DEFAULTS, "lookback_days": 40, "skip_days": 5, "top_n": 2, **(config or {})}
    return SimpleNamespace(
        now=now,
        strategy=SimpleNamespace(config=cfg, id=None, key="baseline_momentum"),
        bars=lambda sym, n, tf="1d": [
            SimpleNamespace(close=c) for c in bars_by_symbol.get(sym, [])[-n:]
        ],
        positions=lambda: dict(positions),
        predictions=lambda **kw: [],
        is_open=lambda m: False,
        llm=None,
        session=None,
        portfolio=None,
    )


FRIDAY = datetime(2026, 9, 18, 20, 0, tzinfo=UTC)
WEDNESDAY = datetime(2026, 9, 16, 20, 0, tzinfo=UTC)


def test_momentum_first_run_enters_top_n_equal_weight_any_weekday():
    bars = {"A": _linear(100, 2, 60), "B": _linear(100, 1, 60), "C": _linear(100, -1, 60)}
    signals = BaselineMomentum().on_schedule(
        _ctx(bars, {}, WEDNESDAY, {"universe": ["A", "B", "C"]})
    )
    assert [(s.symbol, s.action) for s in signals] == [("A", "buy"), ("B", "buy")]
    assert all(s.size_pct_of_bucket == 50.0 for s in signals)
    assert all(s.horizon == "months" and 0 <= s.strength <= 1 for s in signals)
    for s in signals:
        s.validate()


def test_momentum_holds_between_rebalance_days_and_rotates_on_friday():
    bars = {"A": _linear(100, 2, 60), "B": _linear(100, 1, 60), "C": _linear(100, 3, 60)}
    held = {"A": Decimal("10"), "B": Decimal("10")}
    assert (
        BaselineMomentum().on_schedule(_ctx(bars, held, WEDNESDAY, {"universe": ["A", "B", "C"]}))
        == []
    )
    signals = BaselineMomentum().on_schedule(
        _ctx(bars, held, FRIDAY, {"universe": ["A", "B", "C"]})
    )
    by = {(s.symbol, s.action) for s in signals}
    # C now ranks first, A second; B leaves the top-2 and is closed.
    assert by == {("B", "close"), ("C", "buy"), ("A", "rebalance")}
    assert {s.size_pct_of_bucket for s in signals if s.action != "close"} == {50.0}


def test_momentum_returns_nothing_without_history():
    signals = BaselineMomentum().on_schedule(_ctx({"A": _linear(100, 1, 10)}, {}, FRIDAY))
    assert signals == []


def test_random_direction_series_is_deterministic_per_seed_and_date():
    days = [datetime(2026, 1, d, tzinfo=UTC).date() for d in range(1, 21)]
    a = random_direction_series(days, seed=42)
    b = random_direction_series(days, seed=42)
    c = random_direction_series(days, seed=7)
    assert a == b and set(a) <= {0, 1}
    assert a != c
    # per-date keying: evaluating one day alone matches its slot in the full series
    assert random_direction_series([days[5]], seed=42) == [a[5]]


def test_null_baselines_emit_expected_signals():
    ctx_flat = _ctx({}, {}, FRIDAY, {"benchmark": "SPY"})
    ctx_held = _ctx({}, {"SPY": Decimal("5")}, FRIDAY, {"benchmark": "SPY"})
    bh = BuyAndHold().on_schedule(ctx_flat)
    assert [(s.symbol, s.action, s.size_pct_of_bucket) for s in bh] == [("SPY", "buy", 100.0)]
    assert BuyAndHold().on_schedule(ctx_held) == []
    rnd = RandomDirection()
    want_long = random_direction_series([FRIDAY.date()], 42)[0] == 1
    flat_signals = rnd.on_schedule(ctx_flat)
    held_signals = rnd.on_schedule(ctx_held)
    if want_long:
        assert [s.action for s in flat_signals] == ["buy"] and held_signals == []
    else:
        assert flat_signals == [] and [s.action for s in held_signals] == ["close"]


def test_registry_exposes_reference_strategies_implementing_the_protocol():
    reg = available()
    for key in ("baseline_momentum", "null_buy_hold", "null_random"):
        assert key in reg
        inst = reg[key]()
        assert isinstance(inst, StrategyProtocol)
        assert inst.family == "quant"
        assert inst.on_event(None, None) == [] and inst.on_bar(None, "SPY", None) == []


def test_signal_spec_validation():
    SignalSpec("SPY", "buy", 0.5, "days", "ok").validate()
    for bad in (
        SignalSpec("SPY", "short", 0.5, "days", "x"),
        SignalSpec("SPY", "buy", 1.5, "days", "x"),
        SignalSpec("SPY", "buy", 0.5, "years", "x"),
        SignalSpec("SPY", "buy", 0.5, "days", ""),
        SignalSpec("SPY", "buy", 0.5, "days", "x", size_pct_of_bucket=150),
    ):
        try:
            bad.validate()
        except ValueError:
            continue
        raise AssertionError(f"{bad} should not validate")
