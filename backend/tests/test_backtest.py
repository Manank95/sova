"""Backtest harness: no lookahead through ctx.bars, deterministic metrics on a
synthetic series, null baselines, backtests row + throwaway portfolio.

Bars are synthetic and stamped like vendors do (session start, 04:00 UTC for US);
symbols carry a nonce; the whole run lives inside the rolled-back db_session."""

import uuid
from datetime import UTC, date, datetime, time
from decimal import Decimal

import pytest
from sqlalchemy import select

from sova.execution.backtest import run_backtest
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import Backtest, Fill, Instrument, Order, Portfolio, PortfolioSnapshot
from sova.providers.base import BarData
from tests.conftest import requires_db

pytestmark = requires_db

START, END = date(2024, 1, 2), date(2024, 6, 28)


def _sessions():
    return mcal.sessions_between("US", date(2023, 10, 1), date(2024, 7, 5))


def _window():
    return [d for d in _sessions() if START <= d <= END]


def _make_instrument(session, closes_fn):
    """Bars for every session in the window: close = closes_fn(i), open = previous close."""
    sym = f"ZB{uuid.uuid4().hex[:6].upper()}"
    inst = Instrument(symbol=sym, exchange="TEST", asset_class="etf", currency="USD")
    session.add(inst)
    session.flush()
    bars, prev = [], None
    for i, d in enumerate(_sessions()):
        close = Decimal(str(round(closes_fn(i), 4)))
        open_ = prev if prev is not None else close
        bars.append(
            BarData(
                ts=datetime.combine(d, time(4), tzinfo=UTC),
                open=open_,
                high=max(open_, close),
                low=min(open_, close),
                close=close,
                volume=Decimal("5000000"),
            )
        )
        prev = close
    upsert_bars(session, inst, "1d", bars, "test")
    return sym, {b.ts.date(): b for b in bars}


def _register(cls):
    cls.key = f"bt_{uuid.uuid4().hex[:8]}"
    return register(cls)


def _persisted_portfolio(session, result):
    name = session.get(Backtest, result.backtest_id).params["persisted_portfolio"]
    return session.execute(select(Portfolio).where(Portfolio.name == name)).scalar_one()


def test_context_bars_cannot_see_past_the_session_close(db_session):
    sym, by_date = _make_instrument(db_session, lambda i: 100 + 0.5 * i)
    seen: list[tuple[datetime, date | None, int]] = []

    class Peek(CodeStrategy):
        family = "quant"
        default_config = {"universe": [sym], "asset_class": "etf"}

        def on_schedule(self, ctx):
            bars = ctx.bars(sym, 100000, "1d")  # ask for everything there is
            seen.append((ctx.now, bars[-1].ts.date() if bars else None, len(bars)))
            for b in bars:  # any bar whose close is after `now` would be a leak
                assert mcal.bar_close_time("US", b.ts) <= ctx.now
            return []

    cls = _register(Peek)
    run_backtest(db_session, cls.key, START, END, universe=[sym], chain=None)
    window = _window()
    assert len(seen) == len(window)
    for (now, last, count), day in zip(seen, window, strict=True):
        assert now.date() == day  # ctx.now is that session's close
        assert last == day  # today's bar is known after the close ...
        assert count < len(by_date)  # ... but the future is not
    counts = [c for _, _, c in seen]
    # the cutoff advances one bar per session
    assert all(b - a == 1 for a, b in zip(counts[:-1], counts[1:], strict=True))


def test_buy_and_hold_metrics_are_deterministic_and_exact(db_session):
    sym, by_date = _make_instrument(db_session, lambda i: 100 + 0.5 * i)
    kwargs = dict(
        universe=[sym],
        chain=None,
        benchmark=sym,
        slippage_bps=Decimal("5"),
        config_overrides={"benchmark": sym},
    )
    a = run_backtest(db_session, "null_buy_hold", START, END, **kwargs)
    b = run_backtest(db_session, "null_buy_hold", START, END, **kwargs)
    assert a.metrics == b.metrics
    window = _window()
    first_close = Decimal(by_date[window[0]].close)
    fill_px = Decimal(by_date[window[1]].open) * (1 + Decimal("0.0005"))
    # sized at the first close off 100k less a 10 bps buffer, filled at next open + 5 bps
    qty = int((Decimal("100000") / (1 + Decimal("0.001"))) / first_close)
    cash = Decimal("100000") - qty * fill_px
    expected_final = cash + qty * Decimal(by_date[window[-1]].close)
    assert a.metrics["trades"] == 1 and a.metrics["sessions"] == len(window)
    assert abs(Decimal(str(a.metrics["final_equity"])) - expected_final) < Decimal("0.01")
    assert a.metrics["total_return_pct"] == pytest.approx(
        float((expected_final / Decimal("100000") - 1) * 100), abs=1e-3
    )
    assert a.metrics["max_drawdown_pct"] == pytest.approx(0.0, abs=1e-6)  # monotone series
    assert a.metrics["sharpe"] > 3  # steady uptrend
    bh = a.metrics["baselines"]["buy_hold"]
    assert bh["total_return_pct"] == pytest.approx(
        float((Decimal(by_date[window[-1]].close) / first_close - 1) * 100), abs=1e-3
    )
    assert "sharpe_vs_buy_hold" in a.metrics and "sharpe_vs_random" in a.metrics
    assert a.metrics["execution"] == "next_session_open"


def test_null_baselines_and_backtests_row(db_session):
    sym, _ = _make_instrument(db_session, lambda i: 100 + 3 * ((i * 7919) % 13 - 6) / 10)
    kw = dict(universe=[sym], chain=None, benchmark=sym, config_overrides={"benchmark": sym})
    r1 = run_backtest(db_session, "null_random", START, END, seed=7, **kw)
    r2 = run_backtest(db_session, "null_random", START, END, seed=7, **kw)
    assert r1.metrics == r2.metrics and r1.metrics["trades"] > 2
    r3 = run_backtest(db_session, "null_random", START, END, seed=8, **kw)
    assert (
        r3.metrics["baselines"]["random"]["days_long"]
        != r1.metrics["baselines"]["random"]["days_long"]
    )
    row = db_session.get(Backtest, r1.backtest_id)
    assert row.status == "succeeded" and row.universe["symbols"] == [sym]
    assert row.metrics["sessions"] == r1.metrics["sessions"] and row.params["seed"] == 7
    assert row.period_start.date() == START and row.period_end.date() == END
    assert row.params["persisted_portfolio"] is None

    # throwaway portfolio is rolled back unless persist=True: exactly one bt: row appears
    def bt_names():
        return {
            p.name
            for p in db_session.execute(
                select(Portfolio).where(Portfolio.name.like("bt:null_random:%"))
            ).scalars()
        }

    before = bt_names()
    kept = run_backtest(db_session, "null_random", START, END, seed=7, persist=True, **kw)
    new_names = bt_names() - before
    assert len(new_names) == 1
    persisted = _persisted_portfolio(db_session, kept)
    assert persisted.name in new_names
    snaps = (
        db_session.execute(
            select(PortfolioSnapshot).where(PortfolioSnapshot.portfolio_id == persisted.id)
        )
        .scalars()
        .all()
    )
    assert len(snaps) == kept.metrics["sessions"]
    assert all(snap.cash >= 0 for snap in snaps)  # slippage buffer keeps cash non-negative


def test_momentum_strategy_runs_through_the_harness(db_session):
    up, _ = _make_instrument(db_session, lambda i: 100 + 1.0 * i)
    flat, _ = _make_instrument(db_session, lambda i: 100 + (i % 3) * 0.1)
    down, _ = _make_instrument(db_session, lambda i: 300 - 0.8 * i)
    res = run_backtest(
        db_session,
        "baseline_momentum",
        START,
        END,
        universe=[up, flat, down],
        chain=None,
        benchmark=up,
        config_overrides={"lookback_days": 40, "skip_days": 5, "top_n": 1, "benchmark": up},
    )
    m = res.metrics
    assert m["trades"] >= 1 and m["approved"] >= 1
    assert m["total_return_pct"] > 0
    # top-1 of a rising name tracks (slightly below, after slippage) buy & hold
    assert m["total_return_pct"] <= m["baselines"]["buy_hold"]["total_return_pct"] + 0.01
    assert db_session.get(Backtest, res.backtest_id).strategy_id is not None


def test_backtest_rejects_empty_window_and_unknown_strategy(db_session):
    sym, _ = _make_instrument(db_session, lambda i: 100.0)
    with pytest.raises(KeyError):
        run_backtest(db_session, "does_not_exist", START, END, universe=[sym], chain=None)
    with pytest.raises(ValueError):
        run_backtest(
            db_session,
            "null_buy_hold",
            date(2024, 1, 6),
            date(2024, 1, 7),
            universe=[sym],
            chain=None,
        )


def test_signals_execute_at_next_session_open(db_session):
    sym, by_date = _make_instrument(db_session, lambda i: 50 + (i % 5))
    fired = {"done": False}

    class Once(CodeStrategy):
        family = "quant"
        default_config = {"asset_class": "etf"}

        def on_schedule(self, ctx):
            if fired["done"]:
                return []
            fired["done"] = True
            return [SignalSpec(sym, "buy", 1.0, "days", "once", size_pct_of_bucket=100.0)]

    cls = _register(Once)
    res = run_backtest(
        db_session,
        cls.key,
        START,
        END,
        universe=[sym],
        chain=None,
        persist=True,
        slippage_bps=Decimal("0"),
    )
    window = _window()
    portfolio = _persisted_portfolio(db_session, res)
    fill = db_session.execute(
        select(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == portfolio.id)
    ).scalar_one()
    assert fill.price == Decimal(by_date[window[1]].open)  # not the first session's close
    assert fill.filled_at.date() == window[1]
