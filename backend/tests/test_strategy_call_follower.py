"""call_follower (paper learning mode): pure helpers (long-only expression through
proxy / inverse maps, stop / target / entry-limit rules, exact partial-sale sizing,
per-call P&L attribution from fills) and the DB-backed flow on SYNTHETIC predictions:
one position per call and never twice (schedule and event paths), the fixed notional,
horizon-end close, a `down` call through an inverse instrument, not-expressible
accounting, a risk rejection recorded once, retrodiction / neutral / baseline agents
ignored, the daily-picks style entry-limit / stop / target path, `add` vs `skip` and the
caps, leveraged targets (session only, engine flatten attributed to the call), the
foreign-currency fail-closed path, and the report numbers.

Every DB test owns a nonce'd portfolio, instruments, agents and predictions inside the
rolled-back `db_session` (lessons/0008); the engine clock is pinned and bars are built
relative to it. No network, no model calls."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sova.execution import portfolio as pf
from sova.execution.engine import ExecutionEngine
from sova.execution.registry import available, ensure_strategy_row
from sova.ingestion.marketdata.service import upsert_bars
from sova.knowledge import calendar as mcal
from sova.models import (
    Agent,
    Allocation,
    AuditLog,
    Decision,
    Event,
    Instrument,
    Prediction,
    PredictionEvidence,
    Signal,
)
from sova.providers.base import BarData
from sova.providers.broker.sim import SimulatedPaperBroker
from sova.risk.engine import RiskEngine
from sova.strategies.call_follower import (
    DEFAULTS,
    KEY,
    SKIP_ACTION,
    CallFollower,
    _excluded,
    attribute_fills,
    entry_limit_ok,
    expression_coverage,
    follow_report,
    format_coverage,
    format_report,
    level_reason,
    resolve_expression,
    sell_pct,
)
from tests.conftest import requires_db


@pytest.fixture(autouse=True)
def _own_strategy_row(private_strategy, monkeypatch):
    """Every test here runs on its own `strategies` row (a per-test key), not the live
    `call_follower` row: several flip status or config, and an UPDATE of the live row
    inside the test transaction blocks - or is blocked by - the running worker."""
    import sova.strategies.call_follower as module

    monkeypatch.setitem(globals(), "KEY", private_strategy(CallFollower, module))


T0 = datetime(2026, 6, 10, 21, 0, tzinfo=UTC)  # Wednesday, after the US close
T_OPEN = datetime(2026, 6, 10, 15, 0, tzinfo=UTC)  # Wednesday, US session open
D = Decimal


# ------------------------------------------------------------------ pure helpers
def _info(rows: dict[str, tuple[str, dict]]):
    return lambda s: {"asset_class": rows[s][0], "constraints": rows[s][1]} if s in rows else None


def test_resolve_expression_direct_proxy_inverse_and_not_expressible():
    info = _info(
        {
            "QQQ": ("etf", {}),
            "PSQ": ("etf", {"direction": "bear"}),
            "SOXX": ("etf", {}),
            "SOXS": ("etf", {"leveraged": 3, "max_holding_days": 1}),
            "BZ=F": ("future", {}),
            "BNO": ("etf", {}),
            "^NSEI": ("index", {}),
            "USDINR=X": ("forex", {}),
            "UUP": ("etf", {}),
            "XLE": ("etf", {}),
        }
    )
    cfg = {
        **DEFAULTS,
        "proxy_map": {"BZ=F": "BNO", "ES=F": "SPY"},
        "inverse_map": {"QQQ": "PSQ", "SOXX": "SOXS", "SPY": "SH"},
        "entity_proxy": {"US Dollar": "UUP"},
    }
    e = resolve_expression("QQQ", None, "up", cfg, info)
    assert (e.target, e.via, e.leverage) == ("QQQ", "direct", 1.0)
    e = resolve_expression("QQQ", None, "down", cfg, info)
    assert (e.target, e.via) == ("PSQ", "inverse")
    e = resolve_expression("BZ=F", None, "up", cfg, info)
    assert (e.target, e.via) == ("BNO", "proxy")
    e = resolve_expression("SOXX", None, "down", cfg, info)
    assert (e.target, e.leverage) == ("SOXS", 3.0)
    assert (
        resolve_expression("SOXX", None, "down", {**cfg, "allow_leveraged": False}, info).target
        is None
    )
    # no inverse for a future, an ETF without a mapping, an index / FX pair without a proxy
    for sym, direction, needle in [
        ("BZ=F", "down", "no inverse_map entry"),
        ("XLE", "down", "long-only"),
        ("^NSEI", "up", "index with no proxy_map"),
        ("USDINR=X", "up", "forex with no proxy_map"),
        ("QQQ", "neutral", "no long-only expression"),
    ]:
        e = resolve_expression(sym, None, direction, cfg, info)
        assert e.target is None and needle in e.reason, (sym, e.reason)
    # a mapped target that is not seeded is never invented
    e = resolve_expression("ES=F", None, "up", cfg, info)
    assert e.target is None and "not a seeded instrument" in e.reason
    # entity-level calls go through entity_proxy
    assert resolve_expression(None, "US Dollar", "up", cfg, info).target == "UUP"
    e = resolve_expression(None, "Copper", "up", cfg, info)
    assert e.target is None and "entity_proxy" in e.reason


def test_level_reason_follows_the_call_direction_and_the_trigger():
    stop, tgt = D("97"), D("105")
    assert level_reason("up", stop, tgt, D("101"), D("96"), D("99")) is None  # close trigger
    assert "stop" in level_reason("up", stop, tgt, D("101"), D("96"), D("99"), "touch")
    assert "stop" in level_reason("up", stop, tgt, D("99"), D("96"), D("97"))
    assert "target" in level_reason("up", stop, tgt, D("106"), D("100"), D("105"))
    assert "target" in level_reason("up", stop, tgt, D("106"), D("100"), D("101"), "touch")
    # a down call is stopped ABOVE and reaches its target BELOW
    assert "stop" in level_reason("down", D("103"), D("95"), D("104"), D("100"), D("103.5"))
    assert "target" in level_reason("down", D("103"), D("95"), D("100"), D("94"), D("94.5"))
    assert level_reason("down", D("103"), D("95"), D("102"), D("96"), D("100")) is None
    assert level_reason("up", None, None, D("1"), D("1"), D("1")) is None


def test_entry_limit_and_exact_partial_sale_sizing():
    assert entry_limit_ok("up", D("100"), D("100.4"), 0.5)[0]
    ok, why = entry_limit_ok("up", D("100"), D("101"), 0.5)
    assert not ok and "above the entry limit" in why
    assert entry_limit_ok("down", D("100"), D("99.6"), 0.5)[0]
    assert not entry_limit_ok("down", D("100"), D("99"), 0.5)[0]
    assert entry_limit_ok("up", None, D("5"), 0.5)[0]
    # the engine floors bucket x pct / price to the step: the pct must give back qty exactly
    for qty, price, bucket, step in [
        (D("10"), D("100"), D("20000"), D("0.0001")),
        (D("3.0303"), D("330.07"), D("19646.45"), D("0.0001")),
        (D("7"), D("143.2"), D("9823.23"), D("1")),
    ]:
        pct = sell_pct(qty, price, bucket, step)
        units = bucket * D(str(pct)) / 100 / price
        floored = (units // step) * step
        assert floored == qty, (qty, floored)
    assert sell_pct(D("10"), D("100"), D("500"), D("1")) is None  # would exceed 100% of bucket
    assert sell_pct(D("10"), D("100"), D("0"), D("1")) is None


def test_attribute_fills_per_call_with_tagged_and_untagged_sells():
    a, b = uuid.uuid4(), uuid.uuid4()
    fills = [
        {"side": "buy", "qty": D("10"), "price": D("100"), "fee": D("1"), "prediction_id": a},
        {"side": "buy", "qty": D("10"), "price": D("110"), "fee": D("1"), "prediction_id": b},
        # b's own exit closes b's lot although a's is older
        {"side": "sell", "qty": D("10"), "price": D("120"), "fee": D("2"), "prediction_id": b},
        # an untagged sell (engine flatten) is FIFO: half of a
        {"side": "sell", "qty": D("5"), "price": D("90"), "fee": D("1"), "prediction_id": None},
    ]
    out = attribute_fills(fills)
    assert out[b].realized == D("100") and out[b].fees == D("3") and out[b].closed
    assert out[a].realized == D("-50") and out[a].fees == D("2")
    assert out[a].open_qty == D("5") and out[a].open_cost == D("500") and not out[a].closed
    assert set(out) == {a, b}


def test_registered_defaults_and_baseline_exclusion():
    cls = available()[KEY]
    assert cls is CallFollower and cls.family == "ai"
    assert "prediction.registered" in cls.subscribes_to
    assert not getattr(cls, "advisory", False) and not getattr(cls, "uses_llm", False)
    assert DEFAULTS["min_confidence"] is None and DEFAULTS["notional_per_call"] == 1000.0
    for key in ("forecast.persistence", "forecast.timesfm", "etf_direction.null_gap"):
        assert _excluded(key, DEFAULTS)
    for key in DEFAULTS["agents"]:
        assert not _excluded(key, DEFAULTS)


def test_default_maps_only_name_seeded_tradable_instruments():
    import yaml

    from sova.knowledge.seed_loader import SEED_DIR

    seeded = {
        i["symbol"]: i
        for i in yaml.safe_load((SEED_DIR / "instruments.yaml").read_text())["instruments"]
    }
    targets = (
        set(DEFAULTS["proxy_map"].values())
        | set(DEFAULTS["inverse_map"].values())
        | set(DEFAULTS["entity_proxy"].values())
    )
    for sym in targets:
        assert sym in seeded, f"{sym} is mapped but not in instruments.yaml"
        assert seeded[sym]["asset_class"] in DEFAULTS["tradable_asset_classes"], sym
    # unleveraged inverse funds carry no holding limit; the 3x ones do
    for sym in ("SH", "PSQ", "RWM", "EUM", "TBF"):
        c = seeded[sym].get("constraints") or {}
        assert "leveraged" not in c and "max_holding_days" not in c and c["direction"] == "bear"
    assert seeded["SOXS"]["constraints"]["max_holding_days"] == 1


# ------------------------------------------------------------------ DB fixtures
def _sessions_before(as_of: datetime, n: int) -> list[date]:
    days = mcal.sessions_between("US", as_of.date() - timedelta(days=40), as_of.date())
    known = [
        d
        for d in days
        if mcal.bar_close_time("US", datetime.combine(d, time(4), tzinfo=UTC)) <= as_of
    ]
    return known[-n:]


def _bars(session, inst: Instrument, closes_by_day: dict[date, Decimal], opens=None) -> None:
    rows = [
        BarData(
            ts=datetime.combine(d, time(4), tzinfo=UTC),
            open=D(str((opens or {}).get(d, c))),
            high=D(str(c)),
            low=D(str(c)),
            close=D(str(c)),
            volume=D("5000000"),
        )
        for d, c in sorted(closes_by_day.items())
    ]
    upsert_bars(session, inst, "1d", rows, "test")


class _Fixture:
    def __init__(self, session, as_of: datetime = T0):
        self.session = session
        self.as_of = as_of
        self.nonce = uuid.uuid4().hex[:6].upper()
        self.portfolio = pf.ensure_default_portfolio(
            session,
            name=f"test:cf:{self.nonce}",
            initial_capital="100000",
            reserved_capital="0",
            owner_email=f"cf{self.nonce.lower()}@test.local",
        )
        self.etf = self.inst(f"ZC{self.nonce}", "etf")
        self.inv = self.inst(f"ZI{self.nonce}", "etf", constraints={"direction": "bear"})
        self.other = self.inst(f"ZO{self.nonce}", "etf")
        self.fut = self.inst(f"ZC{self.nonce}=F", "future", bars=False)
        self.agent = self.make_agent("synth")
        self.row = ensure_strategy_row(session, CallFollower)
        self.config = {
            **DEFAULTS,
            "bucket_pct": 20,
            "agents": [self.agent.key],
            "proxy_map": {self.fut.symbol: self.other.symbol},
            "inverse_map": {self.etf.symbol: self.inv.symbol},
            "entity_proxy": {},
        }
        self.strategy = CallFollower()

    def inst(self, symbol, asset_class, constraints=None, currency="USD", bars=True):
        inst = Instrument(
            symbol=symbol,
            exchange="TEST",
            asset_class=asset_class,
            currency=currency,
            constraints=constraints or {},
        )
        self.session.add(inst)
        self.session.flush()
        if bars:
            _bars(self.session, inst, dict.fromkeys(_sessions_before(self.as_of, 5), D("100")))
        return inst

    def make_agent(self, name: str) -> Agent:
        agent = Agent(key=f"test.{name}.{self.nonce.lower()}", name=name, kind="research")
        self.session.add(agent)
        self.session.flush()
        return agent

    def view(self, **overrides):
        return SimpleNamespace(
            id=self.row.id,
            key=self.row.key,
            name=self.row.name,
            family=self.row.family,
            markets=self.row.markets,
            status=self.row.status,
            config={**self.config, **overrides},
        )

    def engine(self, now=None, price="100", risk=False, fee="0", strict=False) -> ExecutionEngine:
        """`strict`: the worker's shape - the broker refuses a closed market and the
        engine defers the order to the next fill slot."""
        now = now or self.as_of
        return ExecutionEngine(
            self.session,
            SimulatedPaperBroker(
                price_fn=lambda s, at=None: D(price),
                slippage_bps=D("0"),
                fee_per_order=D(fee),
                allow_closed=not strict,
                now_fn=lambda: now,
            ),
            risk_engine=RiskEngine(self.session, now_fn=lambda: now) if risk else None,
            use_allocator=risk,
            portfolio=self.portfolio,
            now_fn=lambda: now,
            write_snapshot=False,
            defer_when_closed=strict,
        )

    def predict(
        self,
        inst: Instrument | None,
        direction="up",
        confidence="0.45",
        registered_at=None,
        horizon_days=3.0,
        mode="live",
        agent: Agent | None = None,
        attrs=None,
    ) -> Prediction:
        registered_at = registered_at or (self.as_of - timedelta(hours=2))
        pred = Prediction(
            claim=f"{self.nonce} {direction} {uuid.uuid4().hex[:6]} within {horizon_days}d",
            instrument_id=inst.id if inst is not None else None,
            direction=direction,
            horizon_start=registered_at,
            horizon_end=registered_at + timedelta(days=horizon_days),
            confidence=D(confidence),
            registered_at=registered_at,
            status="open",
            mode=mode,
            as_of=registered_at if mode == "retrodiction" else None,
            rationale="synthetic",
            attrs=attrs or {},
            agent_id=(agent or self.agent).id,
        )
        self.session.add(pred)
        self.session.flush()
        return pred

    def evidence(self, pred: Prediction, attrs=None) -> Event:
        ev = Event(
            title=f"evidence {self.nonce} {uuid.uuid4().hex[:6]}",
            summary="synthetic evidence",
            event_type="energy.supply",
            occurred_at=self.as_of - timedelta(hours=3),
            dedup_key=uuid.uuid4().hex[:40],
            created_by_kind="system",
            created_by_id="test",
            attrs=attrs or {},
        )
        self.session.add(ev)
        self.session.flush()
        self.session.add(PredictionEvidence(prediction_id=pred.id, event_id=ev.id))
        self.session.flush()
        return ev

    def tick(
        self, now=None, price="100", event=None, risk=False, fee="0", strict=False, **overrides
    ):
        """on_schedule (or on_event) + engine.process at `now`; (signals, report)."""
        engine = self.engine(now, price, risk=risk, fee=fee, strict=strict)
        view = self.view(**overrides)
        ctx = engine.build_context(view)
        if event is not None:
            signals = self.strategy.on_event(ctx, event)
        else:
            signals = self.strategy.on_schedule(ctx)
        report = engine.process(view, signals, impl=self.strategy) if signals else None
        return signals, report

    def held(self) -> dict[str, Decimal]:
        return pf.positions_by_symbol(self.session, self.portfolio, self.row.id)

    def decisions(self) -> list[Decision]:
        return list(
            self.session.execute(
                select(Decision)
                .where(Decision.portfolio_id == self.portfolio.id)
                .order_by(Decision.created_at, Decision.id)
            )
            .scalars()
            .all()
        )

    def skips(self) -> list[AuditLog]:
        return list(
            self.session.execute(
                select(AuditLog).where(
                    AuditLog.action == SKIP_ACTION,
                    AuditLog.context["portfolio_id"].astext == str(self.portfolio.id),
                )
            )
            .scalars()
            .all()
        )

    def report(self, now=None, **kw):
        # the report reads the row's config for the agents it counts as "unseen"
        kw.setdefault("strategy_key", self.row.key)  # the default is bound to the live key
        return follow_report(self.session, self.portfolio, now=now or self.as_of, **kw)

    def allocate(self, target="20"):
        self.session.add(
            Allocation(
                portfolio_id=self.portfolio.id,
                strategy_id=self.row.id,
                target_pct=D(target),
                min_pct=D("0"),
                max_pct=D("40"),
                set_by_kind="user",
                set_by_id="owner",
                rationale="test",
                effective_from=self.as_of - timedelta(days=30),
            )
        )
        self.session.flush()


# ------------------------------------------------------------------- DB tests
@requires_db
def test_one_fixed_notional_position_per_call_and_never_twice(db_session):
    f = _Fixture(db_session)
    pred = f.predict(f.etf, confidence="0.45")  # no confidence floor by default
    ev = f.evidence(pred)
    signals, report = f.tick()
    assert [(s.symbol, s.action, s.prediction_id) for s in signals] == [
        (f.etf.symbol, "buy", pred.id)
    ]
    assert report.approved == 1 and report.filled == 1
    assert f.held() == {f.etf.symbol: D("10")}  # 1,000 USD at 100, whatever the bucket
    d = f.decisions()
    assert len(d) == 1 and d[0].notional == D("1000") and d[0].status == "executed"
    sig = db_session.get(Signal, d[0].signal_id)
    assert sig.prediction_id == pred.id and sig.expires_at == pred.horizon_end

    # a later tick, the event path, and a fresh strategy instance (a restart) all see
    # the decision and propose nothing
    later = T0 + timedelta(hours=6)
    assert f.tick(later) == ([], None)
    assert f.tick(later, event=ev) == ([], None)
    f.strategy = CallFollower()
    assert f.tick(later + timedelta(hours=1)) == ([], None)
    assert len(f.decisions()) == 1 and f.held() == {f.etf.symbol: D("10")}


@requires_db
def test_event_path_follows_only_the_calls_citing_the_event(db_session):
    f = _Fixture(db_session)
    a, b = f.predict(f.etf), f.predict(f.other)
    ev_a = f.evidence(a)
    signals, report = f.tick(event=ev_a)
    assert [s.prediction_id for s in signals] == [a.id] and report.filled == 1
    # a second evidence event of the same call cannot open it again
    assert f.tick(event=f.evidence(a)) == ([], None)
    # the scheduled tick sweeps what the event path did not see, and only that
    signals, _ = f.tick()
    assert [s.prediction_id for s in signals] == [b.id]
    assert f.held() == {f.etf.symbol: D("10"), f.other.symbol: D("10")}


@requires_db
def test_position_closes_when_the_horizon_ends_and_the_report_has_the_pnl(db_session):
    f = _Fixture(db_session)
    pred = f.predict(f.etf, horizon_days=1.0)  # ends Thursday 19:00 UTC
    f.tick(fee="1")
    thursday = date(2026, 6, 11)
    _bars(db_session, f.etf, {thursday: D("110")})
    before = T0 + timedelta(hours=12)  # Thursday morning: still inside the horizon
    assert f.tick(before) == ([], None)
    rep = f.report(now=T0 + timedelta(hours=1))
    assert rep["totals"]["open"] == 1 and rep["totals"]["unrealized"] == D("0")

    after = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    signals, report = f.tick(after, price="110", fee="1")
    assert [(s.symbol, s.action, s.prediction_id) for s in signals] == [
        (f.etf.symbol, "close", pred.id)
    ]
    assert "horizon_end" in signals[0].rationale and report.filled == 1
    assert f.held() == {}
    assert f.tick(after + timedelta(hours=1)) == ([], None)  # nothing left, nothing re-opened

    rep = f.report(now=after)
    row = next(a for a in rep["agents"] if a["agent"] == f.agent.key)
    assert (row["calls"], row["followed"], row["closed"], row["open"], row["wins"]) == (
        1,
        1,
        1,
        0,
        1,
    )
    assert row["invested"] == D("1000") and row["realized"] == D("100")
    assert row["fees"] == D("2") and row["net"] == D("98") and row["unrealized"] == D("0")
    assert round(row["return_pct"], 2) == D("9.80")
    call = rep["calls"][0]
    assert call["outcome"] == "followed" and call["state"] == "closed" and call["net"] == D("98")
    assert "9.80" in format_report(rep, show_calls=True)


@requires_db
def test_down_call_buys_the_inverse_and_unmapped_calls_are_recorded_not_expressible(db_session):
    f = _Fixture(db_session)
    down = f.predict(f.etf, direction="down")  # inverse_map: etf -> inv
    no_inverse = f.predict(f.other, direction="down")  # long-only book, no mapping
    fut_up = f.predict(f.fut, direction="up")  # proxy_map: future -> other
    fut_down = f.predict(f.fut, direction="down")  # a future has no inverse
    unseeded = f.predict(f.inv, direction="down")  # mapped below to a symbol nobody seeded
    signals, report = f.tick(inverse_map={f.etf.symbol: f.inv.symbol, f.inv.symbol: "ZZNOPE"})
    assert {(s.symbol, s.prediction_id) for s in signals} == {
        (f.inv.symbol, down.id),
        (f.other.symbol, fut_up.id),
    }
    assert report.filled == 2 and f.etf.symbol not in f.held()  # never a short
    assert all(q > 0 for q in f.held().values())
    skips = {s.object_id: s.after for s in f.skips()}
    assert set(skips) == {str(no_inverse.id), str(fut_down.id), str(unseeded.id)}
    assert all(s["outcome"] == "not_expressible" for s in skips.values())
    assert "long-only" in skips[str(no_inverse.id)]["reason"]
    assert "not a seeded instrument" in skips[str(unseeded.id)]["reason"]
    assert (
        db_session.execute(
            select(Instrument).where(Instrument.symbol == "ZZNOPE")
        ).scalar_one_or_none()
        is None
    )  # the engine was never asked to create it

    # recorded once: the next tick neither retries nor writes a second row
    assert f.tick(T0 + timedelta(hours=1)) == ([], None)
    assert len(f.skips()) == 3
    rep = f.report()
    row = next(a for a in rep["agents"] if a["agent"] == f.agent.key)
    assert (row["calls"], row["followed"], row["not_expressible"], row["rejected"]) == (5, 2, 3, 0)
    assert row["unhandled"] == 0


@requires_db
def test_retrodiction_neutral_baseline_unlisted_and_stale_calls_are_ignored(db_session):
    f = _Fixture(db_session)
    baseline = f.make_agent("null_gap")
    stranger = f.make_agent("stranger")
    f.predict(f.etf, mode="retrodiction")
    f.predict(f.etf, direction="neutral")
    f.predict(f.etf, direction="volatile")
    f.predict(f.etf, agent=stranger)  # not in `agents`
    f.predict(f.etf, agent=baseline)  # listed, but matches exclude_agents
    f.predict(f.etf, registered_at=T0 - timedelta(hours=30), horizon_days=5)  # too old to enter
    f.predict(f.etf, registered_at=T0 + timedelta(hours=1))  # not registered yet at `now`
    overrides = {
        "agents": [f.agent.key, baseline.key],
        "exclude_agents": [*DEFAULTS["exclude_agents"], f"test.null_gap.{f.nonce.lower()}"],
    }
    assert f.tick(**overrides) == ([], None)
    assert f.decisions() == [] and f.skips() == [] and f.held() == {}
    # the same flow does follow an ordinary live call (the gate is not simply shut)
    ok = f.predict(f.etf)
    signals, _ = f.tick(**overrides)
    assert [s.prediction_id for s in signals] == [ok.id]


@requires_db
def test_risk_rejection_is_recorded_once_and_real_risk_engine_approves_a_small_order(db_session):
    f = _Fixture(db_session)
    f.allocate("20")
    f.row.status = "backtest"  # the risk engine's strategy_status check must refuse
    db_session.flush()
    rejected = f.predict(f.etf)
    signals, report = f.tick(risk=True)
    assert len(signals) == 1 and report.rejected == 1 and report.approved == 0
    d = f.decisions()[0]
    failed = [c["check"] for c in d.risk_checks if not c["passed"]]
    # a non-paper strategy has a virtual allocation only, so the bucket check refuses too
    assert d.status == "rejected" and failed == ["strategy_bucket", "strategy_status"]
    assert db_session.get(Signal, d.signal_id).prediction_id == rejected.id
    assert f.held() == {}
    assert f.tick(T0 + timedelta(hours=1), risk=True) == ([], None)  # not proposed again

    # in paper with an allocation the unchanged RiskEngine passes every check for a
    # 1,000 USD order: no check had to be relaxed
    f.row.status = "paper"
    db_session.flush()
    ok = f.predict(f.other, registered_at=T0 - timedelta(hours=1))
    signals, report = f.tick(T0 + timedelta(hours=2), risk=True)
    assert [s.prediction_id for s in signals] == [ok.id] and report.approved == 1
    d = next(  # rows of one transaction share created_at: look the decision up by its call
        x for x in f.decisions() if db_session.get(Signal, x.signal_id).prediction_id == ok.id
    )
    assert d.status == "executed" and all(c["passed"] for c in d.risk_checks)
    assert {c["check"] for c in d.risk_checks} >= {"strategy_bucket", "liquidity", "stale_data"}
    assert d.notional == D("1000")  # sized off the allocator bucket, still 1,000

    rep = f.report(now=T0 + timedelta(hours=2))
    row = next(a for a in rep["agents"] if a["agent"] == f.agent.key)
    assert (row["followed"], row["rejected"]) == (1, 1)
    assert row["rejected_checks"] == {"strategy_bucket": 1, "strategy_status": 1}
    assert "rejected by: strategy_bucket=1, strategy_status=1" in format_report(rep)


@requires_db
def test_no_allocation_row_is_refused_by_the_bucket_check_not_bypassed(db_session):
    f = _Fixture(db_session)
    f.row.status = "paper"
    db_session.flush()
    f.predict(f.etf)
    _, report = f.tick(risk=True)
    assert report.rejected == 1
    failed = [c["check"] for c in f.decisions()[0].risk_checks if not c["passed"]]
    assert failed == ["strategy_bucket"]


@requires_db
def test_pick_style_entry_limit_stop_and_target_on_the_predicted_instrument(db_session):
    f = _Fixture(db_session)
    levels = {"entry_limit": 100.2, "stop_loss": 97.0, "target_price": 104.5, "hold_sessions": 2}
    gapped = f.predict(f.other, attrs={**levels, "entry_limit": 98.0})  # close 100 ran past 98
    stopped = f.predict(f.etf, attrs=levels, horizon_days=4)
    # a down pick through the inverse: its levels live on the PREDICTED instrument
    down = f.predict(f.etf, direction="down", horizon_days=4, attrs={
        "entry_limit": 99.9, "stop_loss": 103.0, "target_price": 95.5})  # fmt: skip
    signals, report = f.tick()
    assert {s.prediction_id for s in signals} == {stopped.id, down.id} and report.filled == 2
    assert next(s for s in signals if s.prediction_id == stopped.id).stop_price == D("97.0")
    skip = {s.object_id: s.after for s in f.skips()}[str(gapped.id)]
    assert skip["outcome"] == "entry_limit" and "above the entry limit" in skip["reason"]

    # Wednesday's bar closed before the positions existed: it cannot trigger anything
    assert f.tick(T0 + timedelta(hours=2)) == ([], None)
    # Thursday closes at 96.5: the long is stopped (close <= 97), the down pick is not
    # (its stop is above, its target 95.5 not reached)
    _bars(db_session, f.etf, {date(2026, 6, 11): D("96.5")})
    thu = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    signals, _ = f.tick(thu, price="96.5")
    assert [(s.symbol, s.action, s.prediction_id) for s in signals] == [
        (f.etf.symbol, "close", stopped.id)
    ]
    assert "stop 97" in signals[0].rationale
    # Friday closes at 95: the down pick reaches its target and its inverse is sold
    _bars(db_session, f.etf, {date(2026, 6, 12): D("95")})
    fri = datetime(2026, 6, 12, 21, 0, tzinfo=UTC)
    signals, _ = f.tick(fri, price="104")
    assert [(s.symbol, s.action, s.prediction_id) for s in signals] == [
        (f.inv.symbol, "close", down.id)
    ]
    assert "target 95.5" in signals[0].rationale and f.held() == {}


@requires_db
def test_add_mode_keeps_one_position_per_call_and_sells_exactly_that_call(db_session):
    f = _Fixture(db_session)
    other_agent = f.make_agent("picks")
    f.config["agents"] = [f.agent.key, other_agent.key]
    first = f.predict(f.etf, horizon_days=1.0)
    f.tick()
    second = f.predict(
        f.etf, registered_at=T0 + timedelta(hours=1), horizon_days=3.0, agent=other_agent
    )
    signals, _ = f.tick(T0 + timedelta(hours=2), price="125")  # 8 units for the second call
    assert [s.prediction_id for s in signals] == [second.id]
    assert f.held() == {f.etf.symbol: D("20")}  # marks stay at 100: 10 + 10

    # the first call's horizon ends: only ITS 10 units are sold, tagged with its id
    thu = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    signals, report = f.tick(thu, price="130")
    assert [(s.action, s.prediction_id) for s in signals] == [("sell", first.id)]
    assert report.filled == 1 and f.held() == {f.etf.symbol: D("10")}
    assert f.tick(thu + timedelta(hours=1)) == ([], None)
    # the second closes with a plain `close` once it is the last one
    sat = datetime(2026, 6, 13, 23, 0, tzinfo=UTC)
    signals, _ = f.tick(sat, price="110")
    assert [(s.action, s.prediction_id) for s in signals] == [("close", second.id)]
    assert f.held() == {}

    rep = f.report(now=sat)
    by_id = {c["prediction_id"]: c for c in rep["calls"]}
    assert by_id[str(first.id)]["realized"] == D("300")  # bought at 100, sold at 130
    assert by_id[str(second.id)]["realized"] == D("-150")  # bought at 125, sold at 110
    assert rep["totals"]["closed"] == 2 and rep["totals"]["wins"] == 1
    assert rep["unattributed"]["realized"] == D("0")


@requires_db
def test_skip_mode_symbol_cap_capacity_and_confidence_floor(db_session):
    f = _Fixture(db_session)
    other_agent = f.make_agent("picks")
    f.config["agents"] = [f.agent.key, other_agent.key]
    f.predict(f.etf)
    f.tick(on_existing_position="skip")
    again = f.predict(f.etf, registered_at=T0 + timedelta(minutes=30), agent=other_agent)
    weak = f.predict(f.other, confidence="0.30", registered_at=T0 + timedelta(minutes=31))
    full = f.predict(f.other, confidence="0.70", registered_at=T0 + timedelta(minutes=32))
    signals, _ = f.tick(
        T0 + timedelta(hours=1),
        on_existing_position="skip",
        max_concurrent_positions=1,
        min_confidence=0.4,
    )
    assert signals == []
    outcomes = {s.object_id: s.after["outcome"] for s in f.skips()}
    assert outcomes == {
        str(again.id): "symbol_cap",
        str(weak.id): "below_confidence_floor",
        str(full.id): "capacity",
    }
    rep = f.report(now=T0 + timedelta(hours=1))
    row = rep["totals"]
    assert (row["followed"], row["skipped"], row["not_expressible"]) == (1, 3, 0)
    assert row["skip_reasons"] == {"symbol_cap": 1, "below_confidence_floor": 1, "capacity": 1}


@requires_db
def test_flagged_evidence_and_a_horizon_that_ends_before_the_next_open_are_skipped(db_session):
    f = _Fixture(db_session)
    flagged = f.predict(f.etf)
    f.evidence(flagged, attrs={"injection_flag": True})
    short = f.predict(f.other, horizon_days=0.5)  # ends Thursday 07:00, before the US open
    assert f.tick() == ([], None)
    outcomes = {s.object_id: s.after["outcome"] for s in f.skips()}
    assert outcomes == {str(flagged.id): "evidence_flagged", str(short.id): "horizon_too_short"}


@requires_db
def test_leveraged_target_is_session_only_scaled_and_engine_flatten_is_attributed(db_session):
    f = _Fixture(db_session, as_of=T_OPEN)
    lev = f.inst(f"ZL{f.nonce}", "etf", constraints={"leveraged": 3, "max_holding_days": 1})
    overrides = {"inverse_map": {f.etf.symbol: lev.symbol}}
    # arrives after the close: a 3x fund cannot be opened then, and is not queued
    late = f.predict(f.etf, direction="down", registered_at=T0 - timedelta(minutes=30))
    assert f.tick(T0, **overrides) == ([], None)
    skip = {s.object_id: s.after for s in f.skips()}[str(late.id)]
    assert skip["outcome"] == "not_expressible" and "leveraged x3" in skip["reason"]

    # during the session it is followed at notional / leverage
    pred = f.predict(f.etf, direction="down", registered_at=T_OPEN - timedelta(minutes=20))
    signals, report = f.tick(T_OPEN, **overrides)
    assert [(s.symbol, s.prediction_id) for s in signals] == [(lev.symbol, pred.id)]
    assert report.filled == 1 and f.held() == {lev.symbol: D("3.3333")}

    # the engine's structural close (max_holding_days) carries no prediction id; the
    # follower emits nothing afterwards and the report still books it on the call
    near_close = datetime(2026, 6, 10, 19, 50, tzinfo=UTC)
    engine = f.engine(near_close, price="90")
    rep = engine.flatten(f.view(**overrides), now=near_close, reason="max_holding_days=1")
    assert rep.filled == 1 and f.held() == {}
    assert f.tick(near_close + timedelta(minutes=5), **overrides) == ([], None)
    out = f.report(now=near_close)
    call = next(c for c in out["calls"] if c["prediction_id"] == str(pred.id))
    assert call["state"] == "closed" and call["realized"] == D("-33.333")
    assert out["unattributed"]["realized"] == D("0")


@requires_db
def test_foreign_currency_without_an_fx_bar_fails_closed_and_is_recorded(db_session):
    f = _Fixture(db_session)
    foreign = f.inst(f"ZX{f.nonce}", "equity", currency="XQQ")  # no FX pair exists for XQQ
    pred = f.predict(foreign)
    signals, report = f.tick()
    assert len(signals) == 1 and report.rejected == 1 and f.held() == {}
    d = f.decisions()[0]
    failed = {c["check"] for c in d.risk_checks if not c["passed"]}
    assert d.status == "rejected" and "fx_rate" in failed
    assert f.tick(T0 + timedelta(hours=1)) == ([], None)
    rep = f.report()
    assert rep["totals"]["rejected"] == 1 and rep["totals"]["followed"] == 0
    assert rep["calls"][0]["prediction_id"] == str(pred.id)


@requires_db
def test_report_splits_agents_and_counts_calls_the_follower_never_saw(db_session):
    f = _Fixture(db_session)
    picks = f.make_agent("picks")
    f.config["agents"] = [f.agent.key, picks.key]
    f.row.config = {**f.row.config, "agents": f.config["agents"]}  # rolled back with the test
    db_session.flush()
    f.predict(f.etf)
    f.predict(f.other, direction="down")  # not expressible
    f.predict(f.other, agent=picks)
    f.tick()
    # registered later and never evaluated (no tick): "unseen" in the report
    f.predict(f.etf, agent=picks, registered_at=T0 + timedelta(hours=3))
    _bars(db_session, f.etf, {date(2026, 6, 11): D("104")})
    _bars(db_session, f.other, {date(2026, 6, 11): D("97")})
    now = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    rep = f.report(now=now)
    rows = {a["agent"]: a for a in rep["agents"]}
    synth, pk = rows[f.agent.key], rows[picks.key]
    assert (synth["calls"], synth["followed"], synth["not_expressible"]) == (2, 1, 1)
    assert synth["open"] == 1 and synth["unrealized"] == D("40") and synth["net"] == D("40")
    assert (pk["calls"], pk["followed"], pk["unhandled"]) == (1, 1, 1)
    assert pk["unrealized"] == D("-30") and pk["realized"] == D("0")
    t = rep["totals"]
    assert (t["calls"], t["followed"], t["not_expressible"], t["open"]) == (3, 2, 1, 2)
    assert t["net"] == D("10") and t["invested"] == D("2000") and t["return_pct"] == D("0.5")
    # `since` filters on the call's registration time
    assert f.report(now=now, since=T0 + timedelta(hours=1))["totals"]["calls"] == 0
    text = format_report(rep)
    assert f.agent.key in text and "TOTAL" in text and "net of fees" in text


@requires_db
def test_expression_coverage_reads_the_configured_maps(db_session):
    f = _Fixture(db_session)
    f.predict(f.etf)
    f.predict(f.etf, direction="down")
    f.predict(f.other, direction="down")
    f.predict(f.fut, mode="retrodiction")  # never counted
    rows = expression_coverage(db_session, days=2, config=f.config, now=T0)
    got = {(r["symbol"], r["direction"]): r["target"] for r in rows}
    assert got == {
        (f.etf.symbol, "up"): f.etf.symbol,
        (f.etf.symbol, "down"): f.inv.symbol,
        (f.other.symbol, "down"): None,
    }
    assert "2 of 3 calls expressible (67%)" in format_coverage(rows)
    # "what if it were seeded" for a target the DB does not have yet
    cfg = {**f.config, "inverse_map": {f.other.symbol: "ZZFUTURE"}}
    rows = expression_coverage(
        db_session, days=2, config=cfg, now=T0, assume_seeded={"ZZFUTURE": {"asset_class": "etf"}}
    )
    assert {r["target"] for r in rows if r["symbol"] == f.other.symbol} == {"ZZFUTURE"}


@requires_db
def test_dispatch_and_generic_tick_pick_the_strategy_up_only_in_paper(db_session):
    from sova.worker.execution_jobs import owns_its_jobs
    from sova.worker.strategy_jobs import subscribed_paper_strategies

    row = ensure_strategy_row(db_session, CallFollower)
    row.status = "backtest"
    db_session.flush()
    assert KEY not in {r.key for r, _ in subscribed_paper_strategies(db_session)}
    row.status = "paper"
    db_session.flush()
    subs = {r.key: impl for r, impl in subscribed_paper_strategies(db_session)}
    assert isinstance(subs[KEY], CallFollower)
    assert owns_its_jobs(row, CallFollower) is None  # the 21:30 `paper.run` tick runs it


@pytest.mark.parametrize("direction", ["up", "down"])
def test_entity_only_call_without_mapping_is_not_expressible(direction):
    e = resolve_expression(None, None, direction, DEFAULTS, lambda s: None)
    assert e.target is None and "no entity_proxy mapping" in e.reason


@requires_db
def test_report_without_a_strategy_row_is_empty_and_says_so(db_session):
    f = _Fixture(db_session)
    rep = follow_report(db_session, f.portfolio, strategy_key=f"missing_{f.nonce.lower()}")
    assert rep["status"] == "missing" and rep["agents"] == [] and rep["totals"]["calls"] == 0
    text = format_report(rep)
    assert "no call has an outcome yet" in text and "sova calls init" in text


@requires_db
def test_an_agent_repeating_itself_is_a_duplicate_call_and_cannot_crowd_out_others(db_session):
    f = _Fixture(db_session)
    other_agent = f.make_agent("theme")
    f.config["agents"] = [f.agent.key, other_agent.key]
    first = f.predict(f.etf, horizon_days=1.0)
    f.tick(max_positions_per_symbol=2)
    # the same agent says it again (twice), another agent says it once, and the first
    # agent also makes the OPPOSITE call: only the repeats are duplicates
    rep1 = f.predict(f.etf, registered_at=T0 + timedelta(minutes=10))
    rep2 = f.predict(f.etf, registered_at=T0 + timedelta(minutes=20))
    theirs = f.predict(f.etf, registered_at=T0 + timedelta(minutes=30), agent=other_agent)
    opposite = f.predict(f.etf, direction="down", registered_at=T0 + timedelta(minutes=40))
    signals, _ = f.tick(T0 + timedelta(hours=1), max_positions_per_symbol=2)
    assert {s.prediction_id for s in signals} == {theirs.id, opposite.id}
    outcomes = {s.object_id: s.after["outcome"] for s in f.skips()}
    assert outcomes == {str(rep1.id): "duplicate_call", str(rep2.id): "duplicate_call"}
    assert f.held() == {f.etf.symbol: D("20"), f.inv.symbol: D("10")}
    # two repeats in ONE tick: the first is followed, the second is its duplicate
    a = f.predict(f.other, registered_at=T0 + timedelta(minutes=50))
    b = f.predict(f.other, registered_at=T0 + timedelta(minutes=55))
    signals, _ = f.tick(T0 + timedelta(hours=2))
    assert [s.prediction_id for s in signals] == [a.id]
    assert {s.object_id: s.after["outcome"] for s in f.skips()}[str(b.id)] == "duplicate_call"
    # once the first call has closed, the agent may make the call again
    thu = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    signals, _ = f.tick(thu)
    assert [(s.action, s.prediction_id) for s in signals] == [("sell", first.id)]
    again = f.predict(f.etf, registered_at=thu + timedelta(minutes=5))
    signals, _ = f.tick(thu + timedelta(minutes=30))
    assert [s.prediction_id for s in signals] == [again.id]
    row = next(r for r in f.report(now=thu)["agents"] if r["agent"] == f.agent.key)
    assert row["skip_reasons"] == {"duplicate_call": 3}
    # the switch is config
    c = f.predict(f.other, registered_at=thu + timedelta(minutes=40))
    signals, _ = f.tick(thu + timedelta(hours=1), one_per_agent_instrument_direction=False)
    assert [s.prediction_id for s in signals] == [c.id]


@requires_db
def test_live_clock_filters_on_status_and_a_strategy_outside_paper_is_not_ticked(
    db_session, monkeypatch
):
    from sova.strategies import _calls_common
    from sova.worker.strategy_jobs import run_strategy_tick

    f = _Fixture(db_session)
    monkeypatch.setattr(_calls_common, "_wall_clock", lambda: T0 + timedelta(minutes=5))
    withdrawn = f.predict(f.other)
    withdrawn.status = "withdrawn"
    scored = f.predict(f.other, registered_at=T0 - timedelta(hours=3))
    scored.status = "scored"
    kept = f.predict(f.etf)
    db_session.flush()
    signals, _ = f.tick()  # `now` is the wall clock: only status 'open' is followed
    assert [s.prediction_id for s in signals] == [kept.id]
    assert f.skips() == [] and f.held() == {f.etf.symbol: D("10")}
    # under a simulated clock today's status is unknowable and is not used
    monkeypatch.setattr(_calls_common, "_wall_clock", lambda: T0 + timedelta(days=200))
    signals, _ = f.tick(T0 + timedelta(minutes=10))
    # (the older of the two is followed, the other is its duplicate)
    assert {s.prediction_id for s in signals} == {scored.id}
    assert [s.object_id for s in f.skips()] == [str(withdrawn.id)]
    # live again: a followed call that is invalidated is closed before its horizon
    later = T0 + timedelta(hours=3)
    monkeypatch.setattr(_calls_common, "_wall_clock", lambda: later)
    kept.status = "invalidated"
    db_session.flush()
    signals, _ = f.tick(later)
    assert [(s.action, s.prediction_id) for s in signals] == [("close", kept.id)]
    assert "prediction invalidated" in signals[0].rationale

    # the worker never ticks the strategy unless its row is in `paper`
    for status in ("backtest", "paused"):
        f.row.status = status
        db_session.flush()
        out = run_strategy_tick(db_session, KEY, now=later)
        assert out == {"strategy": KEY, "skipped": f"status {status} (not paper)"}


@requires_db
def test_order_is_deferred_while_the_market_is_closed_and_fills_at_the_next_slot(db_session):
    f = _Fixture(db_session)
    pred = f.predict(f.etf)
    signals, report = f.tick(strict=True)  # Wednesday 21:00 UTC: the US market is closed
    assert [s.prediction_id for s in signals] == [pred.id]
    assert (report.approved, report.pending, report.filled) == (1, 1, 0)
    assert f.held() == {} and f.decisions()[0].status == "approved"
    # the pending order is the position: not proposed again, and it uses a slot
    crowd = f.predict(f.other, registered_at=T0 + timedelta(minutes=5))
    assert f.tick(T0 + timedelta(hours=1), strict=True, max_concurrent_positions=1) == ([], None)
    assert {s.object_id: s.after["outcome"] for s in f.skips()} == {str(crowd.id): "capacity"}
    rep = f.report(now=T0 + timedelta(hours=1))
    assert rep["totals"]["followed"] == 1 and rep["calls"][0]["state"] == "not filled"
    # nothing to exit while it has not filled
    assert f.tick(T0 + timedelta(hours=6), strict=True) == ([], None)
    # the fill slot inside Thursday's session
    slot = datetime(2026, 6, 11, 14, 35, tzinfo=UTC)
    filled = f.engine(slot, price="101", strict=True).fill_pending()
    assert filled.filled == 1 and f.held() == {f.etf.symbol: D("10")}
    rep = f.report(now=slot)
    assert rep["totals"]["open"] == 1 and rep["totals"]["invested"] == D("1010")


@requires_db
def test_pending_buy_of_a_call_that_ended_is_cancelled_and_others_are_left_alone(db_session):
    from sova.models import Order

    f = _Fixture(db_session)
    other_agent = f.make_agent("picks")
    f.config["agents"] = [f.agent.key, other_agent.key]
    # ends Thursday 14:40 UTC: after the open (so it is followed), before our next tick
    dead = f.predict(f.etf, horizon_days=0.82)
    alive = f.predict(f.etf, horizon_days=4, agent=other_agent)
    _, report = f.tick(strict=True)
    assert report.pending == 2 and f.held() == {}
    # no fill slot ran (holiday, worker down). Thursday evening the first call is over.
    thu = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    assert f.tick(thu, strict=True) == ([], None)  # nothing to sell: nothing was bought
    orders = {
        db_session.get(Signal, d.signal_id).prediction_id: db_session.execute(
            select(Order).where(Order.decision_id == d.id)
        ).scalar_one()
        for d in f.decisions()
    }
    assert orders[dead.id].status == "cancelled" and orders[alive.id].status == "new"
    cancel = db_session.execute(
        select(AuditLog).where(
            AuditLog.action == "order.cancelled", AuditLog.object_id == str(orders[dead.id].id)
        )
    ).scalar_one()
    assert cancel.context["phase"] == "call_follower" and "horizon_end" in cancel.after["reason"]
    # the next fill slot buys only the live call; the dead one never becomes a position
    fri = datetime(2026, 6, 12, 14, 35, tzinfo=UTC)
    assert f.engine(fri, strict=True).fill_pending().filled == 1
    assert f.held() == {f.etf.symbol: D("10")}
    assert f.tick(fri + timedelta(minutes=10), strict=True) == ([], None)
    rep = f.report(now=fri)
    states = {c["prediction_id"]: c["state"] for c in rep["calls"]}
    assert states == {str(dead.id): "not filled", str(alive.id): "open"}


@requires_db
def test_refused_exit_is_asked_once_a_session_and_reported_as_past_horizon(db_session):
    f = _Fixture(db_session)
    f.allocate("30")
    f.row.status = "paper"
    db_session.flush()
    pred = f.predict(f.etf, horizon_days=1.0)
    _, report = f.tick(risk=True)
    assert report.filled == 1
    # six days later no bar has arrived since the entry: the risk engine's stale_data
    # check refuses the close (unchanged - it has no exemption for exits)
    tue = datetime(2026, 6, 16, 21, 0, tzinfo=UTC)
    signals, report = f.tick(tue, risk=True)
    assert [(s.action, s.prediction_id) for s in signals] == [("close", pred.id)]
    assert report.rejected == 1 and f.held() == {f.etf.symbol: D("10")}
    # the 15-minute dispatches that follow do not ask again ...
    for minutes in (15, 30, 600):
        assert f.tick(tue + timedelta(minutes=minutes), risk=True) == ([], None)
    # ... the next session's tick does, once
    wed = tue + timedelta(hours=24)
    signals, report = f.tick(wed, risk=True)
    assert len(signals) == 1 and report.rejected == 1
    assert f.tick(wed + timedelta(minutes=15), risk=True) == ([], None)
    exits = [d for d in f.decisions() if d.action == "close"]
    assert len(exits) == 2 and {d.status for d in exits} == {"rejected"}

    rep = f.report(now=wed)
    assert len(rep["overdue"]) == 1
    late = rep["overdue"][0]
    assert late["prediction_id"] == str(pred.id) and late["symbol"] == f.etf.symbol
    assert late["failed_checks"] == ["stale_data"] and late["refusals"] == 2
    assert late["hours_past"] > 120
    text = format_report(rep)
    assert "POSITIONS PAST THEIR HORIZON" in text and "refused" in text and "stale_data" in text

    # fresh bars arrive: the next allowed attempt closes it and the warning goes away
    days = mcal.sessions_between("US", date(2026, 6, 11), date(2026, 6, 18))
    _bars(db_session, f.etf, dict.fromkeys(days, D("100")))
    thu = datetime(2026, 6, 18, 21, 0, tzinfo=UTC)
    signals, report = f.tick(thu, risk=True)
    assert len(signals) == 1 and report.filled == 1 and f.held() == {}
    assert f.report(now=thu)["overdue"] == []


@requires_db
def test_report_reprices_the_entry_at_the_first_open_after_the_call(db_session):
    f = _Fixture(db_session)
    pred = f.predict(f.etf)  # registered Wednesday 19:00 UTC, after... during the session
    f.tick()  # the simulator fills at Wednesday's close, 100
    rep = f.report(now=T0 + timedelta(hours=1))
    assert rep["totals"]["no_reference"] == 1  # no session has opened since the call
    assert rep["totals"]["net_ref"] == rep["totals"]["net"] == D("0")
    assert "no bar after the call" in format_report(rep)

    # Thursday gaps up to 103 at the open and closes at 110
    thursday = date(2026, 6, 11)
    _bars(db_session, f.etf, {thursday: D("110")}, opens={thursday: D("103")})
    now = datetime(2026, 6, 11, 21, 0, tzinfo=UTC)
    rep = f.report(now=now)
    call = rep["calls"][0]
    assert call["prediction_id"] == str(pred.id)
    assert call["fill_entry"] == D("100") and call["ref_entry"] == D("103")
    assert call["ref_basis"] == "open of 2026-06-11" and round(call["entry_gap_pct"], 2) == D("3")
    assert (
        call["net"] == D("100") and call["net_ref"] == D("70") and call["entry_credit"] == D("30")
    )
    row = rep["agents"][0]
    assert (row["net"], row["net_ref"], row["entry_credit"]) == (D("100"), D("70"), D("30"))
    assert row["return_pct"] == D("10") and row["return_pct_ref"] == D("7")
    assert rep["totals"]["no_reference"] == 0
    text = format_report(rep, show_calls=True)
    assert "net@ref" in text and "+30.00" in text and "ref=103.0000" in text


@requires_db
def test_doctor_lists_a_position_past_its_horizon_without_writing(db_session, monkeypatch):
    """`sova doctor` (ledger B61): the same overdue rows as the report, read-only."""
    from contextlib import contextmanager

    import sova.strategies.call_follower as module
    from sova.config import get_settings
    from sova.ops import doctor

    f = _Fixture(db_session)
    f.allocate("30")
    f.row.status = "paper"
    db_session.flush()
    f.predict(f.etf, horizon_days=1.0)
    assert f.tick(risk=True)[1].filled == 1
    tue = datetime(2026, 6, 16, 21, 0, tzinfo=UTC)
    assert f.tick(tue, risk=True)[1].rejected == 1  # stale_data refuses the close

    @contextmanager
    def sessions():
        yield db_session

    ctx = doctor.DoctorContext(settings=get_settings(), now=tue, session_factory=sessions)
    # the fixture's portfolio stands in for the default one (never touch the live row)
    monkeypatch.setattr(module.pf, "DEFAULT_PORTFOLIO_NAME", f.portfolio.name)
    (check,) = doctor.check_follower(ctx)
    assert check.status == doctor.WARN and check.detail.startswith("1 position(s) past")
    assert (
        f"{f.etf.symbol} 5.1 d overdue (refused " in check.detail and "stale_data" in check.detail
    )
    # no strategy row / no portfolio: a SKIP row, and nothing is created
    monkeypatch.setattr(module.pf, "DEFAULT_PORTFOLIO_NAME", f"absent:{f.nonce}")
    (check,) = doctor.check_follower(ctx)
    assert check.status == doctor.SKIP
    assert module.overdue_readonly(db_session, now=tue) is None
