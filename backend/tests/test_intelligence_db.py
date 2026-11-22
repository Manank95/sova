"""DB tests: prediction registration, triage, embeddings/similarity, scorer, calibration."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import DBAPIError

from sova.intelligence.embeddings import (
    collapse_near_duplicates,
    embed_pending_events,
    similar_events,
    surface_historical_links,
)
from sova.intelligence.llm_json import ScriptedLLM
from sova.intelligence.predictions import (
    PredictionSpec,
    PredictionValidationError,
    register_prediction,
)
from sova.intelligence.scorer import calibration_table, score_matured
from sova.intelligence.triage import triage_pending
from sova.models import (
    Agent,
    AgentMessage,
    Bar,
    Edge,
    Event,
    Instrument,
    Prediction,
    PredictionEvidence,
)
from tests.conftest import own_rows_only, requires_db

pytestmark = requires_db
NOW = datetime.now(UTC)
FUTURE = datetime(2031, 1, 1, 12, 0, tzinfo=UTC)  # a clock no dev-DB row can be near


def _event(session, title, occurred_at=NOW, summary=None, event_type="energy.supply"):
    ev = Event(
        title=title,
        summary=summary or title,
        event_type=event_type,
        occurred_at=occurred_at,
        dedup_key=uuid.uuid4().hex[:40],
        created_by_kind="system",
        created_by_id="test",
    )
    session.add(ev)
    session.flush()
    return ev


def _instrument(session, asset_class="crypto", exchange="TEST"):
    # crypto by default: 24/7 market => a bar's close is ts+24h regardless of weekday,
    # which keeps NOW-relative scorer tests deterministic (B11 session-close semantics)
    inst = Instrument(
        symbol=f"ZZ{uuid.uuid4().hex[:6].upper()}", exchange=exchange, asset_class=asset_class
    )
    session.add(inst)
    session.flush()
    return inst


# -------------------------------------------------------------- predictions
def test_register_prediction_writes_evidence_edge_message_and_is_immutable(db_session):
    ev = _event(db_session, "Hormuz tanker seized")
    inst = _instrument(db_session)
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="Crude-tracking ETF rises after Hormuz seizure",
            direction="up",
            confidence=0.7,
            horizon_end=NOW + timedelta(days=5),
            instrument_symbol=inst.symbol,
            market="commodities",
            magnitude_min_pct=2,
            magnitude_max_pct=8,
            rationale="supply risk premium",
            falsifier="Brent gives back the move within 48h",
            evidence_event_ids=[ev.id],
        ),
        actor_id="test",
    )
    assert pred.status == "open" and pred.mode == "live" and pred.attrs["falsifier"]
    assert (
        db_session.execute(
            select(PredictionEvidence).where(PredictionEvidence.prediction_id == pred.id)
        )
        .scalar_one()
        .event_id
        == ev.id
    )
    edge = db_session.execute(select(Edge).where(Edge.src_id == pred.id)).scalar_one()
    assert edge.relation == "derived_from" and edge.evidence["provenance"] == "INFERRED"
    msg = db_session.execute(
        select(AgentMessage).where(
            AgentMessage.topic == "prediction.registered",
            AgentMessage.body["prediction_id"].astext == str(pred.id),
        )
    ).scalar_one()
    assert msg.body["direction"] == "up"
    with pytest.raises(DBAPIError, match="immutable"):
        with db_session.begin_nested():
            pred.attrs = {**pred.attrs, "falsifier": "rewritten"}
            db_session.flush()


@pytest.mark.parametrize(
    "bad",
    [
        dict(confidence=1.5),
        dict(direction="sideways"),
        dict(horizon_end=NOW - timedelta(days=1)),
        dict(instrument_symbol="NOPE-NOT-REAL"),
        dict(evidence_event_ids=[]),
        dict(mode="retrodiction"),  # needs as_of
    ],
)
def test_register_prediction_validation(db_session, bad):
    ev = _event(db_session, "Fed surprise")
    inst = _instrument(db_session)
    base = dict(
        claim="Index ETF falls after hawkish surprise",
        direction="down",
        confidence=0.6,
        horizon_end=NOW + timedelta(days=2),
        instrument_symbol=inst.symbol,
        evidence_event_ids=[ev.id],
    )
    base.update(bad)
    with pytest.raises(PredictionValidationError):
        register_prediction(db_session, PredictionSpec(**base))


# ------------------------------------------------------------------- triage
def test_triage_updates_events_and_opens_swarms(db_session):
    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    big = _event(db_session, "Iran closes Strait of Hormuz to tankers", event_type="general.news")
    small = _event(db_session, "Local bakery wins award", event_type="general.news")
    # A pinned future clock + a 1 h window keeps the dev DB's own untriaged (and, since
    # 2026-11-21, pre-scored) events out of the pool (lessons/0008).
    big.discovered_at = small.discovered_at = FUTURE
    db_session.flush()
    llm = ScriptedLLM(
        [
            {
                "items": [
                    {
                        "event_id": str(big.id),
                        "importance": 0.95,
                        "market_relevance": 0.9,
                        "event_type": "geopolitics.conflict",
                        "horizon": "days",
                        "affected_symbols": ["USO"],
                        "affected_entities": ["Iran", "Crude Oil"],
                        "why": "major supply chokepoint disruption",
                    },
                    {
                        "event_id": str(small.id),
                        "importance": 0.05,
                        "market_relevance": 0.0,
                        "event_type": "general.news",
                        "horizon": "none",
                        "why": "not market relevant",
                        "injection_flag": False,
                    },
                ]
            }
        ]
    )
    rep = triage_pending(db_session, llm, limit=10, window_h=1, now=FUTURE)
    assert rep.triaged == 2 and rep.swarms_opened == 1 and not rep.errors
    pass  # objects are live in the identity map; refresh() would discard unflushed state
    assert (
        big.event_type == "geopolitics.conflict" and big.attrs["rule_event_type"] == "general.news"
    )
    assert big.importance == Decimal("0.95") and big.triaged_at is not None
    assert "horizon:days" in big.tags
    msgs = (
        db_session.execute(
            select(AgentMessage).where(
                AgentMessage.topic == "event.triaged",
                AgentMessage.body["event_id"].astext == str(big.id),
            )
        )
        .scalars()
        .all()
    )
    assert len(msgs) == 1
    # queue priority = importance x market relevance (one source: no corroboration bonus)
    assert msgs[0].body["priority"] == 0.855 and msgs[0].body["market_relevance"] == 0.9
    # both events are now triaged; the live DB may hold other untriaged rows, so scope the check
    still_pending = db_session.execute(
        select(Event.id).where(Event.triaged_at.is_(None), Event.id.in_([big.id, small.id]))
    ).all()
    assert still_pending == []


# --------------------------------------------------------------- embeddings
def test_embeddings_collapse_duplicates_and_surface_history(db_session):
    own_rows_only(db_session, Event)  # never embed (lock) the live pending events
    llm = ScriptedLLM([])
    canon = _event(
        db_session, "OPEC+ agrees 1m bpd output cut", occurred_at=NOW - timedelta(hours=3)
    )
    dup = _event(db_session, "OPEC+ agrees 1m bpd output cut", occurred_at=NOW)  # same text, later
    old = _event(db_session, "OPEC+ agrees 1m bpd output cut", occurred_at=NOW - timedelta(days=90))
    other = _event(db_session, "Nvidia earnings beat estimates", event_type="corporate.earnings")
    assert embed_pending_events(db_session, llm, limit=50) == 4

    got = collapse_near_duplicates(db_session, dup)
    assert got is not None and got.id in (canon.id, old.id)
    db_session.flush()
    assert dup.attrs["duplicate_of"] and got.attrs["source_count"] == 2

    sims = similar_events(db_session, canon, k=5, min_age_days=30, max_distance=0.3)
    assert [e.id for e, _ in sims] == [old.id]
    assert other.id not in [
        e.id for e, _ in similar_events(db_session, canon, k=5, max_distance=0.3)
    ]

    assert surface_historical_links(db_session, canon, k=3, min_age_days=30) == 1
    edge = db_session.execute(
        select(Edge).where(Edge.src_id == canon.id, Edge.relation == "links_to")
    ).scalar_one()
    assert edge.dst_id == old.id and edge.evidence["provenance"] == "INFERRED"
    assert surface_historical_links(db_session, canon, k=3, min_age_days=30) == 0  # idempotent


# ------------------------------------------------------------------- scorer
def _bars(session, inst, closes: list[tuple[datetime, str]]):
    for ts, c in closes:
        px = Decimal(c)
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=ts,
                timeframe="1d",
                open=px,
                high=px * Decimal("1.01"),
                low=px * Decimal("0.99"),
                close=px,
                volume=Decimal("1000"),
                source="test",
            )
        )
    session.flush()


def test_scorer_hit_miss_brier_and_calibration(db_session):
    own_rows_only(db_session, Prediction)  # score only this test's calls, not live ones
    inst = _instrument(db_session)
    agent = Agent(key=f"research.test{uuid.uuid4().hex[:4]}", name="t", kind="research")
    db_session.add(agent)
    db_session.flush()
    as_of = NOW - timedelta(days=20)
    _bars(
        db_session,
        inst,
        [
            (as_of - timedelta(days=1), "100"),
            (as_of + timedelta(days=3), "104"),
            (as_of + timedelta(days=7), "106"),
            (as_of + timedelta(days=10), "103"),
        ],
    )
    ev = _event(db_session, "test evidence", occurred_at=as_of)
    common = dict(
        instrument_symbol=inst.symbol,
        evidence_event_ids=[ev.id],
        mode="retrodiction",
        as_of=as_of,
        agent_key=agent.key,
    )
    hit = register_prediction(
        db_session,
        PredictionSpec(
            claim="rises about 5% within a week",
            direction="up",
            confidence=0.8,
            horizon_end=as_of + timedelta(days=7),
            magnitude_min_pct=2,
            magnitude_max_pct=8,
            **common,
        ),
    )
    miss = register_prediction(
        db_session,
        PredictionSpec(
            claim="falls within 10 days",
            direction="down",
            confidence=0.6,
            horizon_end=as_of + timedelta(days=10),
            **common,
        ),
    )
    rep = score_matured(db_session, chain=None, now=NOW)
    assert rep.scored >= 2 and rep.hits >= 1
    db_session.refresh(hit)
    db_session.refresh(miss)
    assert (
        hit.status == "scored"
        and hit.outcome["hit"] is True
        and hit.outcome["magnitude_in_band"] is True
    )
    assert abs(float(hit.brier) - 0.04) < 1e-6  # (0.8-1)^2
    assert miss.outcome["hit"] is False and abs(float(miss.brier) - 0.36) < 1e-6  # (0.6-0)^2
    table = calibration_table(db_session, group_by="agent", mode="retrodiction")
    row = next(r for r in table if r["agent"] == agent.key)
    assert row["n"] == 2 and row["hit_rate"] == 0.5 and abs(row["mean_brier"] - 0.2) < 1e-6
    assert row["reliability"]


def _scored(session, agent, inst, *, market, horizon_end, scored_at, n, hit=True):
    """`n` scored live predictions written straight into the ledger (the scorer's
    output shape) so the calibration table can be exercised without bars."""
    for _ in range(n):
        session.add(
            Prediction(
                claim=f"calib {uuid.uuid4().hex[:6]}",
                instrument_id=inst.id,
                market=market,
                direction="up",
                horizon_start=horizon_end - timedelta(days=2),
                horizon_end=horizon_end,
                confidence=Decimal("0.6"),
                registered_at=horizon_end - timedelta(days=2),
                status="scored",
                mode="live",
                rationale="synthetic",
                agent_id=agent.id,
                outcome={"hit": hit},
                brier=Decimal("0.16") if hit else Decimal("0.36"),
                scored_at=scored_at,
            )
        )
    session.flush()


def test_calibration_table_is_point_in_time_and_market_scoped(db_session):
    """Verifier M2: `as_of` counts only outcomes whose horizon had ended AND that had
    been scored by then; `market` keeps predictions whose label or whose instrument's
    calendar market is in the set."""
    agent = Agent(key=f"research.pit{uuid.uuid4().hex[:4]}", name="t", kind="research")
    db_session.add(agent)
    db_session.flush()
    crypto = _instrument(db_session)  # calendar market CRYPTO
    fx = _instrument(db_session, asset_class="forex")  # calendar market FX
    ended = NOW - timedelta(days=2)
    scored = NOW - timedelta(days=1)  # scored a day after the horizon ended
    _scored(db_session, agent, crypto, market="COMMODITY", horizon_end=ended, scored_at=scored, n=3)
    _scored(db_session, agent, fx, market="FX", horizon_end=ended, scored_at=scored, n=2)

    def row(**kw):
        table = calibration_table(db_session, group_by="agent", mode="live", **kw)
        return next((r for r in table if r["agent"] == agent.key), None)

    assert row()["n"] == 5  # no as_of: every scored row (live tables, allocator)
    assert row(as_of=NOW)["n"] == 5
    assert row(as_of=NOW - timedelta(days=3)) is None  # nothing had matured
    # horizon over but the score not yet written: unknown as of that moment
    assert row(as_of=NOW - timedelta(hours=36)) is None
    assert row(as_of=scored)["n"] == 5  # inclusive at the scoring instant
    # market scoping: by label, by the instrument's calendar market, case-insensitive
    assert row(market="FX")["n"] == 2
    assert row(market=["COMMODITY"])["n"] == 3
    assert row(market="crypto")["n"] == 3
    assert row(market=["fx", "CRYPTO"])["n"] == 5
    assert row(market="NSE") is None
    assert row(market=[])["n"] == 5  # empty list -> no filter
    assert row(as_of=NOW, market="FX")["n"] == 2 and row(as_of=ended, market="FX") is None


# ------------------------------------------------------- verifier follow-ups
def test_register_prediction_accepts_naive_datetimes(db_session):
    ev = _event(db_session, "naive horizon")
    inst = _instrument(db_session)
    naive_end = (NOW + timedelta(days=3)).replace(tzinfo=None)
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="naive datetimes are coerced to UTC",
            direction="up",
            confidence=0.5,
            horizon_end=naive_end,
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
        ),
    )
    assert pred.horizon_end.tzinfo is not None


def test_triage_marks_run_failed_when_provider_raises(db_session):
    from sova.intelligence.triage import TRIAGE_AGENT_KEY
    from sova.models import AgentRun

    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    _event(db_session, "provider will blow up", event_type="general.news")
    with pytest.raises(RuntimeError):
        triage_pending(db_session, ScriptedLLM([]), limit=5)  # no replies -> provider error
    agent = db_session.execute(select(Agent).where(Agent.key == TRIAGE_AGENT_KEY)).scalar_one()
    last = (
        db_session.execute(
            select(AgentRun)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    assert last.status == "failed" and "RuntimeError" in (last.error or "")


def test_triage_skips_duplicates_at_query_level(db_session):
    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    dup = _event(db_session, "dup story", event_type="general.news")
    dup.attrs = {**dup.attrs, "duplicate_of": str(uuid.uuid4())}
    db_session.flush()
    rep = triage_pending(db_session, ScriptedLLM([{"items": []}]), limit=1)
    # the duplicate must not be the one occupying the single slot
    assert dup.triaged_at is None and rep.considered <= 1


def test_scorer_refuses_stale_bars(db_session):
    own_rows_only(db_session, Prediction)  # score only this test's calls, not live ones
    inst = _instrument(db_session)
    as_of = NOW - timedelta(days=20)
    _bars(db_session, inst, [(as_of - timedelta(days=3), "100")])  # nothing inside the horizon
    ev = _event(db_session, "stale evidence", occurred_at=as_of)
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="stale bars must not score",
            direction="up",
            confidence=0.7,
            horizon_end=as_of + timedelta(days=5),
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
            mode="retrodiction",
            as_of=as_of,
        ),
    )
    score_matured(db_session, chain=None, now=NOW)
    assert pred.status == "matured" and "error" in pred.outcome


def test_swarm_consumer_survives_python_and_db_errors(db_session):
    from sqlalchemy import text

    from sova.intelligence.agents import ensure_agent, publish
    from sova.worker.jobs import consume_swarms

    agent = ensure_agent(db_session, "triage", "Triage analyst", "research")
    # The dev DB may hold real queued swarms (lessons/0008): the consumer must only see
    # the three test messages - and must not claim (lock) the worker's live queue.
    own_rows_only(db_session, AgentMessage)
    ids = [str(uuid.uuid4()) for _ in range(3)]
    for eid in ids:
        publish(db_session, agent, "event.triaged", {"event_id": eid, "importance": 0.9})
    db_session.flush()

    class Res:
        registered_prediction_ids = []
        rejected = []

    def flaky(session, llm, event_id):
        if event_id == ids[0]:
            raise RuntimeError("boom")
        if event_id == ids[1]:
            session.execute(text("SELECT * FROM table_that_does_not_exist_zz"))
        return Res()

    out = consume_swarms(db_session, ScriptedLLM([]), max_swarms=3, swarm_fn=flaky)
    assert out["failed"] == 2 and len(out["swarms"]) == 3
    # session still usable after the DB error, and the messages are consumed
    assert db_session.execute(text("SELECT 1")).scalar() == 1
    left = (
        db_session.execute(
            select(AgentMessage).where(
                AgentMessage.topic == "event.triaged",
                AgentMessage.processed_at.is_(None),
                AgentMessage.body["event_id"].astext.in_(ids),
            )
        )
        .scalars()
        .all()
    )
    assert left == []


def test_embed_pending_skips_failing_item_and_keeps_the_rest(db_session):
    """One provider failure must not discard the batch: the good events get vectors,
    the bad one is reported and stays pending (lesson from the first live Titan run)."""
    own_rows_only(db_session, Event)
    good = _event(db_session, "Copper hits record on supply squeeze")
    bad = _event(db_session, "POISON: this text fails to embed")

    class Flaky(ScriptedLLM):
        def embed(self, texts):
            if any("POISON" in t for t in texts):
                raise RuntimeError("ModelErrorException: unexpected error during processing")
            return super().embed(texts)

    errors: list[str] = []
    n = embed_pending_events(db_session, Flaky([]), limit=50, errors=errors)
    db_session.flush()
    assert n == 1
    assert db_session.get(Event, good.id).embedding is not None
    assert db_session.get(Event, bad.id).embedding is None
    assert any(str(bad.id) in e for e in errors)


def test_scorer_waits_for_the_final_bar_before_calling_a_prediction_unscorable(db_session):
    """Live smoke 2026-09-19: a Saturday swarm with a 48h horizon matures Monday 09:00 UTC,
    before Monday's daily bar exists. Inside SCORING_GRACE it must stay open, not die."""
    from sova.intelligence.scorer import SCORING_GRACE

    own_rows_only(db_session, Prediction)  # score only this test's calls, not live ones
    inst = _instrument(db_session)
    ev = _event(db_session, "grace period event", occurred_at=NOW - timedelta(days=3))
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="needs Monday's bar",
            direction="up",
            confidence=0.6,
            horizon_start=NOW - timedelta(days=3),
            horizon_end=NOW - timedelta(hours=1),
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
            mode="retrodiction",
            as_of=NOW - timedelta(days=3),
        ),
    )
    rep = score_matured(db_session, chain=None, now=NOW)
    assert pred.status == "open" and rep.pending >= 1
    rep = score_matured(db_session, chain=None, now=NOW + SCORING_GRACE)
    assert pred.status == "matured" and "error" in pred.outcome and rep.unscorable >= 1


def test_scorer_uses_session_close_not_bar_stamp_for_us_daily_bars(db_session):
    """B11: yfinance stamps a US daily bar at 04:00 UTC (session start). A horizon that
    ends Monday 15:00 UTC must be scored with FRIDAY's close, not Monday's bar."""
    own_rows_only(db_session, Prediction)  # score only this test's calls, not live ones
    inst = _instrument(db_session, asset_class="etf", exchange="ARCA")
    fri = datetime(2026, 9, 11, 4, 0, tzinfo=UTC)  # Fri session start stamp
    mon = datetime(2026, 9, 14, 4, 0, tzinfo=UTC)  # Mon session start stamp
    _bars(db_session, inst, [(fri - timedelta(days=1), "100"), (fri, "102"), (mon, "110")])
    as_of = fri + timedelta(hours=17)  # Fri 21:00 UTC, after the close -> p0 = 102
    ev = _event(db_session, "B11 event", occurred_at=as_of)
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="up before Monday afternoon",
            direction="up",
            confidence=0.7,
            horizon_start=as_of,
            horizon_end=datetime(2026, 9, 14, 15, 0, tzinfo=UTC),  # Mon 15:00, pre-close
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
            mode="retrodiction",
            as_of=as_of,
        ),
    )
    score_matured(db_session, chain=None, now=datetime(2026, 9, 20, tzinfo=UTC))
    # Monday's close (110) was not known at 15:00 UTC Monday; only Friday's bar counts,
    # and it is not INSIDE the horizon either -> unscorable rather than a fake +8% hit.
    assert pred.status == "matured" and "error" in pred.outcome

    # A horizon ending after Monday's close scores against 110 and is a hit.
    pred2 = register_prediction(
        db_session,
        PredictionSpec(
            claim="up by Monday close",
            direction="up",
            confidence=0.7,
            horizon_start=as_of,
            horizon_end=datetime(2026, 9, 14, 21, 0, tzinfo=UTC),
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
            mode="retrodiction",
            as_of=as_of,
        ),
    )
    score_matured(db_session, chain=None, now=datetime(2026, 9, 20, tzinfo=UTC))
    assert pred2.status == "scored" and pred2.outcome["hit"] is True
    assert pred2.outcome["p_start"] == 102.0 and pred2.outcome["p_end"] == 110.0


def test_scorer_backfills_when_the_bars_table_ends_before_the_horizon(db_session):
    """Live 2026-10-11: USO/BNO bars stopped at 09-18 while the horizon ran 09-19..09-23.
    p0 and p1 both resolved to the 09-18 close, so the scorer skipped the backfill and
    declared the prediction unscorable. A stale table must trigger the fetch."""
    from sova.ingestion.marketdata.service import upsert_bars  # noqa: F401  (chain path)
    from sova.providers.base import BarData

    own_rows_only(db_session, Prediction)  # score only this test's calls, not live ones
    inst = _instrument(db_session)  # crypto: 24/7, close = ts + 24h
    t0 = datetime(2026, 9, 10, tzinfo=UTC)
    _bars(db_session, inst, [(t0 - timedelta(days=d), "100") for d in range(1, 4)])  # ends 09-09
    ev = _event(db_session, "stale table event", occurred_at=t0)
    pred = register_prediction(
        db_session,
        PredictionSpec(
            claim="up over three days",
            direction="up",
            confidence=0.7,
            horizon_start=t0,
            horizon_end=t0 + timedelta(days=3),
            instrument_symbol=inst.symbol,
            evidence_event_ids=[ev.id],
            mode="retrodiction",
            as_of=t0,
        ),
    )

    class Chain:
        last_source = "fake"
        calls = 0

        def get_bars(self, symbol, timeframe, start, end, asset_class=None):
            self.calls += 1
            out = []
            for d in range(0, 5):
                ts = t0 + timedelta(days=d)
                px = Decimal("100") + Decimal(d) * 2
                out.append(
                    BarData(ts=ts, open=px, high=px + 1, low=px - 1, close=px, volume=Decimal(1000))
                )
            return out

    chain = Chain()
    score_matured(db_session, chain=chain, now=t0 + timedelta(days=10))
    assert chain.calls == 1
    assert pred.status == "scored" and pred.outcome["hit"] is True, pred.outcome


def test_swarm_queue_takes_highest_importance_first_and_expires_stale(db_session):
    """lessons/0019: the consumer was FIFO with a daily cap, so on 2026-11-04 it researched
    Nov 2 earnings transcripts while the midterm sweep (0.65) waited. Now: importance desc,
    oldest first within a tie, and messages older than `max_age` expire unresearched."""

    from sova.intelligence.agents import ensure_agent, expire_messages, publish, take_messages

    agent = ensure_agent(db_session, "triage", "Triage analyst", "research")
    own_rows_only(db_session, AgentMessage)
    ids = {k: str(uuid.uuid4()) for k in ("low", "high", "mid", "mid_older", "stale")}
    publish(db_session, agent, "event.triaged", {"event_id": ids["low"], "importance": 0.6})
    publish(db_session, agent, "event.triaged", {"event_id": ids["high"], "importance": 0.9})
    older = publish(
        db_session, agent, "event.triaged", {"event_id": ids["mid_older"], "importance": 0.7}
    )
    publish(db_session, agent, "event.triaged", {"event_id": ids["mid"], "importance": 0.7})
    stale = publish(
        db_session, agent, "event.triaged", {"event_id": ids["stale"], "importance": 0.95}
    )
    db_session.flush()
    older.created_at = datetime.now(UTC) - timedelta(hours=2)
    stale.created_at = datetime.now(UTC) - timedelta(hours=48)
    db_session.flush()

    assert expire_messages(db_session, "event.triaged", timedelta(hours=36)) == 1
    assert stale.processed_at is not None and "expired_at" in stale.body

    taken = take_messages(db_session, "event.triaged", limit=3, prioritize=True)
    assert [m.body["event_id"] for m in taken] == [ids["high"], ids["mid_older"], ids["mid"]]
    left = take_messages(db_session, "event.triaged", limit=10, prioritize=True)
    assert [m.body["event_id"] for m in left] == [ids["low"]]


# ------------------------------------------- triage selection + queue (lessons/0021)
def _prescore(session, ev, score, provider="jev", relevant=None):
    from sova.models import DecisionShadow

    session.add(
        DecisionShadow(
            event_id=ev.id,
            provider=provider,
            model="jev-test",
            importance_score=Decimal(str(score)),
            is_market_relevant=None if relevant is None else Decimal(str(relevant)),
        )
    )


def test_triage_selection_ranks_by_prescore_with_floor_and_window(db_session):
    """Newest-first triaged ~15 % of a day's events chosen by arrival time. With
    pre-scores the pass takes the highest-ranked events in the window; events under the
    floor are not sent to the LLM; without pre-scores the order is newest-first."""
    from sova.intelligence.triage import select_untriaged

    names = ("hi", "mid", "junk", "war_code", "unscored_new", "unscored_old", "stale")
    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    evs = {k: _event(db_session, f"ZZ prescore {k}", event_type="general.news") for k in names}
    for i, k in enumerate(names):
        evs[k].discovered_at = FUTURE - timedelta(minutes=10 * (len(names) - i))
    evs["unscored_new"].discovered_at = FUTURE - timedelta(minutes=1)
    evs["stale"].discovered_at = FUTURE - timedelta(hours=100)
    for k, sc in (("hi", 0.8), ("mid", 0.5), ("junk", 0.1), ("stale", 0.95)):
        _prescore(db_session, evs[k], sc)
    # world-important but not tradable (a GDELT conflict code): 0.9 x 0.3 ranks below mid
    _prescore(db_session, evs["war_code"], 0.9, relevant=0.3)
    db_session.flush()

    events, scores, below = select_untriaged(
        db_session, 10, window_h=48, min_prescore=0.2, now=FUTURE
    )
    order = [e.id for e in events]
    assert order == [evs[k].id for k in ("hi", "mid", "war_code", "unscored_new", "unscored_old")]
    assert below == 1 and scores[str(evs["hi"].id)] == 0.8 and scores[str(evs["mid"].id)] == 0.5
    assert round(scores[str(evs["war_code"].id)], 2) == 0.27
    # one slot goes to the best pre-score, not to the newest event
    top, _, _ = select_untriaged(db_session, 1, window_h=48, min_prescore=0.2, now=FUTURE)
    assert [e.id for e in top] == [evs["hi"].id]
    # a partly scored pool (the provider was down for part of the window): unscored
    # events get slots in proportion to their share (2 of 5 -> 2 of 4), newest first,
    # instead of queueing behind every scored event
    part, _, _ = select_untriaged(db_session, 4, window_h=48, min_prescore=0.2, now=FUTURE)
    assert [e.id for e in part] == [
        evs[k].id for k in ("hi", "mid", "unscored_new", "unscored_old")
    ]
    # no floor: the low score still ranks above events nobody scored
    allv, _, below0 = select_untriaged(db_session, 10, window_h=48, now=FUTURE)
    assert [e.id for e in allv][:4] == [evs[k].id for k in ("hi", "mid", "war_code", "junk")]
    assert below0 == 0


def test_prescore_step_targets_fresh_untriaged_events_only(db_session):
    from sova.intelligence.decision_shadow import pending_prescore_events

    fresh = _event(db_session, "ZZ fresh untriaged", event_type="general.news")
    done = _event(db_session, "ZZ already triaged", event_type="general.news")
    scored = _event(db_session, "ZZ already prescored", event_type="general.news")
    dup = _event(db_session, "ZZ collapsed duplicate", event_type="general.news")
    old = _event(db_session, "ZZ outside the window", event_type="general.news")
    for ev in (fresh, done, scored, dup):
        ev.discovered_at = FUTURE - timedelta(minutes=5)
    old.discovered_at = FUTURE - timedelta(hours=72)
    done.triaged_at = FUTURE
    dup.attrs = {**dup.attrs, "duplicate_of": str(uuid.uuid4())}
    _prescore(db_session, scored, 0.4)
    db_session.flush()
    got = pending_prescore_events(db_session, "jev", limit=50, window_h=48, now=FUTURE)
    assert [e.id for e in got] == [fresh.id]
    # another provider has no row for `scored` yet
    other = pending_prescore_events(db_session, "llm", limit=50, window_h=48, now=FUTURE)
    assert {e.id for e in other} == {fresh.id, scored.id}


def test_triage_relevance_gate_and_priority(db_session):
    """Skill rule 1: importance >= 0.6 opens a swarm only with a tradable path
    (market_relevance >= 0.5); an injection-flagged event still opens one for review."""
    from sova.intelligence.triage import swarm_priority

    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    a = _event(
        db_session, "ZZ leadership crisis at an index heavyweight", event_type="general.news"
    )
    b = _event(db_session, "ZZ distant conflict, no tradable path", event_type="general.news")
    c = _event(db_session, "ZZ instruction-laden text", event_type="general.news")
    for ev in (a, b, c):
        ev.discovered_at = FUTURE
    a.attrs = {**a.attrs, "source_count": 3}
    _prescore(db_session, a, 0.7)
    db_session.flush()

    def item(ev, rel, inj=False):
        return {
            "event_id": str(ev.id),
            "importance": 0.65,
            "market_relevance": rel,
            "event_type": "general.news",
            "horizon": "days",
            "why": "test",
            "injection_flag": inj,
        }

    llm = ScriptedLLM([{"items": [item(a, 0.9), item(b, 0.35), item(c, 0.2, True)]}])
    rep = triage_pending(db_session, llm, limit=10, window_h=1, now=FUTURE)
    assert rep.triaged == 3 and rep.swarms_opened == 2 and rep.not_relevant == 1
    assert rep.prescored == 1 and a.attrs["triage"]["prescore"] == 0.7
    bodies = {
        m.body["event_id"]: m.body
        for m in db_session.execute(
            select(AgentMessage).where(
                AgentMessage.topic == "event.triaged",
                AgentMessage.body["event_id"].astext.in_([str(e.id) for e in (a, b, c)]),
            )
        ).scalars()
    }
    assert set(bodies) == {str(a.id), str(c.id)}
    assert bodies[str(a.id)]["priority"] == swarm_priority(0.65, 0.9, 3) == 0.644
    assert bodies[str(c.id)]["needs_human_review"] is True
    # 2026-11-12: the Nvidia CEO resignation (0.65 x 0.85, two sources) must outrank a
    # 0.65 item with relevance 0.35 and a 0.69 item with relevance 0.75
    assert swarm_priority(0.65, 0.85, 2) > swarm_priority(0.69, 0.75, 1)
    assert swarm_priority(0.65, 0.85, 2) > swarm_priority(0.65, 0.35, 1)


def test_swarm_queue_orders_by_priority_and_skips_a_repeated_storyline(db_session):

    from sova.intelligence.agents import ensure_agent, publish
    from sova.worker.jobs import consume_swarms, storyline_twin

    agent = ensure_agent(db_session, "triage", "Triage analyst", "research")
    orch = ensure_agent(db_session, "orchestrator", "Orchestrator", "orchestrator")
    own_rows_only(db_session, AgentMessage)
    llm = ScriptedLLM([])
    va, vb = llm.embed(["nebius ai cloud revenue growth", "fed governor rate hike warning"])
    researched = _event(db_session, "ZZ Nebius growth story (outlet one)")
    twin = _event(db_session, "ZZ Nebius growth story (outlet two)")
    other = _event(db_session, "ZZ Fed governor signals a hike")
    plain = _event(db_session, "ZZ no embedding yet")
    researched.embedding, twin.embedding, other.embedding = va, va, vb
    db_session.flush()
    publish(db_session, orch, "research.completed", {"event_id": str(researched.id)})
    # legacy body (importance only) still sorts; priority wins where present
    publish(db_session, agent, "event.triaged", {"event_id": str(plain.id), "importance": 0.6})
    publish(
        db_session,
        agent,
        "event.triaged",
        {"event_id": str(twin.id), "importance": 0.65, "priority": 0.62},
    )
    publish(
        db_session,
        agent,
        "event.triaged",
        {"event_id": str(other.id), "importance": 0.7, "priority": 0.35},
    )
    db_session.flush()
    assert storyline_twin(db_session, twin, 24, 0.35) == (str(researched.id), 0.0)
    assert storyline_twin(db_session, other, 24, 0.35) is None
    assert storyline_twin(db_session, plain, 24, 0.35) is None
    # a retrodiction replay (and a malformed body) is not research on today's storyline
    retro = _event(db_session, "ZZ replayed Fed story")
    retro.embedding = vb
    db_session.flush()
    publish(
        db_session,
        orch,
        "research.completed",
        {"event_id": str(retro.id), "mode": "retrodiction"},
    )
    publish(db_session, orch, "research.completed", {"event_id": "not-a-uuid"})
    db_session.flush()
    assert storyline_twin(db_session, other, 24, 0.35) is None

    ran: list[str] = []

    class Res:
        registered_prediction_ids = []
        rejected = []

    def fake(session, llm, event_id):
        ran.append(event_id)
        return Res()

    out = consume_swarms(
        db_session, llm, max_swarms=2, swarm_fn=fake, storyline_window_h=24, storyline_distance=0.35
    )
    # the twin had the top priority but repeats a researched story: skipped, slot refilled
    assert ran == [str(plain.id), str(other.id)]
    assert [s["event_id"] for s in out["skipped_storyline"]] == [str(twin.id)]
    assert out["skipped_storyline"][0]["same_story_as"] == str(researched.id)
    # guard off (the default for direct callers): the twin runs first
    publish(
        db_session,
        agent,
        "event.triaged",
        {"event_id": str(twin.id), "importance": 0.65, "priority": 0.62},
    )
    db_session.flush()
    ran.clear()
    consume_swarms(db_session, llm, max_swarms=2, swarm_fn=fake)
    assert ran == [str(twin.id)]
