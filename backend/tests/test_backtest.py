"""Backtest harness: no lookahead through ctx.bars or through marks (a symbol whose
first bar is t+1 cannot be priced at t+1's open), deterministic metrics on a
synthetic series, null baselines, 24/7-market fill timestamps, backtests row +
throwaway portfolio.

Bars are synthetic and stamped like vendors do (session start, 04:00 UTC for US);
symbols carry a nonce; the whole run lives inside the rolled-back db_session."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from sova.execution.backtest import run_backtest
from sova.execution.registry import register
from sova.execution.strategy import CodeStrategy, SignalSpec
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import (
    Backtest,
    Decision,
    Fill,
    Instrument,
    Order,
    Portfolio,
    PortfolioSnapshot,
)
from sova.providers.base import BarData
from tests.conftest import requires_db

pytestmark = requires_db

# 66 sessions: enough for the 60-session evidence gate, half the old six-month window (B37)
START, END = date(2024, 1, 2), date(2024, 4, 5)


def _sessions():
    return mcal.sessions_between("US", date(2023, 10, 1), date(2024, 4, 12))


def _window():
    return [d for d in _sessions() if START <= d <= END]


def _make_instrument(session, closes_fn, first_session: date | None = None):
    """Bars for every session in the window (from `first_session` on, when given):
    close = closes_fn(i), open = previous close."""
    sym = f"ZB{uuid.uuid4().hex[:6].upper()}"
    inst = Instrument(symbol=sym, exchange="TEST", asset_class="etf", currency="USD")
    session.add(inst)
    session.flush()
    bars, prev = [], None
    for i, d in enumerate(_sessions()):
        if first_session is not None and d < first_session:
            continue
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


@pytest.mark.slow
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


def test_symbol_whose_first_bar_is_tomorrow_cannot_be_priced_today(db_session):
    """Lookahead edge: a name lists mid-window. Yesterday's signal for it is executable
    at its first session's open, but no close is known yet — the naive `latest_close`
    (Bar.ts <= open, bars stamped at session start) would size it off that day's close.
    Strict marks make it 'no price' -> rejected; the next day's signal fills at the open."""
    early, _ = _make_instrument(db_session, lambda i: 100.0)
    window = _window()
    listing_day = window[20]
    late, late_bars = _make_instrument(db_session, lambda i: 200 + i, first_session=listing_day)
    asked_at: list[date] = []

    class WantsLate(CodeStrategy):
        family = "quant"
        default_config = {"asset_class": "etf"}

        def on_schedule(self, ctx):
            if late in ctx.positions():
                return []
            asked_at.append(ctx.now.date())
            return [
                SignalSpec(
                    late, "buy", 1.0, "days", "want the new listing", size_pct_of_bucket=50.0
                )
            ]

    cls = _register(WantsLate)
    res = run_backtest(
        db_session,
        cls.key,
        START,
        END,
        universe=[early, late],
        chain=None,
        persist=True,
        slippage_bps=Decimal("0"),
        benchmark=early,
    )
    portfolio = _persisted_portfolio(db_session, res)
    fill = db_session.execute(
        select(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == portfolio.id)
    ).scalar_one()
    after_listing = window[21]
    assert fill.filled_at.date() == after_listing  # not on the listing day itself
    assert fill.price == Decimal(late_bars[after_listing].open)
    decisions = (
        db_session.execute(
            select(Decision)
            .where(Decision.portfolio_id == portfolio.id)
            .order_by(Decision.resolved_at)
        )
        .scalars()
        .all()
    )
    assert [d.status for d in decisions] == ["rejected", "executed"]
    rejected = decisions[0]
    assert rejected.resolved_at.date() == listing_day
    assert any(c["check"] == "price_available" and not c["passed"] for c in rejected.risk_checks)
    assert res.metrics["rejected"] == 1 and res.metrics["filled"] == 1
    # signals before the listing were skipped (no bar to execute on), then asked once
    # more after the listing day's close, when the price was finally known
    assert asked_at[-1] == listing_day and listing_day in asked_at
    assert any("skipped" in n for n in res.notes)


def _make_crypto_instrument(session, closes_fn, start: date, end: date):
    """One bar per calendar day stamped 00:00 UTC (24/7 market, vendor convention)."""
    sym = f"ZB{uuid.uuid4().hex[:6].upper()}-USD"
    inst = Instrument(symbol=sym, exchange="", asset_class="crypto", currency="USD")
    session.add(inst)
    session.flush()
    bars, prev, d, i = [], None, start, 0
    while d <= end:
        close = Decimal(str(round(closes_fn(i), 4)))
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
    return sym, {b.ts.date(): b for b in bars}


def test_crypto_backtest_fills_at_the_next_bar_not_the_day_after(db_session):
    """24/7 market: a crypto bar stamped D-1 00:00 UTC becomes known at D 00:00, so the
    strategy decides at D 00:00 and the 'next session open' is the very next bar's own
    timestamp — D 00:00, the same instant — not the calendar's next open (D+1 00:00),
    which used to stamp fills a day after the decision at a price from a day before."""
    start, end = date(2024, 1, 2), date(2024, 2, 28)
    sym, by_date = _make_crypto_instrument(
        db_session, lambda i: 50 + (i % 5), start - timedelta(days=30), end + timedelta(days=2)
    )
    fired = {"done": False}

    class Once(CodeStrategy):
        family = "quant"
        markets = ["CRYPTO"]
        default_config = {"asset_class": "crypto"}

        def on_schedule(self, ctx):
            if fired["done"]:
                return []
            fired["done"] = True
            return [SignalSpec(sym, "buy", 1.0, "days", "once", size_pct_of_bucket=50.0)]

    cls = _register(Once)
    res = run_backtest(
        db_session,
        cls.key,
        start,
        end,
        universe=[sym],
        chain=None,
        persist=True,
        slippage_bps=Decimal("0"),
        benchmark=sym,
        config_overrides={"benchmark": sym},
    )
    sessions = mcal.sessions_between("CRYPTO", start, end)
    assert res.metrics["sessions"] == len(sessions) == (end - start).days + 1  # every day
    assert db_session.get(Backtest, res.backtest_id).universe["market"] == "CRYPTO"
    portfolio = _persisted_portfolio(db_session, res)
    fill = db_session.execute(
        select(Fill)
        .join(Order, Fill.order_id == Order.id)
        .where(Order.portfolio_id == portfolio.id)
    ).scalar_one()
    # decided at the close of the bar stamped Jan 1 (= Jan 2 00:00), filled at the open
    # of the bar stamped Jan 2 — the same instant, never a day later
    decision = db_session.execute(
        select(Decision).where(Decision.portfolio_id == portfolio.id)
    ).scalar_one()
    first_bar = by_date[sessions[0]]
    assert fill.filled_at == first_bar.ts == datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    assert decision.resolved_at == fill.filled_at
    assert fill.price == Decimal(first_bar.open)
    assert fill.fee > 0  # the sim's 25 bps crypto schedule applied
    snaps = (
        db_session.execute(
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.portfolio_id == portfolio.id)
            .order_by(PortfolioSnapshot.ts)
        )
        .scalars()
        .all()
    )
    assert len(snaps) == len(sessions)
    # session D is marked when its bar (stamped D-1) closes, at D 00:00
    assert snaps[0].ts == datetime(2024, 1, 2, 0, 0, tzinfo=UTC)
    assert snaps[1].ts == datetime(2024, 1, 3, 0, 0, tzinfo=UTC)
    assert snaps[1].cash < snaps[0].cash  # the fill shows up from the next mark on


# ------------------------------------------------------------------ promotion gate
def _silent(sym):
    class Silent(CodeStrategy):
        family = "quant"
        default_config = {"universe": [sym], "asset_class": "etf"}

    return _register(Silent)


@pytest.mark.slow
def test_runs_without_evidence_are_degraded_and_block_promotion(db_session):
    """Verifier M4: a 0-signal run (or one over a universe symbol with no bars, or too
    few sessions) used to be written 'succeeded' and passed `sova paper promote`.
    Now it is 'degraded' with metrics.gate_reasons and `promotion_blockers` refuses it."""
    from sova.execution.backtest import latest_backtest, promotion_blockers
    from sova.models import AuditLog

    sym, _ = _make_instrument(db_session, lambda i: 100 + 0.5 * i)
    cls = _silent(sym)
    res = run_backtest(db_session, cls.key, START, END, universe=[sym], chain=None, min_sessions=60)
    assert res.status == "degraded" and res.metrics["trades"] == 0
    assert res.metrics["gate_reasons"] == ["no trades"] and res.metrics["gate_min_sessions"] == 60
    assert any(n.startswith("degraded") for n in res.notes)
    row = db_session.get(Backtest, res.backtest_id)
    assert row.status == "degraded" and row.metrics["gate_reasons"] == ["no trades"]
    assert latest_backtest(db_session, row.strategy_id).id == row.id
    assert promotion_blockers(row) == ["latest backtest status 'degraded'", "no trades"]
    actions = {
        a.action
        for a in db_session.execute(
            select(AuditLog).where(AuditLog.object_id == str(row.id))
        ).scalars()
    }
    assert actions == {"backtest.degraded"}
    assert promotion_blockers(None) == ["no backtests row"]

    # a universe symbol with no bars at all
    ghost = f"ZG{uuid.uuid4().hex[:6].upper()}"
    kw = dict(chain=None, benchmark=sym, config_overrides={"benchmark": sym}, seed=7)
    res2 = run_backtest(db_session, "null_random", START, END, universe=[sym, ghost], **kw)
    assert res2.status == "degraded" and f"no bars: {ghost}" in res2.metrics["gate_reasons"]

    # too few sessions for the configured minimum
    res3 = run_backtest(
        db_session, "null_random", date(2024, 1, 2), date(2024, 1, 31), universe=[sym],
        min_sessions=60, **kw,
    )  # fmt: skip
    assert res3.status == "degraded"
    assert res3.metrics["gate_reasons"] == [f"sessions {res3.metrics['sessions']} < 60"]

    # evidence: trades, bars for every symbol, enough sessions -> succeeded, gate clear
    good = run_backtest(
        db_session, "null_random", START, END, universe=[sym], min_sessions=60, **kw
    )
    assert good.status == "succeeded" and good.metrics["gate_reasons"] == []
    good_row = db_session.get(Backtest, good.backtest_id)
    assert good_row.status == "succeeded" and promotion_blockers(good_row) == []
    # the gate judges the LATEST row: a degraded re-run after a good one blocks again
    again = run_backtest(db_session, "null_random", START, END, universe=[sym, ghost], **kw)
    latest = latest_backtest(db_session, good_row.strategy_id)
    assert latest.id == again.backtest_id and promotion_blockers(latest)


@pytest.mark.slow
def test_paper_promote_refuses_a_degraded_row_unless_forced(
    db_session, monkeypatch, capsys, private_strategy
):
    """`sova paper promote <key>` reads the latest backtests row, prints it, refuses
    when the gate is not clear and needs --force (audited as strategy.promote_forced)
    to override; demotion / pausing needs no evidence."""
    import contextlib

    import sova.cli as cli
    from sova.models import AuditLog, Strategy
    from sova.strategies.null_baselines import RandomDirection

    sym, _ = _make_instrument(db_session, lambda i: 100 + 0.5 * i)
    cls = _silent(sym)
    res = run_backtest(db_session, cls.key, START, END, universe=[sym], chain=None, min_sessions=60)
    assert res.status == "degraded"

    @contextlib.contextmanager
    def scope():  # the CLI's session_scope commits; here the fixture rolls back instead
        yield db_session

    monkeypatch.setattr(cli, "session_scope", scope)
    row = db_session.execute(select(Strategy).where(Strategy.key == cls.key)).scalar_one()
    assert row.status == "backtest"

    assert cli.main(["paper", "promote", cls.key]) == 1
    out = capsys.readouterr().out
    assert "refused" in out and "no trades" in out and "status 'degraded'" in out
    assert str(res.backtest_id) in out and "trades=0" in out  # the row and metrics it judged
    assert row.status == "backtest"
    forced = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(row.id), AuditLog.action == "strategy.promote_forced"
        )
    ).scalars().all()  # fmt: skip
    assert forced == []

    assert cli.main(["paper", "promote", cls.key, "--force"]) == 0
    out = capsys.readouterr().out
    assert "overridden with --force" in out and f"{cls.key}: backtest -> paper" in out
    assert row.status == "paper"
    forced = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(row.id), AuditLog.action == "strategy.promote_forced"
        )
    ).scalar_one()  # fmt: skip
    assert forced.after["blockers"] == ["latest backtest status 'degraded'", "no trades"]
    assert forced.after["backtest_id"] == str(res.backtest_id)
    changed = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(row.id), AuditLog.action == "strategy.status_changed"
        )
    ).scalar_one()  # fmt: skip
    assert changed.after["forced"] is True and changed.after["backtest_status"] == "degraded"

    # pausing needs no evidence; a clean row promotes without --force
    assert cli.main(["paper", "promote", cls.key, "--to", "paused"]) == 0
    assert row.status == "paused"
    good_sym, _ = _make_instrument(db_session, lambda i: 100 + 3 * ((i * 7919) % 13 - 6) / 10)
    # a private copy of null_random: promoting the registered key would UPDATE (lock) the
    # live `strategies` row the worker reads
    nr_key = private_strategy(RandomDirection)
    good = run_backtest(
        db_session, nr_key, START, END, universe=[good_sym], chain=None,
        benchmark=good_sym, config_overrides={"benchmark": good_sym}, seed=7, min_sessions=60,
    )  # fmt: skip
    assert good.status == "succeeded"
    assert cli.main(["paper", "promote", nr_key]) == 0
    capsys.readouterr()
    nr = db_session.execute(select(Strategy).where(Strategy.key == nr_key)).scalar_one()
    assert nr.status == "paper"
