"""momentum_us / momentum_india (shared engine in `_momentum_common`): 12-1 ranking
with the skip month, universe filters (history, seeded currency), regime filter,
rebalance cadence from the market calendar (daily exits for regime-off / ineligible
names, top-N rotation on rebalance days only), equal / inverse-vol weights, the drift
band, seed <-> universe consistency, and the INR sizing path through the execution
engine (USDINR bar present -> sized in USD; absent -> rejected with an `fx_rate`
check, never mis-sized; no bars -> rejected with `price_available`).

Pure tests use duck-typed SimpleNamespace contexts (no DB, no LLM). Engine tests build
a nonce world inside the rolled-back `db_session` (lessons/0008) with a NONCE currency
so live `USDINR=X` bars in the dev DB cannot interfere. No network anywhere."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy import select

from sova.execution import portfolio as pf
from sova.execution.engine import ExecutionEngine
from sova.execution.registry import STRATEGIES, available, register
from sova.execution.strategy import SignalSpec, StrategyProtocol
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import Bar, Decision, Fill, Instrument, Order, Strategy
from sova.providers.base import BarData
from sova.providers.broker.sim import SimulatedPaperBroker
from sova.strategies import _momentum_common as mc
from sova.strategies.momentum_india import MomentumIndia
from sova.strategies.momentum_us import MomentumUS
from tests.conftest import requires_db

SEED_DIR = Path(mc.UNIVERSES_PATH).parent
D = Decimal


@pytest.fixture(autouse=True)
def scratch_registry():
    """Nonce strategy classes a test registers (`_india_world`) are removed again: the
    registry is process-global and must not leak test keys into other modules."""
    before = set(STRATEGIES)
    yield
    for key in set(STRATEGIES) - before:
        STRATEGIES.pop(key, None)


# US sessions (2026): Wed 16th / Thu 17th / Fri 18th September; Good Friday is 3 April.
WEDNESDAY = datetime(2026, 9, 16, 20, 0, tzinfo=UTC)
THURSDAY = datetime(2026, 9, 17, 20, 0, tzinfo=UTC)
FRIDAY = datetime(2026, 9, 18, 20, 0, tzinfo=UTC)


def _linear(start: float, step: float, n: int) -> list[Decimal]:
    return [D(str(round(start + step * i, 4))) for i in range(n)]


class _NoLLM:
    """Any attribute access proves a code-only strategy consulted the LLM."""

    def __getattr__(self, name):  # pragma: no cover - only reached on a bug
        raise AssertionError(f"code-only strategy touched the LLM ({name})")


def _ctx(
    bars_by_symbol,
    positions,
    now,
    config=None,
    strategy_cls=MomentumUS,
    session=None,
):
    cfg = {
        **strategy_cls.default_config,
        "lookback_days": 40,
        "skip_days": 5,
        "top_n": 2,
        "min_history_bars": 30,
        "regime_filter": False,
        **(config or {}),
    }
    return SimpleNamespace(
        now=now,
        strategy=SimpleNamespace(config=cfg, id=None, key=strategy_cls.key),
        bars=lambda sym, n, tf="1d": [
            SimpleNamespace(close=c) for c in bars_by_symbol.get(sym, [])[-n:]
        ],
        positions=lambda: dict(positions),
        predictions=lambda **kw: [],
        is_open=lambda m: False,
        llm=_NoLLM(),
        session=session,
        portfolio=None,
    )


# ------------------------------------------------------------------ ranking
def test_plan_ranks_by_12_1_and_ignores_the_skip_month():
    n = 60
    up = _linear(100, 2, n)
    crashed = up[:-5] + [D("10")] * 5  # last 5 sessions (the skip window) collapse
    bars = {"UP": crashed, "MID": _linear(100, 1, n), "DOWN": _linear(300, -1, n)}
    plan = MomentumUS().plan(_ctx(bars, {}, WEDNESDAY, {"universe": ["DOWN", "MID", "UP"]}))
    assert plan.ranked == ["UP", "MID", "DOWN"]
    assert plan.top == ["UP", "MID"]  # top_n 2, DOWN has negative momentum anyway
    expected = float(crashed[-6]) / float(crashed[-41]) - 1  # end = t-skip, start = t-lookback
    assert plan.scores["UP"] == pytest.approx(expected, abs=1e-12)
    assert plan.scores["UP"] > plan.scores["MID"] > 0 > plan.scores["DOWN"]
    # first run, nothing held: enters immediately on any weekday, equal weight 100/top_n
    signals = MomentumUS().on_schedule(
        _ctx(bars, {}, WEDNESDAY, {"universe": ["UP", "MID", "DOWN"]})
    )
    assert [(s.symbol, s.action, s.size_pct_of_bucket) for s in signals] == [
        ("UP", "buy", 50.0),
        ("MID", "buy", 50.0),
    ]
    for s in signals:
        s.validate()
        assert s.horizon == "months" and "rank" in s.rationale


def test_universe_filters_drop_short_history_and_missing_bars_with_reasons():
    bars = {"OK": _linear(100, 1, 60), "SHORT": _linear(100, 1, 20), "MIDLEN": _linear(100, 1, 35)}
    ctx = _ctx(bars, {}, FRIDAY, {"universe": ["OK", "SHORT", "MIDLEN", "NOBARS"], "top_n": 4})
    plan = MomentumUS().plan(ctx)
    assert plan.top == ["OK"]
    assert plan.dropped["NOBARS"] == "no bars"
    assert plan.dropped["SHORT"].startswith("20 bars < min_history_bars 30")
    # enough bars for eligibility, not enough for the 12-1 window (lookback 40 + 1)
    assert "lookback+1 (41)" in plan.dropped["MIDLEN"]
    assert "3 of 4 names dropped" in plan.notes
    signals = MomentumUS().on_schedule(ctx)
    assert [s.symbol for s in signals] == ["OK"]
    assert signals[0].size_pct_of_bucket == 25.0  # 100 / top_n: the rest stays in cash


@requires_db
def test_currency_guard_drops_names_not_seeded_in_the_expected_currency(db_session):
    nonce = uuid.uuid4().hex[:6].upper()
    usd_name = f"ZM{nonce}.NS"
    db_session.add(
        Instrument(symbol=usd_name, exchange=f"T{nonce}", asset_class="equity", currency="USD")
    )
    db_session.flush()
    unknown = f"ZQ{nonce}.NS"
    bars = {usd_name: _linear(100, 1, 60), unknown: _linear(100, 1, 60)}
    ctx = _ctx(
        bars,
        {},
        FRIDAY,
        {"universe": [usd_name, unknown], "expected_currency": "INR"},
        strategy_cls=MomentumIndia,
        session=db_session,
    )
    plan = MomentumIndia().plan(ctx)
    assert plan.top == [] and plan.scores == {}
    assert plan.dropped[usd_name] == "seeded in USD, expected INR"
    assert plan.dropped[unknown].startswith("no instrument row; would be created as USD")
    assert MomentumIndia().on_schedule(ctx) == []


# ------------------------------------------------------------------- regime
def test_regime_filter_blocks_buys_allows_closes_and_can_exit_all():
    bars = {
        "A": _linear(100, 2, 60),
        "B": _linear(100, 1, 60),
        "C": _linear(100, 3, 60),
        "SPY": _linear(300, -1, 60),  # falling: below its SMA -> regime off
    }
    held = {"A": D("10"), "B": D("10")}
    cfg = {"universe": ["A", "B", "C"], "regime_filter": True, "regime_sma_days": 20}
    plan = MomentumUS().plan(_ctx(bars, held, FRIDAY, cfg), held)
    assert plan.regime is False and plan.regime_off and "< 20d SMA" in plan.regime_note
    signals = MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, cfg))
    # B left the top-2 (C overtook it) -> closed; C is NOT bought while the regime is off
    assert [(s.symbol, s.action) for s in signals] == [("B", "close")]
    # flat book + regime off: nothing at all, on any day
    assert MomentumUS().on_schedule(_ctx(bars, {}, WEDNESDAY, cfg)) == []
    # exit_all variant closes everything held
    exit_all = {**cfg, "regime_exit_positions": True}
    signals = MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, exit_all))
    assert [(s.symbol, s.action) for s in signals] == [("A", "close"), ("B", "close")]
    assert all("regime off" in s.rationale for s in signals)
    # regime on (rising SPY): buys resume with the regime note in the rationale
    bars_on = {**bars, "SPY": _linear(100, 1, 60)}
    signals = MomentumUS().on_schedule(_ctx(bars_on, {}, WEDNESDAY, cfg))
    assert [(s.symbol, s.action) for s in signals] == [("C", "buy"), ("A", "buy")]
    assert all(">= 20d SMA" in s.rationale for s in signals)
    # regime_filter off ignores SPY entirely
    signals = MomentumUS().on_schedule(_ctx(bars, {}, WEDNESDAY, {**cfg, "regime_filter": False}))
    assert [(s.symbol, s.action) for s in signals] == [("C", "buy"), ("A", "buy")]


def test_regime_with_insufficient_history_fails_closed():
    bars = {"A": _linear(100, 2, 60), "B": _linear(100, 1, 60), "SPY": _linear(100, 1, 10)}
    cfg = {"universe": ["A", "B"], "regime_filter": True, "regime_sma_days": 20}
    plan = MomentumUS().plan(_ctx(bars, {}, WEDNESDAY, cfg))
    assert plan.regime is None and plan.regime_off
    assert "10 bars < 20" in plan.regime_note
    assert MomentumUS().on_schedule(_ctx(bars, {}, WEDNESDAY, cfg)) == []


# ------------------------------------------------------------------ cadence
def test_rebalance_days_follow_the_market_calendar():
    # weekly = last session of the ISO week
    assert mc.is_rebalance_day("US", date(2026, 9, 18), "weekly")  # Friday
    assert not mc.is_rebalance_day("US", date(2026, 9, 16), "weekly")
    assert not mc.is_rebalance_day("US", date(2026, 9, 17), "weekly")
    # Good Friday 2026-04-03 is an NYSE holiday: Thursday closes the week instead
    assert date(2026, 4, 3) not in mcal.sessions_between("US", date(2026, 4, 1), date(2026, 4, 6))
    assert mc.is_rebalance_day("US", date(2026, 4, 2), "weekly")
    # monthly = last session of the month
    assert mc.is_rebalance_day("US", date(2026, 8, 31), "monthly")
    assert not mc.is_rebalance_day("US", date(2026, 8, 28), "monthly")
    assert mc.is_rebalance_day("US", date(2026, 9, 30), "monthly")
    assert not mc.is_rebalance_day("US", date(2026, 9, 18), "monthly")
    # NSE: exactly one weekly rebalance day per ISO week that has a session
    sessions = mcal.sessions_between("NSE", date(2026, 9, 1), date(2026, 10, 31))
    by_week: dict[tuple[int, int], list[date]] = {}
    for d in sessions:
        by_week.setdefault(d.isocalendar()[:2], []).append(d)
    for days in by_week.values():
        flags = [mc.is_rebalance_day("NSE", d, "weekly") for d in days]
        assert flags == [False] * (len(days) - 1) + [True]
    with pytest.raises(ValueError, match="rebalance must be one of"):
        mc.is_rebalance_day("US", date(2026, 9, 18), "daily")


def test_holds_between_rebalance_days_and_rotates_on_the_rebalance_day():
    bars = {"A": _linear(100, 2, 60), "B": _linear(100, 1, 60), "C": _linear(100, 3, 60)}
    held = {"A": D("10"), "B": D("10")}
    weekly = {"universe": ["A", "B", "C"]}
    assert MomentumUS().on_schedule(_ctx(bars, held, WEDNESDAY, weekly)) == []
    assert MomentumUS().on_schedule(_ctx(bars, held, THURSDAY, weekly)) == []
    signals = MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, weekly))
    assert {(s.symbol, s.action) for s in signals} == {("B", "close"), ("C", "buy")}
    # A stays (in top-2, no drift with a single held top name) -> no churn signal for it
    assert all(s.symbol != "A" for s in signals)
    monthly = {**weekly, "rebalance": "monthly"}
    assert MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, monthly)) == []  # Sep 18: mid-month
    month_end = datetime(2026, 9, 30, 20, 0, tzinfo=UTC)
    signals = MomentumUS().on_schedule(_ctx(bars, held, month_end, monthly))
    assert {(s.symbol, s.action) for s in signals} == {("B", "close"), ("C", "buy")}
    # India: a mid-week NSE session holds, the week's last session rotates
    nse = mcal.sessions_between("NSE", date(2026, 9, 1), date(2026, 9, 30))
    last_of_week = max(d for d in nse if d.isocalendar()[:2] == nse[5].isocalendar()[:2])
    mid_week = next(d for d in nse if d.isocalendar()[:2] == last_of_week.isocalendar()[:2])
    assert mid_week < last_of_week
    india_cfg = {"universe": ["A", "B", "C"], "expected_currency": "INR"}
    hold_ctx = _ctx(bars, held, datetime.combine(mid_week, time(10), UTC), india_cfg, MomentumIndia)
    assert MomentumIndia().on_schedule(hold_ctx) == []
    rot_ctx = _ctx(
        bars, held, datetime.combine(last_of_week, time(10), UTC), india_cfg, MomentumIndia
    )
    assert {(s.symbol, s.action) for s in MomentumIndia().on_schedule(rot_ctx)} == {
        ("B", "close"),
        ("C", "buy"),
    }


def test_daily_exits_for_regime_off_and_ineligible_names_while_top_n_rotation_waits():
    """Verifier m3 (doc §1.4 / §1.6): regime-off exit-all and 'no longer eligible' fire
    on ANY session; 'left the top-N' waits for the rebalance day."""
    bars = {
        "A": _linear(100, 2, 60),
        "B": _linear(100, 1, 60),
        "C": _linear(100, 3, 60),  # overtook B: B has left the top-2
        "SHORT": _linear(100, 1, 20),  # below min_history_bars 30
        "SPY": _linear(300, -1, 60),  # falling: regime off
    }
    cfg = {"universe": ["A", "B", "C", "SHORT", "GONE"], "regime_sma_days": 20}
    # (a) regime off + regime_exit_positions: everything closes mid-week
    held = {"A": D("10"), "B": D("10")}
    exit_all = {**cfg, "regime_filter": True, "regime_exit_positions": True}
    signals = MomentumUS().on_schedule(_ctx(bars, held, WEDNESDAY, exit_all))
    assert [(s.symbol, s.action) for s in signals] == [("A", "close"), ("B", "close")]
    assert all("regime off" in s.rationale for s in signals)
    # (b) ineligible names close mid-week; B (left the top-2) is held until Friday
    held = {"A": D("10"), "B": D("10"), "GONE": D("5"), "SHORT": D("5"), "OLD": D("3")}
    signals = MomentumUS().on_schedule(_ctx(bars, held, WEDNESDAY, cfg))
    assert [(s.symbol, s.action) for s in signals] == [
        ("GONE", "close"),
        ("OLD", "close"),
        ("SHORT", "close"),
    ]
    why = {s.symbol: s.rationale for s in signals}
    assert why["GONE"] == "no longer eligible: no bars"
    assert why["OLD"] == "no longer eligible: no longer in the universe"  # not in the list
    assert why["SHORT"].startswith("no longer eligible: 20 bars < min_history_bars 30")
    assert MomentumUS().on_schedule(_ctx(bars, held, THURSDAY, cfg)) == signals
    # (c) the rebalance day adds the rotation: B out, C in
    signals = MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, cfg))
    assert [(s.symbol, s.action) for s in signals] == [
        ("GONE", "close"),
        ("OLD", "close"),
        ("SHORT", "close"),
        ("B", "close"),
        ("C", "buy"),
    ]
    assert "left top-2: 12-1 momentum" in next(s.rationale for s in signals if s.symbol == "B")
    # (d) a clean book of eligible names is silent mid-week (unchanged behaviour)
    assert MomentumUS().on_schedule(_ctx(bars, {"A": D("10"), "B": D("10")}, WEDNESDAY, cfg)) == []


# ------------------------------------------------------------------ weights
def test_partial_basket_keeps_cash_and_vol_scaling_uses_inverse_vol():
    steady = _linear(100, 1, 60)
    jumpy = [D(str(100 + i + (6 if i % 2 else 0))) for i in range(60)]
    bars = {"S": steady, "J": jumpy, "DOWN": _linear(300, -1, 60)}
    cfg = {"universe": ["S", "J", "DOWN"], "top_n": 4}
    plan = MomentumUS().plan(_ctx(bars, {}, WEDNESDAY, cfg))
    assert set(plan.top) == {"S", "J"}
    assert plan.weights == {"S": 25.0, "J": 25.0}  # 2 of 4 slots filled: 50% stays in cash
    plan = MomentumUS().plan(_ctx(bars, {}, WEDNESDAY, {**cfg, "vol_scaling": True}))
    vol_s = mc.annualised_vol([float(c) for c in steady], 63)
    vol_j = mc.annualised_vol([float(c) for c in jumpy], 63)
    assert vol_s is not None and vol_j is not None and vol_j > vol_s
    assert sum(plan.weights.values()) == pytest.approx(50.0, abs=1e-3)
    assert plan.weights["S"] > plan.weights["J"] > 0
    assert plan.weights["S"] / plan.weights["J"] == pytest.approx(vol_j / vol_s, rel=1e-3)
    for s in MomentumUS().on_schedule(_ctx(bars, {}, WEDNESDAY, {**cfg, "vol_scaling": True})):
        s.validate()
    # a name with positive momentum but a flat vol window has no usable vol -> equal weight
    flat_recent = _linear(60, 1, 49) + [D("108")] * 11
    plan = MomentumUS().plan(
        _ctx(
            {"S": steady, "F": flat_recent},
            {},
            WEDNESDAY,
            {"universe": ["S", "F"], "top_n": 2, "vol_scaling": True, "vol_lookback_days": 10},
        )
    )
    assert plan.scores["F"] > 0 and mc.annualised_vol([108.0] * 11, 10) is None
    assert plan.weights == {"S": 50.0, "F": 50.0}


def test_rebalance_band_suppresses_small_drift_and_resizes_large_drift():
    bars = {"A": _linear(41, 1, 60), "B": _linear(71, 1, 60), "C": _linear(300, -1, 60)}
    held = {"A": D("10"), "B": D("10")}  # notionals 1000 vs 1300: drift -13% / +13%
    cfg = {"universe": ["A", "B", "C"]}
    plan = MomentumUS().plan(_ctx(bars, held, FRIDAY, cfg), held)
    assert plan.top == ["A", "B"]  # 95/60 beats 125/90
    assert plan.drift["A"] == pytest.approx(1000 / 2300 / 0.5 - 1)
    assert plan.drift["B"] == pytest.approx(1300 / 2300 / 0.5 - 1)
    assert MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, cfg)) == []  # within the 20% band
    tight = {**cfg, "rebalance_band_pct": 10}
    signals = MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, tight))
    assert [(s.symbol, s.action, s.size_pct_of_bucket) for s in signals] == [
        ("A", "rebalance", 50.0),
        ("B", "rebalance", 50.0),
    ]
    assert all("drift" in s.rationale for s in signals)
    always = {**cfg, "rebalance_band_pct": 0}
    assert len(MomentumUS().on_schedule(_ctx(bars, held, FRIDAY, always))) == 2


# ---------------------------------------------------------- seed + registry
def test_universes_yaml_matches_the_instrument_seed():
    instruments = yaml.safe_load((SEED_DIR / "instruments.yaml").read_text())["instruments"]
    by_symbol = {i["symbol"]: i for i in instruments}
    assert len(by_symbol) == len(instruments), "duplicate symbols in instruments.yaml"
    universes = mc.load_universes()
    us, india = universes["us_momentum_core"]["symbols"], universes["nifty50"]["symbols"]
    assert (
        len(us) == len(set(us)) >= 40 and len(india) == len(set(india)) == 53
    )  # Nifty 50 + 2 removed names, Tata Motors demerged into TMPV/TMCV (B23)
    for sym in us:
        row = by_symbol[sym]
        assert row["currency"] == "USD" and row["asset_class"] in ("etf", "equity"), sym
    for sym in india:
        row = by_symbol[sym]
        assert sym.endswith(".NS"), sym
        assert (row["exchange"], row["currency"], row["asset_class"]) == ("NSE", "INR", "equity")
        assert row.get("name"), sym
    assert mc.universe_symbols("nifty50") == list(dict.fromkeys(india))
    with pytest.raises(KeyError, match="unknown universe"):
        mc.universe_symbols("nope")
    # default universes resolve through the strategy (explicit config list wins)
    assert MomentumUS().universe(_ctx({}, {}, FRIDAY)) == list(dict.fromkeys(us))
    assert MomentumIndia().universe(_ctx({}, {}, FRIDAY, strategy_cls=MomentumIndia)) == india
    assert MomentumUS().universe(_ctx({}, {}, FRIDAY, {"universe": ["SPY", "SPY", "QQQ"]})) == [
        "SPY",
        "QQQ",
    ]


def test_registry_exposes_both_strategies_as_code_only_quant():
    reg = available()
    for key, cls, markets, regime, ccy in (
        ("momentum_us", MomentumUS, ["US"], "SPY", "USD"),
        ("momentum_india", MomentumIndia, ["NSE"], "^NSEI", "INR"),
    ):
        assert reg[key] is cls
        inst = cls()
        assert isinstance(inst, StrategyProtocol)
        assert inst.family == "quant" and inst.markets == markets
        assert inst.default_config["regime_symbol"] == regime
        assert inst.default_config["benchmark"] == regime
        assert inst.default_config["expected_currency"] == ccy
        assert inst.default_config["top_n"] == 8 and inst.default_config["rebalance"] == "weekly"
        assert (
            inst.default_config["lookback_days"] == 252 and inst.default_config["skip_days"] == 21
        )
        assert inst.default_config["regime_sma_days"] == 200
        assert inst.default_config["min_history_bars"] == 200
        assert inst.default_config["vol_scaling"] is False
        assert inst.on_event(None, None) == [] and inst.on_bar(None, "SPY", None) == []
    # baseline_momentum keeps its own defaults (the refactor shares only the arithmetic)
    from sova.strategies.baseline_momentum import DEFAULTS as BASE

    assert BASE["top_n"] == 3 and BASE["rebalance_weekday"] == 4


# ------------------------------------------------------- engine: INR sizing
NSE_NOW = datetime(2026, 9, 18, 10, 30, tzinfo=UTC)  # after the 15:30 IST close


def _nse_bars(n: int, first_close: float, step: float, as_of: datetime = NSE_NOW):
    """The last `n` NSE sessions closed by `as_of`, stamped like yfinance stamps NSE
    daily bars (00:00 IST = 18:30 UTC of the previous calendar day)."""
    days = mcal.sessions_between("NSE", as_of.date() - timedelta(days=120), as_of.date())
    stamps = [datetime.combine(d - timedelta(days=1), time(18, 30), tzinfo=UTC) for d in days]
    stamps = [ts for ts in stamps if mcal.bar_close_time("NSE", ts) <= as_of][-n:]
    bars = []
    for i, ts in enumerate(stamps):
        c = D(str(round(first_close + step * i, 2)))
        bars.append(BarData(ts=ts, open=c, high=c, low=c, close=c, volume=D("1000000")))
    return bars


def _india_world(session, with_fx: bool, per_usd="80"):
    nonce = uuid.uuid4().hex[:6].upper()
    ccy = f"Q{nonce[:5]}"  # nonce currency: a live USDINR=X row cannot interfere
    portfolio = pf.ensure_default_portfolio(
        session,
        name=f"test:mom:{nonce}",
        initial_capital="100000",
        reserved_capital="20000",
        owner_email=f"mom-{nonce.lower()}@test.local",
    )
    sym = f"ZI{nonce}.NS"
    inst = Instrument(symbol=sym, exchange="NSE", asset_class="equity", currency=ccy)
    session.add(inst)
    session.flush()
    bars = _nse_bars(30, 1000, 5)
    upsert_bars(session, inst, "1d", bars, "test")
    if with_fx:
        fx = Instrument(
            symbol=f"USD{ccy}=X", exchange=f"T{nonce}", asset_class="forex", currency=ccy
        )
        session.add(fx)
        session.flush()
        rate = D(per_usd)
        session.add(
            Bar(
                instrument_id=fx.id,
                ts=NSE_NOW - timedelta(days=1),
                timeframe="1d",
                open=rate,
                high=rate,
                low=rate,
                close=rate,
                volume=D(0),
                source="test",
            )
        )
        session.flush()

    class India(MomentumIndia):
        key = f"momentum_india_{nonce.lower()}"
        default_config = {
            **MomentumIndia.default_config,
            "universe": [sym],
            "expected_currency": ccy,
            "lookback_days": 20,
            "skip_days": 2,
            "min_history_bars": 25,
            "top_n": 1,
            "regime_filter": False,
            "bucket_pct": 100,
        }

    register(India)
    last_close = Decimal(bars[-1].close)
    broker = SimulatedPaperBroker(
        price_fn=lambda s, at=None: last_close, slippage_bps=D(0), allow_closed=True
    )
    engine = ExecutionEngine(
        session,
        broker,
        risk_engine=None,
        use_allocator=False,
        now_fn=lambda: NSE_NOW,
        portfolio=portfolio,
    )
    return SimpleNamespace(
        nonce=nonce,
        ccy=ccy,
        portfolio=portfolio,
        inst=inst,
        cls=India,
        engine=engine,
        broker=broker,
        last_close=last_close,
        per_usd=D(per_usd),
    )


@requires_db
def test_india_signal_is_sized_in_usd_through_the_fx_bar(db_session):
    w = _india_world(db_session, with_fx=True)
    rep = w.engine.run_schedule(w.cls.key)
    assert rep.signals == 1 and rep.approved == 1 and rep.rejected == 0 and rep.filled == 1
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert decision.status == "executed" and decision.action == "buy"  # filled in full
    checks = {c["check"]: c for c in decision.risk_checks}
    assert checks["fx_rate"]["passed"] and w.ccy in checks["fx_rate"]["detail"]
    # bucket = 100% of equity (100000 USD); cash above reserve = 80000 USD; the unit
    # price is the INR close / 80 -> ~6393 shares, not the ~79 an INR==USD mis-sizing gives
    price_usd = w.last_close / w.per_usd
    qty = Decimal(decision.quantity)
    assert D("0.97") <= qty * price_usd / D("80000") <= D("1")
    fee = w.broker.estimate_fee("equity", qty, w.last_close, exchange="NSE")  # B21 NSE taxes
    slip = 1 + D("0.001")  # engine's default 10 bps slippage buffer (broker adds none)
    expected = int((D("80000") - fee / w.per_usd) / slip / price_usd)
    assert abs(qty - expected) <= 1
    order = db_session.get(Order, rep.order_ids[0])
    fill = db_session.execute(select(Fill).where(Fill.order_id == order.id)).scalar_one()
    assert order.mode == "paper" and Decimal(fill.price) == w.last_close  # instrument currency
    # constant-currency ledger: the INR position converts back at the same FX bar, so
    # equity is capital minus fees, and the position shows the rate it was valued at
    val = pf.valuation(db_session, w.portfolio, NSE_NOW, price_fn=lambda s, at=None: w.last_close)
    assert abs(val.equity - (D("100000") - fee / w.per_usd)) < D("0.05")
    assert val.cash < D("100000") and w.ccy in val.exposure["fx_rates"]
    # the strategy row was created by the registry path at status 'backtest'
    srow = db_session.execute(select(Strategy).where(Strategy.key == w.cls.key)).scalar_one()
    assert srow.status == "backtest" and srow.family == "quant" and srow.markets == ["NSE"]
    assert srow.config["universe"] == [w.inst.symbol] and srow.config["regime_symbol"] == "^NSEI"


@requires_db
def test_india_signal_is_rejected_not_mis_sized_without_an_fx_bar(db_session):
    w = _india_world(db_session, with_fx=False)
    rep = w.engine.run_schedule(w.cls.key)
    assert rep.signals == 1 and rep.approved == 0 and rep.rejected == 1 and rep.filled == 0
    assert rep.order_ids == []
    decision = db_session.get(Decision, rep.decision_ids[0])
    assert decision.status == "rejected" and decision.quantity is None and decision.notional is None
    checks = {c["check"]: c for c in decision.risk_checks}
    assert not checks["fx_rate"]["passed"] and "no FX" in checks["fx_rate"]["detail"]
    assert not checks["price_available"]["passed"]
    assert "rejected by:" in decision.reason and "fx_rate" in decision.reason
    assert pf.positions_by_symbol(db_session, w.portfolio, None) == {}
    # a name with no bars at all is rejected with a clear reason too (never a crash)
    ghost = f"ZG{w.nonce}.NS"
    db_session.add(Instrument(symbol=ghost, exchange="NSE", asset_class="equity", currency=w.ccy))
    db_session.flush()
    srow = db_session.execute(select(Strategy).where(Strategy.key == w.cls.key)).scalar_one()
    rep2 = w.engine.process(
        srow, [SignalSpec(ghost, "buy", 0.9, "months", "test: no bars", size_pct_of_bucket=50)]
    )
    assert rep2.rejected == 1 and rep2.approved == 0
    d2 = db_session.get(Decision, rep2.decision_ids[0])
    checks = {c["check"]: c for c in d2.risk_checks}
    assert (
        not checks["price_available"]["passed"]
        and "no known close" in checks["price_available"]["detail"]
    )
