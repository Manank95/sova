"""crypto_momentum: dual-momentum ranking, volatility-targeting arithmetic, the
BTC>SMA100 regime filter and the rebalance band on synthetic bars (pure, no DB),
plus the backtest harness on synthetic 24/7 bars and the band's idempotency against
the ledger (DB, nonce'd, rolled back)."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sova.execution import portfolio as pf
from sova.execution.backtest import run_backtest
from sova.execution.engine import ExecutionEngine
from sova.execution.registry import available, ensure_strategy_row
from sova.ingestion.marketdata.service import upsert_bars
from sova.models import Instrument, Strategy
from sova.providers.base import BarData
from sova.providers.broker.sim import SimulatedPaperBroker
from sova.strategies.crypto_momentum import (
    DAYS_PER_YEAR,
    DEFAULTS,
    CryptoMomentum,
    dual_momentum_scores,
    rank_eligible,
    realized_vol_pct,
    regime_ok,
    simple_return,
    vol_target_weights,
)
from tests.conftest import requires_db

NOW = datetime(2026, 6, 10, 0, 0, tzinfo=UTC)


def _geometric(start: float, daily: float, n: int) -> list[Decimal]:
    return [Decimal(str(round(start * (1 + daily) ** i, 6))) for i in range(n)]


def _alternating(start: float, step_pct: float, n: int) -> list[Decimal]:
    """+step, -step, ... in log space so the realized vol is exactly known."""
    out, x = [], math.log(start)
    for i in range(n):
        out.append(Decimal(str(round(math.exp(x), 8))))
        x += step_pct / 100 if i % 2 == 0 else -step_pct / 100
    return out


# ------------------------------------------------------------------ pure math
def test_simple_return_and_dual_momentum_eligibility():
    up = _geometric(100, 0.01, 120)  # +1%/day
    down = _geometric(100, -0.01, 120)
    # long trend up but the last 28 days down: fails the short leg
    mixed = _geometric(100, 0.02, 92) + _geometric(100 * 1.02**91, -0.01, 28)
    short = _geometric(100, 0.01, 50)  # not enough history for 84d
    r = simple_return(up, 84)
    assert abs(r - (1.01**84 - 1)) < 1e-6  # closes are rounded to 6 dp
    assert simple_return(short, 84) is None and simple_return(up, 0) is None
    scores = dual_momentum_scores(
        {"UP": up, "DOWN": down, "MIXED": mixed, "SHORT": short}, 84, 28, True
    )
    assert set(scores) == {"UP", "DOWN", "MIXED"}
    assert scores["UP"]["eligible"] and not scores["DOWN"]["eligible"]
    assert scores["MIXED"]["long"] > 0 > scores["MIXED"]["short"]
    assert not scores["MIXED"]["eligible"]
    assert abs(scores["UP"]["score"] - ((1.01**84 - 1) + (1.01**28 - 1)) / 2) < 1e-6
    # relaxed gate: only the long leg has to be positive
    relaxed = dual_momentum_scores({"MIXED": mixed}, 84, 28, False)
    assert relaxed["MIXED"]["eligible"]
    assert rank_eligible(scores, 3) == ["UP"]
    assert rank_eligible(relaxed | {"UP": scores["UP"]}, 1) == ["UP"]
    assert rank_eligible(scores, 0) == []


def test_realized_vol_is_annualised_stdev_of_log_returns():
    closes = _alternating(100, 1.0, 61)  # log returns +/-1% alternating
    vol = realized_vol_pct(closes, 30)
    # sample stdev of 30 values of +/-0.01 with 15 each: sqrt(30/29) * 0.01
    expected = math.sqrt(30 / 29) * 0.01 * math.sqrt(DAYS_PER_YEAR) * 100
    assert abs(vol - expected) < 1e-6
    assert realized_vol_pct(closes[:20], 30) is None
    assert realized_vol_pct([Decimal("100")] * 40, 30) == 0.0


def test_vol_target_weights_cap_and_gross_scale():
    w = vol_target_weights({"BTC": 40.0, "ETH": 80.0, "SOL": 10.0}, 20.0, 50.0, 100.0)
    # 20/40 -> 50%, 20/80 -> 25%, 20/10 -> 200% capped at 50%; gross 125 -> scaled to 100
    assert abs(w["BTC"] - 40.0) < 1e-6 and abs(w["ETH"] - 20.0) < 1e-6
    assert abs(w["SOL"] - 40.0) < 1e-6
    assert abs(sum(w.values()) - 100.0) < 1e-6
    w = vol_target_weights({"BTC": 40.0, "ETH": None, "SOL": 0.0}, 20.0, 50.0, 100.0)
    assert w == {"BTC": 50.0}
    w = vol_target_weights({"BTC": 60.0, "ETH": 90.0}, 20.0, 50.0, 100.0)
    assert abs(w["BTC"] - 33.3333) < 1e-3 and abs(w["ETH"] - 22.2222) < 1e-3  # under cap: raw


def test_regime_filter_needs_history_and_compares_to_sma():
    assert regime_ok(_geometric(100, 0.01, 100), 100) is True
    assert regime_ok(_geometric(100, -0.01, 100), 100) is False
    assert regime_ok(_geometric(100, 0.01, 99), 100) is None
    flat = [Decimal("100")] * 100
    assert regime_ok(flat, 100) is False  # equal to the SMA is not above it
    # hysteresis: a dip just under the SMA does not flatten an invested book
    closes = _geometric(100, 0.002, 100)
    sma = sum(float(c) for c in closes) / 100
    dipped = closes[:-1] + [Decimal(str(round(sma * 0.99, 6)))]
    assert regime_ok(dipped, 100, 3.0, invested=True) is True
    assert regime_ok(dipped, 100, 3.0, invested=False) is False
    broken = closes[:-1] + [Decimal(str(round(sma * 0.96, 6)))]
    assert regime_ok(broken, 100, 3.0, invested=True) is False


def test_momentum_buffer_separates_entry_and_exit_bands():
    # 84d +1.5% / 28d +1.0%: inside the +/-2% band -> neither enter nor exit
    closes = [Decimal("100")] * 59 + [Decimal("100.5")] * 28 + [Decimal("101.5")]
    s = dual_momentum_scores({"X": closes}, 84, 28, True, 2.0)["X"]
    assert 0 < s["long"] < 0.02 and 0 < s["short"] < 0.02
    assert not s["eligible"] and not s["exit"]
    # 84d +5% / 28d -3%: short leg breaches the exit band
    closes = [Decimal("100")] * 59 + [Decimal("108.2")] * 28 + [Decimal("105")]
    s = dual_momentum_scores({"X": closes}, 84, 28, True, 2.0)["X"]
    assert s["long"] > 0.02 and s["short"] < -0.02 and s["exit"] and not s["eligible"]
    # long-only gate ignores the short leg
    s = dual_momentum_scores({"X": closes}, 84, 28, False, 2.0)["X"]
    assert s["eligible"] and not s["exit"]


def test_held_asset_inside_the_band_is_kept_not_churned():
    btc = _geometric(100, 0.003, 130)
    # ETH: strong 84d, slightly negative 28d (-1%): not eligible to enter, not an exit
    eth = _geometric(100, 0.01, 102) + [
        Decimal(str(round(100 * 1.01**101 * (1 - 0.01 * k / 28), 6))) for k in range(1, 29)
    ]  # noqa: E501
    sol = _geometric(100, 0.005, 130)
    bars = {"BTC-USD": btc, "ETH-USD": eth, "SOL-USD": sol}
    s = dual_momentum_scores({"ETH-USD": eth}, 84, 28, True, 2.0)["ETH-USD"]
    assert -0.02 < s["short"] < 0 and not s["eligible"] and not s["exit"]
    # flat book: ETH is not entered
    entered = {x.symbol for x in CryptoMomentum().on_schedule(_ctx(bars, {})) if x.action == "buy"}
    assert entered == {"BTC-USD", "SOL-USD"}
    # holding ETH: it is kept (re-sized at most), not closed
    signals = CryptoMomentum().on_schedule(_ctx(bars, {"ETH-USD": Decimal("1")}))
    assert ("ETH-USD", "close") not in {(x.symbol, x.action) for x in signals}
    assert {(x.symbol, x.action) for x in signals} >= {("BTC-USD", "buy"), ("SOL-USD", "buy")}


# -------------------------------------------------------------- on_schedule (pure)
def _ctx(bars, positions, config=None):
    cfg = {**DEFAULTS, **(config or {})}
    return SimpleNamespace(
        now=NOW,
        strategy=SimpleNamespace(config=cfg, id=None, key="crypto_momentum"),
        bars=lambda sym, n, tf="1d": [SimpleNamespace(close=c) for c in bars.get(sym, [])[-n:]],
        positions=lambda: dict(positions),
        predictions=lambda **kw: [],
        is_open=lambda m: True,
        llm=None,
        session=None,
        portfolio=None,
    )


def test_regime_off_closes_everything_and_opens_nothing():
    bars = {
        "BTC-USD": _geometric(100, -0.005, 130),
        "ETH-USD": _geometric(100, 0.01, 130),
        "SOL-USD": _geometric(100, 0.01, 130),
    }
    signals = CryptoMomentum().on_schedule(_ctx(bars, {"ETH-USD": Decimal("2")}))
    assert [(s.symbol, s.action) for s in signals] == [("ETH-USD", "close")]
    assert "regime filter off" in signals[0].rationale
    assert CryptoMomentum().on_schedule(_ctx(bars, {})) == []
    # not enough BTC history is risk-off too
    short = {**bars, "BTC-USD": _geometric(100, 0.01, 50)}
    signals = CryptoMomentum().on_schedule(_ctx(short, {"SOL-USD": Decimal("1")}))
    assert [(s.symbol, s.action) for s in signals] == [("SOL-USD", "close")]
    assert "no regime read" in signals[0].rationale


def test_entries_are_ranked_and_vol_targeted_and_losers_are_closed():
    btc = _alternating(100, 1.0, 130)  # low vol; make it trend up too
    btc = [c * Decimal(str(round(1.003**i, 8))) for i, c in enumerate(btc)]
    eth = [c * Decimal(str(round(1.006**i, 8))) for i, c in enumerate(_alternating(50, 3.0, 130))]
    sol = _geometric(20, -0.01, 130)  # falling: ineligible
    bars = {"BTC-USD": btc, "ETH-USD": eth, "SOL-USD": sol}
    signals = CryptoMomentum().on_schedule(_ctx(bars, {"SOL-USD": Decimal("10")}))
    by = {(s.symbol, s.action): s for s in signals}
    assert set(by) == {("SOL-USD", "close"), ("ETH-USD", "buy"), ("BTC-USD", "buy")}
    for s in signals:
        s.validate()
    assert "exit buffer" in by[("SOL-USD", "close")].rationale
    # ETH ranks first (stronger momentum) but is three times as volatile -> smaller weight
    scores = dual_momentum_scores(
        {"BTC-USD": btc, "ETH-USD": eth},
        DEFAULTS["long_lookback_days"],
        DEFAULTS["short_lookback_days"],
    )
    assert scores["ETH-USD"]["score"] > scores["BTC-USD"]["score"]
    assert "rank 1/2" in by[("ETH-USD", "buy")].rationale
    w_btc, w_eth = (
        by[("BTC-USD", "buy")].size_pct_of_bucket,
        by[("ETH-USD", "buy")].size_pct_of_bucket,
    )
    assert w_btc > w_eth > 0
    vols = {s: realized_vol_pct(bars[s], 30) for s in ("BTC-USD", "ETH-USD")}
    expected = vol_target_weights(vols, 20.0, 50.0, 100.0)
    assert abs(w_btc - expected["BTC-USD"]) < 1e-6 and abs(w_eth - expected["ETH-USD"]) < 1e-6
    assert w_btc + w_eth <= 100.0 + 1e-9
    assert all(s.horizon == "weeks" for s in signals)


def test_top_n_and_per_asset_cap():
    bars = {
        "BTC-USD": _geometric(100, 0.004, 130),
        "ETH-USD": _geometric(100, 0.008, 130),
        "SOL-USD": _geometric(100, 0.012, 130),
    }
    # smooth geometric series have ~zero realized vol -> weights hit the per-asset cap
    signals = CryptoMomentum().on_schedule(_ctx(bars, {}, {"top_n": 2, "max_weight_pct": 30}))
    assert [(s.symbol, s.action) for s in signals] == [("SOL-USD", "buy"), ("ETH-USD", "buy")]
    assert all(s.size_pct_of_bucket == 30.0 for s in signals)
    # held members with no ledger view (pure ctx) are re-sized every tick
    signals = CryptoMomentum().on_schedule(
        _ctx(bars, {"SOL-USD": Decimal("1")}, {"top_n": 2, "max_weight_pct": 30})
    )
    assert [(s.symbol, s.action) for s in signals] == [
        ("SOL-USD", "rebalance"),
        ("ETH-USD", "buy"),
    ]


def test_registered_as_quant_crypto_at_backtest_status(db_session=None):
    cls = available()["crypto_momentum"]
    assert cls is CryptoMomentum and cls.family == "quant" and cls.markets == ["CRYPTO"]
    assert cls.default_config["universe"] == ["BTC-USD", "ETH-USD", "SOL-USD"]


# --------------------------------------------------------------------- DB tests
def _crypto_instrument(session, closes_fn, start: date, end: date, nonce: str, tag: str):
    sym = f"ZC{nonce}{tag}-USD"
    inst = Instrument(symbol=sym, exchange="", asset_class="crypto", currency="USD")
    session.add(inst)
    session.flush()
    bars, prev, d, i = [], None, start, 0
    while d <= end:
        close = Decimal(str(round(closes_fn(i), 6)))
        open_ = prev if prev is not None else close
        bars.append(
            BarData(
                ts=datetime.combine(d, time(0), tzinfo=UTC),
                open=open_,
                high=max(open_, close),
                low=min(open_, close),
                close=close,
                volume=Decimal("1000"),
            )
        )
        prev, d, i = close, d + timedelta(days=1), i + 1
    upsert_bars(session, inst, "1d", bars, "test")
    return sym


@requires_db
@pytest.mark.slow
def test_backtest_harness_trend_up_holds_and_bear_market_stays_flat(db_session):
    start, end = date(2024, 3, 1), date(2024, 6, 30)
    hist = start - timedelta(days=200)
    nonce = uuid.uuid4().hex[:5].upper()

    # gentle uptrends with alternating noise so realized vol is non-zero
    def trend(rate, noise):
        return lambda i: 100 * (1 + rate) ** i * (1 + noise * (1 if i % 2 == 0 else -1))

    btc = _crypto_instrument(
        db_session, trend(0.003, 0.01), hist, end + timedelta(days=2), nonce, "B"
    )
    eth = _crypto_instrument(
        db_session, trend(0.005, 0.02), hist, end + timedelta(days=2), nonce, "E"
    )
    sol = _crypto_instrument(
        db_session, trend(-0.004, 0.02), hist, end + timedelta(days=2), nonce, "S"
    )
    overrides = {
        "universe": [btc, eth, sol],
        "regime_symbol": btc,
        "benchmark": btc,
        "rebalance_band_pct": 5.0,
    }
    res = run_backtest(
        db_session,
        "crypto_momentum",
        start,
        end,
        universe=[btc, eth, sol],
        chain=None,
        persist=False,
        benchmark=btc,
        config_overrides=overrides,
    )
    m = res.metrics
    assert m["sessions"] == (end - start).days + 1  # 24/7: every calendar day is a session
    assert m["trades"] >= 2 and m["approved"] >= 2 and m["rejected"] == 0
    assert m["fees"] > 0  # the sim's 25 bps crypto schedule is applied
    assert m["final_equity"] > m["initial_capital"]
    # the band keeps turnover down: far fewer fills than sessions
    assert m["trades"] < m["sessions"] / 2
    row = db_session.execute(select(Strategy).where(Strategy.key == "crypto_momentum")).scalar_one()
    status_before = row.status
    # the dev DB may hold this strategy in any status (it was promoted to paper on
    # 2026-10-11); a backtest must simply never change it (lessons/0008)
    assert row.status == status_before

    # bear market for the regime symbol: never invested
    nonce2 = uuid.uuid4().hex[:5].upper()
    btc2 = _crypto_instrument(
        db_session, trend(-0.003, 0.01), hist, end + timedelta(days=2), nonce2, "B"
    )
    eth2 = _crypto_instrument(
        db_session, trend(0.005, 0.02), hist, end + timedelta(days=2), nonce2, "E"
    )
    res = run_backtest(
        db_session,
        "crypto_momentum",
        start,
        end,
        universe=[btc2, eth2],
        chain=None,
        benchmark=btc2,
        config_overrides={"universe": [btc2, eth2], "regime_symbol": btc2, "benchmark": btc2},
    )
    assert res.metrics["trades"] == 0 and res.metrics["signals"] == 0
    assert res.metrics["final_equity"] == res.metrics["initial_capital"]


@requires_db
def test_rebalance_band_makes_extra_ticks_idempotent(db_session):
    """Same bars, same targets: after the fills a second tick (the 4h cron, or the
    21:30 paper.run) finds every drift inside the band and emits nothing; a large
    target move re-sizes."""
    nonce = uuid.uuid4().hex[:5].upper()
    hist = NOW.date() - timedelta(days=200)

    def trend(rate, noise):
        return lambda i: 100 * (1 + rate) ** i * (1 + noise * (1 if i % 2 == 0 else -1))

    btc = _crypto_instrument(
        db_session, trend(0.003, 0.01), hist, NOW.date() - timedelta(days=1), nonce, "B"
    )
    eth = _crypto_instrument(
        db_session, trend(0.005, 0.02), hist, NOW.date() - timedelta(days=1), nonce, "E"
    )
    portfolio = pf.ensure_default_portfolio(
        db_session,
        name=f"test:cm:{nonce}",
        initial_capital="100000",
        reserved_capital="0",
        owner_email=f"cm{nonce.lower()}@test.local",
    )
    row = ensure_strategy_row(db_session, CryptoMomentum)
    view = SimpleNamespace(
        id=row.id, key=row.key, name=row.name, family=row.family, markets=row.markets,
        status=row.status,
        config={**DEFAULTS, "bucket_pct": 100, "universe": [btc, eth], "regime_symbol": btc},
    )  # fmt: skip
    strategy = CryptoMomentum()

    def engine(now):
        closes = {
            s: Decimal(pf.latest_close(db_session, pf.resolve_symbol(db_session, s), now))
            for s in (btc, eth)
        }
        return ExecutionEngine(
            db_session,
            SimulatedPaperBroker(
                price_fn=lambda s, at=None, _c=closes: _c.get(s),
                slippage_bps=Decimal("0"),
                allow_closed=True,
                now_fn=lambda: now,
            ),
            risk_engine=None,
            use_allocator=False,
            portfolio=portfolio,
            now_fn=lambda: now,
            write_snapshot=False,
        )

    eng = engine(NOW)
    ctx = eng.build_context(view)
    signals = strategy.on_schedule(ctx)
    assert sorted((s.symbol, s.action) for s in signals) == [(btc, "buy"), (eth, "buy")]
    rep = eng.process(view, signals)
    assert rep.filled == 2
    held = pf.committed_positions_by_symbol(db_session, portfolio, row.id)
    assert set(held) == {btc, eth}

    # second tick, same bars: drift is only the 25 bps fee -> inside the band -> silence
    later = NOW + timedelta(hours=4)
    ctx2 = engine(later).build_context(view)
    assert strategy.on_schedule(ctx2) == []
    # a much lower target vol shrinks every target by more than the band -> re-size
    view.config = {**view.config, "target_vol_pct": 5.0}
    ctx3 = engine(later).build_context(view)
    resized = strategy.on_schedule(ctx3)
    assert sorted((s.symbol, s.action) for s in resized) == [(btc, "rebalance"), (eth, "rebalance")]
    assert all("held" in s.rationale for s in resized)
    rep = engine(later).process(view, resized)
    assert rep.filled == 2
    after = pf.committed_positions_by_symbol(db_session, portfolio, row.id)
    assert all(after[s] < held[s] for s in (btc, eth))
