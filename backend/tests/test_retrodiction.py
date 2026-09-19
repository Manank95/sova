"""Retrodiction harness against live Postgres: fixture loading, episode event
selection, swarm pass-through with a time cutoff, scoring of what the swarm
registered, pending/capped handling, null-model comparison, AgentRun recording.

The swarm is always injected (`swarm_fn`); no LLM and no `sova.intelligence.swarm`
import is needed here."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from sova.intelligence.predictions import (
    PredictionSpec,
    PredictionValidationError,
    register_prediction,
)
from sova.intelligence.retrodiction import (
    HARNESS_AGENT_KEY,
    EpisodeSpec,
    compare_to_null,
    load_episode_fixture,
    run_retrodiction,
    select_episode_events,
)
from sova.models import Agent, AgentRun, Bar, Event, Instrument, Prediction
from tests.conftest import requires_db

pytestmark = requires_db

FIXTURE = Path(__file__).parent / "fixtures" / "retrodiction_episode.json"
AS_OF = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
NOW = datetime(2026, 7, 20, 0, 0, tzinfo=UTC)  # after every fixture bar


class ScriptedSwarm:
    """Injectable stand-in for `run_swarm`: registers one prediction per call
    (direction/confidence cycle through the given lists) and records kwargs."""

    def __init__(self, directions=("up",), confidences=(0.7,), horizon_days=7, symbol="ZZCL"):
        self.directions = list(directions)
        self.confidences = list(confidences)
        self.horizon_days = horizon_days
        self.symbol = symbol
        self.calls: list[dict] = []

    def __call__(
        self,
        session,
        llm,
        event_id,
        *,
        as_of=None,
        mode="live",
        max_predictions=5,
        time_cutoff=None,
    ):
        i = len(self.calls)
        self.calls.append(
            {
                "event_id": event_id,
                "as_of": as_of,
                "mode": mode,
                "time_cutoff": time_cutoff,
                "max_predictions": max_predictions,
            }
        )
        direction = self.directions[i % len(self.directions)]
        confidence = self.confidences[i % len(self.confidences)]
        pred = register_prediction(
            session,
            PredictionSpec(
                claim=f"{self.symbol} closes {direction} over {self.horizon_days} days after "
                f"event {event_id}",
                direction=direction,
                confidence=confidence,
                horizon_start=as_of,
                horizon_end=as_of + timedelta(days=self.horizon_days),
                instrument_symbol=self.symbol,
                evidence_event_ids=[event_id],
                mode=mode,
                as_of=as_of,
                rationale="scripted test swarm",
            ),
            actor_id="test.swarm",
        )
        return SimpleNamespace(
            parent_run_id=None,
            event_id=event_id,
            registered_prediction_ids=[pred.id],
            rejected=[],
            tokens_in=100,
            tokens_out=20,
            notes=[f"scripted #{i}"],
        )


def _event(session, title, occurred_at, importance, source_count=1, duplicate_of=None):
    attrs = {"source_count": source_count}
    if duplicate_of is not None:
        attrs["duplicate_of"] = str(duplicate_of)
    ev = Event(
        title=f"{title} {uuid.uuid4().hex[:6]}",
        event_type="test.retro",
        occurred_at=occurred_at,
        importance=Decimal(str(importance)) if importance is not None else None,
        dedup_key=f"retro-test:{uuid.uuid4().hex}",
        attrs=attrs,
    )
    session.add(ev)
    session.flush()
    return ev


def _harness_runs(session):
    return (
        session.execute(
            select(AgentRun)
            .join(Agent, Agent.id == AgentRun.agent_id)
            .where(Agent.key == HARNESS_AGENT_KEY)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------- fixture


def test_fixture_loads_and_is_idempotent(db_session):
    first = load_episode_fixture(db_session, FIXTURE)
    assert first["as_of"] == AS_OF
    assert set(first["events"]) == {"hormuz", "opec", "tech"}
    assert set(first["instruments"]) == {"ZZCL"} and len(first["entities"]) == 3
    assert first["bars"] == 45

    inst = db_session.get(Instrument, first["instruments"]["ZZCL"])
    assert (inst.exchange, inst.asset_class) == ("TEST", "future")
    assert inst.entity_id == first["entities"]["ZZ Fixture Crude"]
    n_bars = db_session.execute(
        select(func.count()).select_from(Bar).where(Bar.instrument_id == inst.id)
    ).scalar_one()
    assert n_bars == 45
    close = {
        b.ts.date().isoformat(): b.close
        for b in db_session.execute(select(Bar).where(Bar.instrument_id == inst.id)).scalars()
    }
    assert close["2026-06-17"] > close["2026-06-10"] * Decimal("1.05")  # the +6% move

    second = load_episode_fixture(db_session, FIXTURE)
    assert second["events"] == first["events"] and second["instruments"] == first["instruments"]
    n_events = db_session.execute(
        select(func.count()).select_from(Event).where(Event.dedup_key.like("retro-fixture:%"))
    ).scalar_one()
    assert n_events == 3


# --------------------------------------------------------------------------- selection


def test_select_episode_events_orders_caps_and_filters(db_session):
    fx = load_episode_fixture(db_session, FIXTURE)
    ordered = select_episode_events(db_session, EpisodeSpec(as_of=AS_OF, window_hours=48))
    assert [e.id for e in ordered] == [fx["events"][k] for k in ("hormuz", "opec", "tech")]

    capped = select_episode_events(db_session, EpisodeSpec(as_of=AS_OF, max_events=2))
    assert [e.id for e in capped] == [fx["events"]["hormuz"], fx["events"]["opec"]]

    important = select_episode_events(db_session, EpisodeSpec(as_of=AS_OF, min_importance=0.5))
    assert {e.id for e in important} == {fx["events"]["hormuz"], fx["events"]["opec"]}

    # Duplicates and anything after as_of never make it in; the window is (start, as_of].
    dup = _event(
        db_session,
        "Hormuz dup",
        AS_OF - timedelta(hours=1),
        0.99,
        9,
        duplicate_of=fx["events"]["hormuz"],
    )
    future = _event(db_session, "After cutoff", AS_OF + timedelta(hours=1), 0.99, 9)
    at_edge_in = _event(db_session, "Exactly as_of", AS_OF, 0.05)
    at_edge_out = _event(db_session, "Exactly window start", AS_OF - timedelta(hours=48), 0.99)
    inside = _event(db_session, "Just inside window", AS_OF - timedelta(hours=47), 0.10)
    got = {e.id for e in select_episode_events(db_session, EpisodeSpec(as_of=AS_OF, max_events=50))}
    assert dup.id not in got and future.id not in got and at_edge_out.id not in got
    assert at_edge_in.id in got and inside.id in got

    # Same importance as OPEC (0.80) but more corroborating sources -> ranks ahead of it.
    corroborated = _event(db_session, "OPEC follow-up", AS_OF - timedelta(hours=2), 0.80, 5)
    top3 = select_episode_events(db_session, EpisodeSpec(as_of=AS_OF, max_events=3))
    assert [e.id for e in top3] == [fx["events"]["hormuz"], corroborated.id, fx["events"]["opec"]]


# --------------------------------------------------------------------------- harness


def test_run_scores_up_prediction_as_hit_and_records_run(db_session):
    fx = load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm(directions=["up"], confidences=[0.7], horizon_days=7)
    spec = EpisodeSpec(as_of=AS_OF, max_events=1, label="hormuz-up")

    rep = run_retrodiction(db_session, llm=None, spec=spec, swarm_fn=swarm, now=NOW)

    assert (rep.label, rep.as_of) == ("hormuz-up", AS_OF)
    assert (rep.events_considered, rep.swarms_run, rep.swarms_failed) == (1, 1, 0)
    assert (rep.predictions_registered, rep.predictions_scored, rep.hits) == (1, 1, 1)
    assert rep.mean_brier == pytest.approx(0.09)  # (0.7 - 1)^2
    assert (rep.tokens_in, rep.tokens_out) == (100, 20)
    row = rep.per_prediction[0]
    assert row["status"] == "scored" and row["hit"] is True
    assert row["instrument"] == "ZZCL" and row["realized_direction"] == "up"
    assert row["event_id"] == str(fx["events"]["hormuz"])
    # B11 session-close semantics: at 12:00 UTC the 06-10 close (70.30) is not yet known,
    # so the baseline is 06-09 (69.95) and the end is the 06-16 close (74.30): +6.22%
    assert row["return_pct"] == pytest.approx(6.22, abs=0.01)

    pred = db_session.get(Prediction, uuid.UUID(row["prediction_id"]))
    assert pred.status == "scored" and pred.mode == "retrodiction" and pred.as_of == AS_OF
    assert pred.brier == Decimal("0.09000") and pred.outcome["hit"] is True

    runs = _harness_runs(db_session)
    assert runs and runs[0].id == rep.run_id
    run = runs[0]
    agent = db_session.get(Agent, run.agent_id)
    assert (agent.key, agent.kind) == (HARNESS_AGENT_KEY, "risk")
    assert run.status == "succeeded" and run.trigger == "manual"
    assert run.input["spec"]["as_of"] == AS_OF.isoformat() and run.input["spec"]["max_events"] == 1
    assert run.output["predictions_scored"] == 1 and run.output["hits"] == 1
    assert run.output["prediction_ids"] == [row["prediction_id"]]
    assert (run.tokens_in, run.tokens_out) == (100, 20)
    assert any("null models" in n for n in rep.notes)


def test_run_scores_down_prediction_as_miss(db_session):
    load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm(directions=["down"], confidences=[0.6], horizon_days=7)
    rep = run_retrodiction(
        db_session, None, EpisodeSpec(as_of=AS_OF, max_events=1), swarm_fn=swarm, now=NOW
    )
    assert (rep.predictions_scored, rep.hits) == (1, 0)
    assert rep.mean_brier == pytest.approx(0.36)  # (0.6 - 0)^2
    row = rep.per_prediction[0]
    assert row["status"] == "scored" and row["hit"] is False and row["realized_direction"] == "up"
    assert rep.null_models["beats_always_up"] is False  # always-up would have nailed this one


def test_run_leaves_unmatured_prediction_pending(db_session):
    load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm(directions=["up"], confidences=[0.7], horizon_days=20)
    rep = run_retrodiction(
        db_session,
        None,
        EpisodeSpec(as_of=AS_OF, max_events=1),
        swarm_fn=swarm,
        now=AS_OF + timedelta(days=10),
    )
    assert (rep.predictions_registered, rep.predictions_scored, rep.predictions_pending) == (
        1,
        0,
        1,
    )
    assert rep.mean_brier is None and rep.hits == 0
    assert rep.per_prediction[0]["status"] == "pending"
    assert any("pending" in n for n in rep.notes)
    pred = db_session.get(Prediction, uuid.UUID(rep.per_prediction[0]["prediction_id"]))
    assert pred.status == "open" and pred.brier is None
    assert _harness_runs(db_session)[0].status == "succeeded"


def test_run_excludes_predictions_beyond_horizon_cap(db_session):
    load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm(directions=["up"], confidences=[0.7], horizon_days=40)
    rep = run_retrodiction(
        db_session,
        None,
        EpisodeSpec(as_of=AS_OF, max_events=1, horizon_cap_days=30),
        swarm_fn=swarm,
        now=NOW,
    )
    assert rep.predictions_registered == 1 and rep.predictions_scored == 0
    assert rep.per_prediction[0]["status"] == "horizon_capped"
    assert any("horizon cap" in n for n in rep.notes)


def test_compare_to_null_gives_sensible_baselines(db_session):
    load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm(directions=["up", "down", "up"], confidences=[0.7, 0.6, 0.8])
    rep = run_retrodiction(
        db_session, None, EpisodeSpec(as_of=AS_OF, max_events=3), swarm_fn=swarm, now=NOW
    )
    assert (rep.swarms_run, rep.predictions_scored, rep.hits) == (3, 3, 2)
    expected_model = (0.09 + 0.36 + 0.04) / 3
    assert rep.mean_brier == pytest.approx(expected_model, abs=1e-4)

    nm = compare_to_null(rep)
    assert nm == rep.null_models
    assert nm["n"] == 3
    assert nm["coin_flip_brier"] == pytest.approx(0.25)
    assert nm["always_up_brier"] == pytest.approx((0.55 - 1.0) ** 2)  # every realized move was up
    assert nm["up_rate"] == 1.0 and nm["hit_rate"] == pytest.approx(2 / 3, abs=1e-4)
    assert nm["model_brier"] == pytest.approx(expected_model, abs=1e-4)
    assert nm["beats_coin_flip"] is True and nm["beats_always_up"] is True
    assert nm["model_minus_coin_flip"] == pytest.approx(expected_model - 0.25, abs=1e-4)
    assert any("coin-flip" in n and "always-up" in n for n in rep.notes)

    empty = compare_to_null(rep.__class__(label=None, as_of=AS_OF))
    assert empty["n"] == 0 and empty["model_brier"] is None and empty["beats_coin_flip"] is None


def test_swarm_receives_cutoff_as_of_and_mode(db_session):
    fx = load_episode_fixture(db_session, FIXTURE)
    swarm = ScriptedSwarm()
    spec = EpisodeSpec(as_of=AS_OF.replace(tzinfo=None), max_events=3)  # naive -> UTC
    rep = run_retrodiction(db_session, None, spec, swarm_fn=swarm, now=NOW)
    assert rep.swarms_run == 3 and len(swarm.calls) == 3
    for call in swarm.calls:
        assert call["as_of"] == AS_OF and call["time_cutoff"] == AS_OF
        assert call["mode"] == "retrodiction"
    assert [c["event_id"] for c in swarm.calls] == [
        fx["events"][k] for k in ("hormuz", "opec", "tech")
    ]
    assert rep.tokens_in == 300 and any("scripted #0" in n for n in rep.notes)


def test_swarm_failures_land_in_notes_and_roll_back(db_session):
    """Policy: a swarm that raises (incl. PredictionValidationError from
    register_prediction) does not abort the episode. Its writes are rolled back to
    the savepoint, the error is recorded in notes, and the AgentRun is marked
    failed only when every swarm failed."""
    load_episode_fixture(db_session, FIXTURE)

    def no_as_of_swarm(session, llm, event_id, *, as_of=None, mode="live", time_cutoff=None, **_):
        with pytest.raises(PredictionValidationError, match="as_of"):
            register_prediction(
                session,
                PredictionSpec(
                    claim="ZZCL rallies after the seizure (bad: retrodiction without as_of)",
                    direction="up",
                    confidence=0.7,
                    horizon_end=as_of + timedelta(days=7),
                    instrument_symbol="ZZCL",
                    evidence_event_ids=[event_id],
                    mode="retrodiction",
                    as_of=None,
                ),
            )
        # re-raise as the swarm would if it did not guard the call itself
        raise PredictionValidationError("retrodiction predictions need as_of")

    rep = run_retrodiction(
        db_session, None, EpisodeSpec(as_of=AS_OF, max_events=1), swarm_fn=no_as_of_swarm, now=NOW
    )
    assert (rep.events_considered, rep.swarms_run, rep.swarms_failed) == (1, 0, 1)
    assert rep.predictions_registered == 0
    assert any("PredictionValidationError" in n and "as_of" in n for n in rep.notes)
    run = db_session.get(AgentRun, rep.run_id)
    assert run.status == "failed" and "1 swarm(s) failed" in run.error

    # A swarm that writes and then blows up leaves nothing behind (SAVEPOINT rollback),
    # and the session stays usable for the remaining events.
    inner = ScriptedSwarm(directions=["up"], confidences=[0.7])
    marker = f"boom-{uuid.uuid4().hex[:6]}"

    def flaky(session, llm, event_id, **kw):
        res = inner(session, llm, event_id, **kw)
        if len(inner.calls) == 1:
            raise RuntimeError(marker)
        return res

    rep2 = run_retrodiction(
        db_session, None, EpisodeSpec(as_of=AS_OF, max_events=2), swarm_fn=flaky, now=NOW
    )
    assert (rep2.swarms_run, rep2.swarms_failed) == (1, 1)
    assert rep2.predictions_registered == 1 and rep2.predictions_scored == 1
    assert any(marker in n for n in rep2.notes)
    n_retro = db_session.execute(
        select(func.count())
        .select_from(Prediction)
        .where(
            Prediction.mode == "retrodiction",
            Prediction.as_of == AS_OF,
            Prediction.rationale == "scripted test swarm",
        )
    ).scalar_one()
    assert n_retro == 1  # the rolled-back swarm's prediction is gone
    assert db_session.get(AgentRun, rep2.run_id).status == "succeeded"


def test_run_rejects_as_of_in_the_future(db_session):
    with pytest.raises(ValueError, match="as_of"):
        run_retrodiction(
            db_session,
            None,
            EpisodeSpec(as_of=NOW + timedelta(days=1)),
            swarm_fn=ScriptedSwarm(),
            now=NOW,
        )
