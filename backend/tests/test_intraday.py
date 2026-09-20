"""Intraday engine support against live Postgres: known-at cutoff for 5m bars,
`run_intraday` dispatching only new bars with fills at the bar close, the flatten-by
rule and the structural leveraged holding limit (the engine closes even when the
strategy forgets), the intraday market-data service with a fake chain, the daily
proxy backtest (flat at every close, deterministic), and the pure session /
opening-range helpers.

Every test builds its own portfolio, instruments and strategy under a nonce inside
the rolled-back `db_session` (lessons/0008); clocks are pinned to a past US session
(Tuesday 2026-09-15, EDT: open 13:30 UTC, close 20:00 UTC) so nothing drifts."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sova.execution import intraday
from sova.execution import portfolio as pf
from sova.execution.engine import ExecutionEngine, known_close, sim_broker_from_bars
from sova.execution.registry import ensure_strategy_row, register
from sova.execution.strategy import CodeStrategy, SignalSpec
from sova.ingestion.marketdata.intraday_service import fetch_intraday_bars, fetch_window
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import AuditLog, Decision, Fill, Instrument, Order
from sova.providers.base import BarData
from tests.conftest import requires_db

pytestmark = requires_db

DAY = date(2026, 9, 15)  # Tuesday, EDT
SESSION = intraday.session_for_day("US", DAY)
OPEN, CLOSE = SESSION.open, SESSION.close
FIVE = timedelta(minutes=5)


def _t(hh: int, mm: int, day: date = DAY) -> datetime:
    """Wall time in New York on `day` -> UTC."""
    return datetime.combine(day, time(hh, mm), tzinfo=intraday.market_tz("US")).astimezone(UTC)


def _bar(ts, o, h, lo, c, v="100000"):
    return BarData(
        ts=ts, open=Decimal(str(o)), high=Decimal(str(h)), low=Decimal(str(lo)),
        close=Decimal(str(c)), volume=Decimal(v),
    )  # fmt: skip


def _daily(session, inst, closes: dict[date, str]):
    bars = [
        _bar(datetime.combine(d, time(4), tzinfo=UTC), c, c, c, c, "5000000")
        for d, c in closes.items()
    ]
    upsert_bars(session, inst, "1d", bars, "test")


def _setup(session, leveraged_constraints=None, capital="100000", reserve="0"):
    nonce = uuid.uuid4().hex[:6].upper()
    portfolio = pf.ensure_default_portfolio(
        session,
        name=f"test:{nonce}",
        initial_capital=capital,
        reserved_capital=reserve,
        owner_email=f"{nonce.lower()}@test.local",
    )
    und = Instrument(symbol=f"ZU{nonce}", exchange="TEST", asset_class="etf", currency="USD")
    lev = Instrument(
        symbol=f"ZL{nonce}",
        exchange="TEST",
        asset_class="etf",
        currency="USD",
        constraints=leveraged_constraints
        if leveraged_constraints is not None
        else {"leveraged": 3, "max_holding_days": 1, "underlying": f"ZU{nonce}"},
    )
    session.add_all([und, lev])
    session.flush()
    prev = mcal.sessions_between("US", DAY - timedelta(days=10), DAY - timedelta(days=1))[-3:]
    _daily(session, und, {d: "100" for d in prev})
    _daily(session, lev, {d: "50" for d in prev})
    return SimpleNamespace(nonce=nonce, portfolio=portfolio, und=und, lev=lev)


def _five_minute_bars(session, inst, series: list[tuple[int, int, str, str, str, str]]):
    """series: (hh, mm ET, open, high, low, close) stamped at the bar START."""
    bars = [_bar(_t(hh, mm), o, h, lo, c) for hh, mm, o, h, lo, c in series]
    upsert_bars(session, inst, "5m", bars, "test")
    return bars


def _engine(session, s, clock: dict, risk=None, **kw):
    engine = ExecutionEngine(
        session,
        broker=None,
        risk_engine=risk,
        use_allocator=False,
        portfolio=s.portfolio,
        now_fn=lambda: clock["t"],
        write_snapshot=False,
        mark_timeframes=("1d", "5m"),
        **kw,
    )
    engine.broker = sim_broker_from_bars(
        session, now_fn=engine.now, timeframes=("1d", "5m"), slippage_bps=Decimal(0)
    )
    return engine


def _strategy(nonce, und, lev, buy_on_first_bar=True, flat_by=None, sells=False):
    class T(CodeStrategy):
        key = f"itest_{nonce.lower()}"
        name = "intraday test strategy"
        family = "quant"
        default_config = {
            "bucket_pct": 100,
            "default_size_pct": 50,
            "asset_class": "etf",
            "universe": [und, lev],
        }
        calls: list[tuple[str, datetime, datetime]] = []

        def on_bar(self, ctx, symbol, bar):
            T.calls.append((symbol, bar.ts, ctx.now))
            if symbol != und:
                return []
            held = ctx.positions().get(lev, Decimal(0))
            if buy_on_first_bar and held == 0 and bar.ts == OPEN:
                return [SignalSpec(lev, "buy", 0.9, "hours", "first bar", size_pct_of_bucket=50)]
            if sells and held > 0 and bar.ts >= OPEN + 2 * FIVE:
                return [SignalSpec(lev, "close", 1.0, "hours", "strategy exit")]
            return []

    if flat_by:
        T.flat_by = flat_by
    return T


# ------------------------------------------------------------------ pure helpers
def test_session_clock_helpers():
    assert OPEN == datetime(2026, 9, 15, 13, 30, tzinfo=UTC)
    assert CLOSE == datetime(2026, 9, 15, 20, 0, tzinfo=UTC)
    assert intraday.session_for_day("US", date(2026, 9, 13)) is None  # Sunday
    sunday = datetime(2026, 9, 13, 18, 0, tzinfo=UTC)
    assert intraday.last_session("US", sunday).day == date(2026, 9, 11)
    assert intraday.next_session("US", sunday).day == date(2026, 9, 14)
    # inside a session: current == last == next
    mid = _t(11, 0)
    assert intraday.current_session("US", mid).day == DAY
    assert intraday.last_session("US", mid).day == DAY
    assert intraday.next_session("US", mid).day == DAY
    # after the close the next session is tomorrow
    assert intraday.next_session("US", _t(16, 30)).day == date(2026, 9, 16)
    assert SESSION.local("15:45") == _t(15, 45)
    # flatten deadline: flat_by, but never later than 15 minutes before the close
    assert intraday.flatten_deadline(SESSION, "15:45") == _t(15, 45)
    assert intraday.flatten_deadline(SESSION, None) == _t(15, 45)
    early = intraday.session_for_day("US", date(2026, 11, 27))  # half day, 13:00 ET close
    assert early.close == datetime(2026, 11, 27, 18, 0, tzinfo=UTC)
    assert intraday.flatten_deadline(early, "15:45") == early.close - timedelta(minutes=15)
    assert intraday.timeframe_span("5m") == FIVE and intraday.timeframe_span("1h").seconds == 3600
    with pytest.raises(ValueError):
        intraday.timeframe_span("2x")
    assert intraday.known_at(OPEN, "US", "5m") == OPEN + FIVE
    assert intraday.known_at(datetime.combine(DAY, time(4), tzinfo=UTC), "US", "1d") == CLOSE
    fri = _t(15, 0, date(2026, 9, 11))
    assert intraday.sessions_held("US", fri, _t(10, 0, date(2026, 9, 14))) == 1  # Fri -> Mon
    assert intraday.sessions_held("US", fri, _t(10, 0)) == 2  # Fri -> Tue
    assert intraday.sessions_held("US", _t(9, 40), _t(15, 0)) == 0  # same day


def test_opening_range_and_confirmation_rules():
    b0 = _bar(OPEN, 100, 100.5, 99.5, 100.2)
    b1 = _bar(OPEN + FIVE, 100.2, 100.9, 100.1, 100.8)
    b2 = _bar(OPEN + 2 * FIVE, 100.8, 100.85, 99.4, 99.6)
    assert intraday.opening_range([b1], OPEN) is None  # the range bar itself is missing
    rng = intraday.opening_range([b0, b1, b2], OPEN, minutes=5, timeframe="5m")
    assert (rng.high, rng.low, rng.bars) == (Decimal("100.5"), Decimal("99.5"), 1)
    # 1m bars: the five-minute range needs all five bars
    ones = [_bar(OPEN + timedelta(minutes=i), 100, 100 + i / 10, 99.9, 100) for i in range(4)]
    assert intraday.opening_range(ones, OPEN, minutes=5, timeframe="1m") is None
    ones.append(_bar(OPEN + timedelta(minutes=4), 100, 100.4, 99.9, 100))
    assert intraday.opening_range(ones, OPEN, minutes=5, timeframe="1m").high == Decimal("100.4")
    assert not intraday.confirms_direction(rng, b0, "long")  # cannot confirm its own range
    assert intraday.confirms_direction(rng, b1, "long")
    assert not intraday.confirms_direction(rng, b1, "short")
    wick = _bar(OPEN + FIVE, 100.2, 100.6, 100.1, 100.4)  # wick through, close inside
    assert not intraday.confirms_direction(rng, wick, "long", on="close")
    assert intraday.confirms_direction(rng, wick, "long", on="extreme")
    assert intraday.stop_hit(rng, b2, "long") and not intraday.stop_hit(rng, b1, "long")
    assert intraday.stop_hit(rng, b1, "short")  # traded up through the range high
    calm = _bar(OPEN + 2 * FIVE, 100.2, 100.4, 99.6, 99.7)  # stays inside the range
    assert not intraday.stop_hit(rng, calm, "short") and not intraday.stop_hit(rng, calm, "long")
    assert intraday.in_window(_t(9, 40), _t(9, 35), _t(11, 0))
    assert not intraday.in_window(_t(11, 5), _t(9, 35), _t(11, 0))


# ------------------------------------------------------------------ known-at cutoff
def test_intraday_bars_known_at_cutoff_is_ts_plus_span(db_session):
    s = _setup(db_session)
    _five_minute_bars(
        db_session,
        s.und,
        [(9, 30, 100, 100.5, 99.5, 100.2), (9, 35, 100.2, 100.9, 100.1, 100.8)],
    )
    clock = {"t": _t(9, 37)}
    engine = _engine(db_session, s, clock)
    row = ensure_strategy_row(db_session, _strategy(s.nonce, s.und.symbol, s.lev.symbol))
    ctx = engine.build_context(row, now=clock["t"])
    seen = ctx.bars(s.und.symbol, 10, "5m")
    assert [b.ts for b in seen] == [OPEN]  # the 09:35 bar is not known until 09:40
    ctx = engine.build_context(row, now=_t(9, 40))
    assert [b.ts for b in ctx.bars(s.und.symbol, 10, "5m")] == [OPEN, OPEN + FIVE]
    # marks follow the same rule: yesterday's daily close before the first 5m bar completes
    assert known_close(db_session, s.und.symbol, _t(9, 34), ("1d", "5m")) == Decimal("100")
    assert known_close(db_session, s.und.symbol, _t(9, 35), ("1d", "5m")) == Decimal("100.2")
    assert engine.mark(s.und.symbol, _t(9, 41)) == Decimal("100.8")
    assert engine.mark(s.und.symbol, _t(9, 39)) == Decimal("100.2")


# ------------------------------------------------------------------ run_intraday
def test_run_intraday_dispatches_new_bars_in_order_and_fills_at_bar_close(db_session):
    s = _setup(db_session)
    _five_minute_bars(
        db_session,
        s.und,
        [
            (9, 30, 100, 100.5, 99.5, 100.2),
            (9, 35, 100.2, 100.9, 100.1, 100.8),
            (9, 40, 100.8, 101, 100.6, 100.9),
            (9, 45, 100.9, 101.2, 100.8, 101.1),
        ],
    )
    _five_minute_bars(
        db_session,
        s.lev,
        [
            (9, 30, 50, 50.6, 49.4, 50.3),
            (9, 35, 50.3, 51.2, 50.2, 51.0),
            (9, 40, 51.0, 51.3, 50.8, 51.1),
            (9, 45, 51.1, 51.6, 51.0, 51.5),
        ],
    )
    T = _strategy(s.nonce, s.und.symbol, s.lev.symbol)
    row = ensure_strategy_row(db_session, T)
    clock = {"t": _t(9, 43)}
    engine = _engine(db_session, s, clock)

    rep = engine.run_intraday(row, now=clock["t"], timeframe="5m", impl=T())
    # bars known by 09:43: 09:30 (known 09:35) and 09:35 (known 09:40), for both symbols
    assert len(T.calls) == 4
    assert [c[1] for c in T.calls] == [OPEN, OPEN, OPEN + FIVE, OPEN + FIVE]  # time order
    assert all(now == ts + FIVE for _, ts, now in T.calls)  # ctx.now is the bar's close
    assert (rep.signals, rep.filled) == (1, 1)
    fill = db_session.get(Fill, rep.fill_ids[0])
    order = db_session.get(Order, rep.order_ids[0])
    # filled at the 09:30 bar's close time with the leveraged ETF's close known then (50.3)
    assert fill.filled_at == OPEN + FIVE and fill.price == Decimal("50.3")
    assert order.placed_at == OPEN + FIVE and order.status == "filled"
    # 100k bucket x 50% / 50.3 = 994 units
    assert fill.quantity == Decimal("994")
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id)[s.lev.symbol] == 994
    tick = db_session.execute(
        select(AuditLog).where(
            AuditLog.action == "strategy.intraday_tick", AuditLog.object_id == str(row.id)
        )
    ).scalar_one()
    assert tick.after["bars"] == 2 * 2 and tick.context["session_date"] == DAY.isoformat()

    # same clock again: nothing new
    rep2 = engine.run_intraday(row, now=clock["t"], timeframe="5m", impl=T())
    assert len(T.calls) == 4 and rep2.signals == 0
    # later: only the bars that became known since (09:40 and 09:45 -> known 09:45/09:50)
    rep3 = engine.run_intraday(row, now=_t(9, 51), timeframe="5m", impl=T())
    assert len(T.calls) == 8 and rep3.signals == 0
    assert "4 5m bars dispatched" in " ".join(rep3.notes)
    # outside a session nothing is dispatched
    rep4 = engine.run_intraday(row, now=_t(12, 0, date(2026, 9, 13)), timeframe="5m", impl=T())
    assert "no session" in rep4.notes[0]
    T.calls.clear()


def test_flat_by_closes_a_position_the_strategy_forgot(db_session):
    s = _setup(db_session)
    series = [(9, 30, 100, 100.5, 99.5, 100.2)] + [
        (15, mm, 101, 101.2, 100.8, 101) for mm in (30, 35, 40, 45, 50)
    ]
    _five_minute_bars(db_session, s.und, series)
    _five_minute_bars(
        db_session,
        s.lev,
        [(9, 30, 50, 50.6, 49.4, 50.3)]
        + [(15, mm, 52, 52.2, 51.8, 52) for mm in (30, 35, 40, 45, 50)],
    )
    T = _strategy(s.nonce, s.und.symbol, s.lev.symbol, flat_by="15:45")
    row = ensure_strategy_row(db_session, T)
    clock = {"t": _t(15, 41)}
    engine = _engine(db_session, s, clock)
    rep = engine.run_intraday(row, now=clock["t"], impl=T())
    assert rep.filled == 1  # the entry
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id)[s.lev.symbol] > 0
    # 15:47 ET: past flat_by -> the engine closes it although on_bar never sells
    rep = engine.run_intraday(row, now=_t(15, 47), impl=T())
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id) == {}
    closes = [
        db_session.get(Order, oid)
        for oid in rep.order_ids
        if db_session.get(Order, oid).side == "sell"
    ]
    assert len(closes) == 1 and closes[0].status == "filled"
    audits = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(closes[0].id), AuditLog.action == "order.flatten"
        )
    ).scalars().all()  # fmt: skip
    assert len(audits) == 1 and audits[0].after["reason"] == "flat_by 15:45"
    decision = db_session.get(Decision, closes[0].decision_id)
    assert any(c["check"] == "structural_close" for c in decision.risk_checks)
    fill = db_session.execute(select(Fill).where(Fill.order_id == closes[0].id)).scalar_one()
    assert fill.price == Decimal("52") and fill.filled_at == _t(15, 47)
    T.calls.clear()


def test_leveraged_max_holding_enforced_even_without_flat_by(db_session):
    s = _setup(db_session)  # ZL carries max_holding_days=1
    _five_minute_bars(db_session, s.und, [(9, 30, 100, 100.5, 99.5, 100.2)])
    _five_minute_bars(db_session, s.lev, [(9, 30, 50, 50.6, 49.4, 50.3), (15, 45, 52, 52, 52, 52)])
    T = _strategy(s.nonce, s.und.symbol, s.lev.symbol)  # no flat_by at all
    row = ensure_strategy_row(db_session, T)
    clock = {"t": _t(9, 40)}
    engine = _engine(db_session, s, clock)
    engine.run_intraday(row, now=clock["t"], impl=T())
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id)[s.lev.symbol] == 994
    # mid-session: nothing due
    assert engine.enforce_holding_limits(now=_t(15, 30)).signals == 0
    # inside the last 15 minutes: closed regardless of the strategy
    rep = engine.enforce_holding_limits(now=_t(15, 50))
    assert rep.signals == 1 and rep.filled == 1
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id) == {}
    order = db_session.get(Order, rep.order_ids[0])
    audit = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(order.id), AuditLog.action == "order.flatten"
        )
    ).scalar_one()
    assert "max_holding_days=1" in audit.after["reason"]
    # the risk engine was NOT consulted for the structural close ...
    decision = db_session.get(Decision, order.decision_id)
    assert {c["check"] for c in decision.risk_checks} >= {"structural_close", "position_available"}
    # ... and a lot carried over a session boundary is closed at the first open: open a
    # position today (09:40, priced off the 09:30 bar), then look at it tomorrow morning
    rep = engine.process(
        row, [SignalSpec(s.lev.symbol, "buy", 0.9, "hours", "carry", size_pct_of_bucket=50)],
        now=_t(9, 40),
    )  # fmt: skip
    assert rep.filled == 1
    nxt = intraday.next_session("US", CLOSE).day
    upsert_bars(db_session, s.lev, "5m", [_bar(_t(9, 30, nxt), 51, 51, 51, 51)], "test")
    rep = engine.enforce_holding_limits(now=_t(9, 36, nxt))  # 09:30 bar known at 09:35
    assert rep.filled == 1 and "held 1 session" in rep.notes[0]
    assert db_session.get(Fill, rep.fill_ids[0]).price == Decimal("51")
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id) == {}
    T.calls.clear()


def test_manual_positions_are_reported_not_closed(db_session):
    s = _setup(db_session)
    _five_minute_bars(db_session, s.lev, [(15, 45, 52, 52, 52, 52)])
    # a strategy-less (owner) position in the leveraged ETF
    pf.apply_fill_to_position(
        db_session, s.portfolio.id, None, s.lev.id, "buy", Decimal(10), Decimal(50), _t(9, 40)
    )
    engine = _engine(db_session, s, {"t": _t(15, 50)})
    rep = engine.enforce_holding_limits(now=_t(15, 50))
    assert rep.signals == 0 and "manual position" in rep.notes[0]


# ------------------------------------------------------------------ data service
class FakeChain:
    def __init__(self, bars_by_symbol):
        self._bars = bars_by_symbol
        self.last_source = None
        self.calls = []

    def get_bars(self, symbol, timeframe, start, end, asset_class="equity"):
        self.calls.append((symbol, timeframe, start, end))
        self.last_source = "fake"
        return self._bars.get(symbol, [])


def test_fetch_intraday_bars_upserts_into_bars_table(db_session):
    s = _setup(db_session)
    now = _t(10, 0)
    chain = FakeChain(
        {
            s.und.symbol: [
                _bar(OPEN, 100, 100.5, 99.5, 100.2),
                _bar(OPEN + FIVE, 100.2, 100.9, 100.1, 100.8),
            ]
        }
    )
    rep = fetch_intraday_bars(db_session, chain, [s.und.symbol, "ZZNOPE" + s.nonce], "5m", now=now)
    assert rep.written == {s.und.symbol: 2} and rep.sources[s.und.symbol] == "fake"
    assert rep.skipped == ["ZZNOPE" + s.nonce] and not rep.errors
    assert rep.start == OPEN - timedelta(minutes=5) and rep.end == now
    assert db_session.execute(select(func_bar_count(s.und.id))).scalar_one() == 2
    # re-fetch is idempotent (upsert)
    rep = fetch_intraday_bars(db_session, chain, [s.und.symbol], "5m", now=now)
    assert rep.written == {s.und.symbol: 2}
    assert db_session.execute(select(func_bar_count(s.und.id))).scalar_one() == 2
    with pytest.raises(ValueError):
        fetch_intraday_bars(db_session, chain, [s.und.symbol], "1d", now=now)
    # window helper: on a Sunday the last completed session (Friday) is fetched
    start, _ = fetch_window("US", datetime(2026, 9, 13, 12, 0, tzinfo=UTC))
    assert start.date() == date(2026, 9, 11)


def func_bar_count(instrument_id):
    from sqlalchemy import func

    from sova.models import Bar

    return (
        select(func.count(Bar.id))
        .where(Bar.instrument_id == instrument_id, Bar.timeframe == "5m")
        .scalar_subquery()
    )


# ------------------------------------------------------------------ daily proxy backtest


# ------------------------------------------------------------------ worker jobs
def test_intraday_jobs_register_and_guard(db_session, monkeypatch):
    from sova.worker import intraday_jobs

    class FakeScheduler:
        def __init__(self):
            self.jobs = {}

        def add_cron_job(self, key, cron, fn):
            self.jobs[key] = cron

        def start(self):
            pass

        def shutdown(self):
            pass

    sched = FakeScheduler()
    intraday_jobs.register_intraday_jobs(sched)
    assert sched.jobs == {
        "etf.brief": "46 13,14 * * 1-5",
        "etf.intraday": "*/5 13-20 * * 1-5",
        "etf.flatten": "45 19,20 * * 1-5",
    }
    sunday = datetime(2026, 9, 13, 15, 0, tzinfo=UTC)
    assert "US closed" in intraday_jobs.run_intraday_tick(db_session, now=sunday)["skipped"]
    assert "US closed" in intraday_jobs.run_flatten(db_session, now=sunday)["skipped"]
    # the other slot is 10:46 ET in summer and 08:46 in winter: not the brief's
    for hh in (8, 10):
        assert "morning slot" in intraday_jobs.run_briefs(db_session, now=_t(hh, 46))["skipped"]
    sunday = _t(9, 46, date(2026, 9, 13))  # the slot is right, the calendar says no
    assert "no session" in intraday_jobs.run_briefs(db_session, now=sunday)["skipped"]
    # only deployable strategies with intraday hooks are ticked; a 'backtest' row is idle
    s = _setup(db_session)
    T = _strategy(s.nonce, s.und.symbol, s.lev.symbol, flat_by="15:45")
    register(T)
    row = ensure_strategy_row(db_session, T)
    keys = {r.key for r, _ in intraday_jobs.intraday_strategies(db_session)}
    assert T.key not in keys
    row.status = "paper"
    db_session.flush()
    keys = {r.key for r, _ in intraday_jobs.intraday_strategies(db_session)}
    assert T.key in keys
    # the brief job only considers LLM-operated strategies (this one is code-only), so
    # with no LLM strategy deployed it reports that instead of building a provider.
    # Scoped to this test's strategy: unscoped, `force=True` ran the brief of every LIVE
    # LLM strategy in the dev DB - a real Bedrock call and paper orders on the live
    # portfolio inside the test transaction (ledger B37).
    live = intraday_jobs.intraday_strategies
    monkeypatch.setattr(
        intraday_jobs,
        "intraday_strategies",
        lambda session: [(r, i) for r, i in live(session) if r.key == T.key],
    )
    out = intraday_jobs.run_briefs(db_session, now=_t(8, 30), force=True)
    assert out == {"strategies": {}, "count": 0, "note": "no deployable LLM intraday strategies"}
    T.calls.clear()


def test_holding_limit_close_sells_only_what_is_held_and_cancels_the_pending_buy(db_session):
    """Verifier M5 repro: a 3x ETF held overnight plus a buy deferred to the next open.
    The structural close must sell exactly the held quantity (never held + pending: the
    oversized sell used to hit the ledger, roll the savepoint back and leave the ETF
    overnight) and cancel the pending buy."""
    s = _setup(db_session)
    _five_minute_bars(db_session, s.lev, [(9, 30, 50, 50.6, 49.4, 50.3)])
    T = _strategy(s.nonce, s.und.symbol, s.lev.symbol, buy_on_first_bar=False)
    row = ensure_strategy_row(db_session, T)
    clock = {"t": _t(9, 40)}
    engine = _engine(db_session, s, clock)
    buy = SignalSpec(s.lev.symbol, "buy", 0.9, "hours", "carry", size_pct_of_bucket=1)
    assert engine.process(row, [buy], now=_t(9, 40)).filled == 1
    held = pf.positions_by_symbol(db_session, s.portfolio, row.id)[s.lev.symbol]
    assert held > 0
    # after the close: the same buy again, deferred to the next open (status 'new')
    clock["t"] = _t(17, 0)
    engine.defer_when_closed = True
    rep = engine.process(row, [buy], now=_t(17, 0))
    assert rep.pending == 1
    pending_id = rep.order_ids[0]
    committed = pf.committed_positions_by_symbol(db_session, s.portfolio, row.id)[s.lev.symbol]
    assert committed > held
    # next morning, first known bar: max_holding_days=1 closes the carried lot
    nxt = intraday.next_session("US", CLOSE).day
    upsert_bars(db_session, s.lev, "5m", [_bar(_t(9, 30, nxt), 51, 51, 51, 51)], "test")
    clock["t"] = _t(9, 36, nxt)
    engine.defer_when_closed = False
    rep = engine.enforce_holding_limits(now=_t(9, 36, nxt))
    assert rep.filled == 1 and rep.cancelled == 1 and "held 1 session" in rep.notes[0]
    sell = db_session.get(Order, rep.order_ids[0])
    assert sell.side == "sell" and sell.quantity == held and sell.status == "filled"
    assert db_session.get(Fill, rep.fill_ids[0]).quantity == held
    assert pf.positions_by_symbol(db_session, s.portfolio, row.id) == {}
    assert pf.committed_positions_by_symbol(db_session, s.portfolio, row.id) == {}
    pending = db_session.get(Order, pending_id)
    assert pending.status == "cancelled" and pending.broker_order_id is None
    cancelled = db_session.execute(
        select(AuditLog).where(
            AuditLog.object_id == str(pending_id), AuditLog.action == "order.cancelled"
        )
    ).scalar_one()
    assert cancelled.after["reason"].startswith("flatten: max_holding_days=1")
    assert engine.fill_pending(row.key).order_ids == []  # nothing re-enters at the open
    T.calls.clear()
