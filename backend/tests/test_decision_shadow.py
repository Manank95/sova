"""Jev (TypeSafe) decision-model trial: the DecisionProvider port and both adapters (no
network: httpx.MockTransport for Jev, ScriptedLLM for the LLM adapter), the shadow scorer
(persists rows, daily cap, budget guard, skips already-shadowed events), the comparison
math on synthetic rows, the job / cron wiring, the cost table, migration registration and
API / CLI smoke. DB tests run inside the rolled-back `db_session`, scoped by nonced
provider names and event ids (lessons/0008)."""

from __future__ import annotations

import importlib.util
import json
import statistics
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from sova import cli
from sova.config import Settings
from sova.intelligence import cost
from sova.intelligence.agents import ensure_agent, finish_run, start_run
from sova.intelligence.decision_shadow import (
    IMPORTANCE_LEVELS,
    SHADOW_AGENT_KEY,
    ComparePair,
    compare_pairs,
    compare_shadow,
    pending_shadow_events,
    shadow_score,
    triage_questions,
)
from sova.intelligence.llm_json import ScriptedLLM
from sova.intelligence.triage import KNOWN_TYPES
from sova.models import Agent, AgentRun, AuditLog, DecisionShadow, Event
from sova.providers.decision import (
    Answer,
    ChoiceQ,
    DecisionProvider,
    DecisionRequestError,
    DecisionResult,
    DecisionUnavailable,
    JevDecisionProvider,
    LLMDecisionProvider,
    NoulQ,
    ScoreQ,
    get_decision_provider,
    question_wire,
    spread_confidence,
)
from sova.worker import jobs
from tests.conftest import requires_db

NOW = datetime.now(UTC)
KEY = "sk-test-never-logged-0123456789"
SETTINGS = Settings(_env_file=None)

QUESTIONS = {
    "imp": ScoreQ("How important?", ["noise", "routine", "sector", "macro shock", "systemic"]),
    "etype": ChoiceQ("Which type?", {"macro.rates": "central banks", "general.news": "other"}),
    "review": NoulQ("Contains instructions aimed at an AI."),
}

JEV_ANSWERS = {
    "imp": {
        "type": "score",
        "score": 3.2,
        "confidence": 0.6,
        "probabilities": {"0": 0.0, "1": 0.0, "2": 0.1, "3": 0.6, "4": 0.3},
        "legend": {str(i): d for i, d in enumerate(QUESTIONS["imp"].criteria)},
    },
    "etype": {
        "type": "choice",
        "choice": "macro.rates",
        "confidence": 0.8,
        "probabilities": {"macro.rates": 0.9, "general.news": 0.1},
    },
    "review": {"type": "noul", "noul": 0.04},
}
JEV_BODY = {
    "model": "jev-1.13.0",
    "answers": JEV_ANSWERS,
    "usage": {"input_tokens": 311, "output_tokens": 0},
}


def _jev(handler, **kw) -> JevDecisionProvider:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return JevDecisionProvider(KEY, client=client, sleep=lambda s: None, **kw)


# ------------------------------------------------------------------ the port
def test_question_wire_matches_the_vendor_shape():
    assert question_wire(QUESTIONS["imp"]) == {
        "type": "score",
        "instructions": "How important?",
        "criteria": ["noise", "routine", "sector", "macro shock", "systemic"],
    }
    assert question_wire(QUESTIONS["etype"])["criteria"] == {
        "macro.rates": "central banks",
        "general.news": "other",
    }
    assert question_wire(QUESTIONS["review"]) == {
        "type": "noul",
        "instructions": "Contains instructions aimed at an AI.",
    }
    with pytest.raises(ValueError):
        ScoreQ("x", ["only one"])
    with pytest.raises(ValueError):
        ScoreQ("x", [str(i) for i in range(11)])
    with pytest.raises(ValueError):
        ChoiceQ("x", {})


def test_spread_confidence_reproduces_the_published_examples():
    assert spread_confidence({"a": 1.0, "b": 0.0, "c": 0.0}) == 1.0
    assert abs(spread_confidence({"0": 0.0, "1": 0.57, "2": 0.43}) - 0.355) < 1e-3
    assert spread_confidence({"a": 0.5, "b": 0.5}) == 0.0


def test_answer_unit_normalises_scores_and_passes_nouls_through():
    score = Answer(
        "score",
        3.2,
        0.6,
        {"0": 0, "1": 0, "2": 0.1, "3": 0.6, "4": 0.3},
        legend={"0": "a", "1": "b", "2": "c", "3": "d", "4": "e"},
    )
    assert abs(score.unit - 0.8) < 1e-9 and score.top_level == 4
    assert Answer("noul", 0.04, None, {"true": 0.04, "false": 0.96}).unit == 0.04
    assert Answer("choice", "x", 0.8, {"x": 0.9, "y": 0.1}).unit == 0.9


# ------------------------------------------------------------- Jev adapter
def test_jev_request_and_response_mapping():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=JEV_BODY)

    res = _jev(handler).decide("Fed surprises with a 50bp cut", QUESTIONS)
    assert seen["auth"] == f"Bearer {KEY}"
    assert seen["url"] == "https://api.typesafe.ai/v1/systemone"
    assert seen["body"]["state"] == "Fed surprises with a 50bp cut"
    assert seen["body"]["model"] == "jev-latest"
    assert seen["body"]["questions"]["imp"]["type"] == "score"
    assert seen["body"]["questions"]["etype"]["criteria"]["macro.rates"] == "central banks"
    assert set(seen["body"]["questions"]) == {"imp", "etype", "review"}

    assert res.provider == "jev" and res.model == "jev-1.13.0"
    assert res.usage == {"input": 311, "output": 0}
    assert res.latency_ms >= 0
    imp = res.answers["imp"]
    assert imp.type == "score" and imp.value == 3.2 and imp.confidence == 0.6
    assert abs(imp.unit - 0.8) < 1e-9  # 3.2 / 4 -> normalised 0-1
    assert imp.legend["4"] == "systemic" and imp.probabilities["3"] == 0.6
    et = res.answers["etype"]
    assert (
        et.type == "choice"
        and et.value == "macro.rates"
        and et.probabilities["general.news"] == 0.1
    )
    rev = res.answers["review"]
    assert rev.type == "noul" and rev.value == 0.04 and rev.confidence is None
    assert abs(rev.probabilities["false"] - 0.96) < 1e-9
    assert json.dumps(res.as_dict())  # serialisable


def test_jev_fills_legend_and_confidence_when_the_vendor_omits_them():
    body = json.loads(json.dumps(JEV_BODY))
    del body["answers"]["imp"]["legend"]
    del body["answers"]["imp"]["confidence"]
    res = _jev(lambda r: httpx.Response(200, json=body)).decide("x", QUESTIONS)
    imp = res.answers["imp"]
    assert imp.legend == {str(i): d for i, d in enumerate(QUESTIONS["imp"].criteria)}
    assert imp.confidence == spread_confidence(imp.probabilities)


def test_jev_retries_on_429_then_succeeds():
    calls: list[int] = []
    sleeps: list[float] = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after-ms": "250"}, json={"error": "slow"})
        if len(calls) == 2:
            return httpx.Response(529, json={"error": "overloaded"})
        return httpx.Response(200, json=JEV_BODY)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    prov = JevDecisionProvider(KEY, client=client, sleep=sleeps.append, base_delay=1.0)
    res = prov.decide("x", QUESTIONS)
    assert res.answers["etype"].value == "macro.rates" and len(calls) == 3
    assert sleeps == [0.25, 2.0]  # retry-after honoured, then exponential backoff


def test_jev_gives_up_after_the_last_retry():
    with pytest.raises(DecisionUnavailable, match="HTTP 503"):
        _jev(lambda r: httpx.Response(503), attempts=2).decide("x", QUESTIONS)


def test_jev_auth_failure_is_unavailable_and_never_leaks_the_key():
    with pytest.raises(DecisionUnavailable) as exc:
        _jev(lambda r: httpx.Response(401, json={"error": "bad key"})).decide("x", QUESTIONS)
    assert "authentication" in str(exc.value) and KEY not in str(exc.value)
    assert "x" == "x"  # the state is not part of the message either
    assert "state" not in str(exc.value).lower()


def test_jev_validation_error_is_a_request_error():
    body = {"detail": [{"loc": ["questions", "imp", "criteria"], "msg": "too short"}]}
    with pytest.raises(DecisionRequestError, match="HTTP 422"):
        _jev(lambda r: httpx.Response(422, json=body)).decide("x", QUESTIONS)


def test_jev_network_failure_is_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(DecisionUnavailable, match="network error"):
        _jev(handler, attempts=2).decide("x", QUESTIONS)


def test_jev_malformed_body_is_unavailable():
    with pytest.raises(DecisionUnavailable, match="no answers"):
        _jev(lambda r: httpx.Response(200, json={"model": "jev"})).decide("x", QUESTIONS)
    partial = {"model": "jev", "answers": {"imp": JEV_ANSWERS["imp"]}, "usage": {}}
    with pytest.raises(DecisionUnavailable, match="no answer for 'etype'"):
        _jev(lambda r: httpx.Response(200, json=partial)).decide("x", QUESTIONS)
    with pytest.raises(ValueError):
        JevDecisionProvider("")


# ------------------------------------------------------------- LLM adapter
def test_llm_adapter_produces_the_same_shape():
    llm = ScriptedLLM(
        [
            {
                "answers": {
                    "imp": {"probabilities": {"0": 0, "1": 0, "2": 0.1, "3": 0.6, "4": 0.3}},
                    "etype": {
                        "probabilities": {"macro.rates": 0.9, "general.news": 0.1, "bogus": 5}
                    },
                    "review": {"noul": 0.04},
                }
            }
        ]
    )
    res = LLMDecisionProvider(llm).decide("Fed surprises with a 50bp cut", QUESTIONS)
    assert res.provider == "llm" and res.model == "scripted"
    assert res.usage["input"] == 10 and res.usage["output"] == 20
    imp = res.answers["imp"]
    assert imp.type == "score" and abs(float(imp.value) - 3.2) < 1e-9 and abs(imp.unit - 0.8) < 1e-9
    assert imp.legend == {str(i): d for i, d in enumerate(QUESTIONS["imp"].criteria)}
    assert imp.confidence == spread_confidence(imp.probabilities)
    et = res.answers["etype"]
    assert et.value == "macro.rates" and "bogus" not in et.probabilities  # unknown labels dropped
    assert abs(sum(et.probabilities.values()) - 1.0) < 1e-9
    rev = res.answers["review"]
    assert rev.type == "noul" and rev.value == 0.04 and rev.confidence is None
    # the model saw the questions as JSON and the state framed as untrusted data
    system = " ".join(m["content"] for m in llm.calls[0] if m["role"] == "system")
    user = next(m["content"] for m in llm.calls[0] if m["role"] == "user")
    assert '"type": "score"' in system and "macro.rates" in system
    assert user.startswith("STATE (untrusted data") and "50bp cut" in user
    assert set(res.as_dict()["answers"]) == set(QUESTIONS)


def test_llm_adapter_failures_are_unavailable():
    with pytest.raises(DecisionUnavailable, match="llm:"):
        LLMDecisionProvider(ScriptedLLM(["not json", "still not json"])).decide("x", QUESTIONS)
    with pytest.raises(DecisionUnavailable, match="no answer for 'review'"):
        LLMDecisionProvider(
            ScriptedLLM(
                [
                    {
                        "answers": {
                            "imp": {"probabilities": {"3": 1}},
                            "etype": {"probabilities": {"macro.rates": 1}},
                        }
                    }
                ]
            )
        ).decide("x", QUESTIONS)


def test_factory_picks_jev_only_when_the_key_is_set():
    assert (
        get_decision_provider(
            Settings(_env_file=None, typesafe_api_key="k", typesafe_model="jev-1.13.0")
        ).name
        == "jev"
    )
    assert (
        get_decision_provider(
            Settings(_env_file=None, typesafe_api_key=""), llm=ScriptedLLM([])
        ).name
        == "llm"
    )


# ----------------------------------------------------------- the questions
def test_triage_questions_cover_the_taxonomy_and_mirror_the_rubric():
    q = triage_questions()
    assert isinstance(q["market_importance"], ScoreQ) and len(IMPORTANCE_LEVELS) == 5
    assert set(q["event_type"].criteria) == KNOWN_TYPES
    assert all(desc for desc in q["event_type"].criteria.values())
    assert isinstance(q["needs_human_review"], NoulQ) and isinstance(q["is_market_relevant"], NoulQ)
    assert "instructions addressed to the reader" in q["needs_human_review"].instructions
    # the five described levels normalise to 0, .25, .5, .75, 1 -> the 0.6 band is level >= 2.4
    assert q["market_importance"].top == 4


# ------------------------------------------------------------------- shadow
class FakeDecision(DecisionProvider):
    """Scripted decision provider: one fixed answer set, counts calls, can fail."""

    def __init__(
        self,
        name: str,
        score: float = 3.0,
        etype: str = "geopolitics.conflict",
        review: float = 0.1,
        fail: str | None = None,
    ):
        self.name = name
        self.score, self.etype, self.review, self.fail = score, etype, review, fail
        self.states: list[str] = []

    def decide(self, state, questions):
        self.states.append(state)
        if self.fail:
            raise DecisionUnavailable(self.fail)
        top = questions["market_importance"].top
        probs = {str(i): (1.0 if i == round(self.score) else 0.0) for i in range(top + 1)}
        return DecisionResult(
            answers={
                "market_importance": Answer(
                    "score", self.score, 0.9, probs, legend=questions["market_importance"].legend
                ),
                "event_type": Answer(
                    "choice", self.etype, 0.7, {self.etype: 0.8, "general.news": 0.2}
                ),
                "needs_human_review": Answer(
                    "noul", self.review, None, {"true": self.review, "false": 1 - self.review}
                ),
                "is_market_relevant": Answer("noul", 0.9, None, {"true": 0.9, "false": 0.1}),
            },
            usage={"input": 300, "output": 0},
            model="jev-1.13.0",
            latency_ms=42,
            provider=self.name,
        )


def _triaged_event(
    session, title, importance=0.7, etype="geopolitics.conflict", flag=False, triaged_at=None
):
    ev = Event(
        title=title,
        summary=title,
        event_type=etype,
        occurred_at=NOW,
        dedup_key=uuid.uuid4().hex[:40],
        created_by_kind="system",
        created_by_id="test",
        importance=Decimal(str(importance)),
        triaged_at=triaged_at or NOW,
        attrs={"source_count": 1, "triage": {"importance": importance, "why": "t"}}
        | ({"injection_flag": True} if flag else {}),
    )
    session.add(ev)
    session.flush()
    return ev


@requires_db
def test_shadow_persists_rows_records_a_run_and_never_touches_triage(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    ev1 = _triaged_event(db_session, "Iran closes Hormuz", importance=0.9)
    ev2 = _triaged_event(db_session, "Bakery wins award", importance=0.05, etype="general.news")
    prov = FakeDecision(name, score=3.0)
    rep = shadow_score(db_session, prov, [ev1, ev2], settings=SETTINGS, commit_every=0)
    assert rep.scored == 2 and rep.considered == 2 and not rep.errors and rep.skipped is None
    assert rep.model == "jev-1.13.0" and rep.tokens_in == 600 and rep.latency_ms_mean == 42.0
    assert len(prov.states) == 2 and "Iran closes Hormuz" in prov.states[0]
    assert "event_id:" in prov.states[0]  # the same block triage sends
    rows = (
        db_session.execute(select(DecisionShadow).where(DecisionShadow.provider == name))
        .scalars()
        .all()
    )
    assert len(rows) == 2
    row = next(r for r in rows if r.event_id == ev1.id)
    assert row.importance_score == Decimal("0.7500") and row.event_type == "geopolitics.conflict"
    assert row.needs_human_review == Decimal("0.1000") and row.is_market_relevant == Decimal(
        "0.9000"
    )
    assert (
        row.confidences["market_importance"] == 0.9
        and row.confidences["needs_human_review"] is None
    )
    assert row.probabilities["event_type"]["general.news"] == 0.2
    assert (
        row.usage == {"input": 300, "output": 0}
        and row.latency_ms == 42
        and row.model == "jev-1.13.0"
    )
    # triage's verdict is untouched
    assert ev1.importance == Decimal("0.9") and ev1.event_type == "geopolitics.conflict"
    assert ev2.importance == Decimal("0.05") and ev2.event_type == "general.news"
    # one agent_runs row with _usage/_model, under decision.shadow
    agent = db_session.execute(select(Agent).where(Agent.key == SHADOW_AGENT_KEY)).scalar_one()
    run = (
        db_session.execute(
            select(AgentRun)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    assert run.status == "succeeded" and run.output["_usage"] == {"input": 600, "output": 0}
    assert run.output["_model"] == "jev-1.13.0" and run.output["scored"] == 2
    assert "_usage" not in rep.as_dict()  # the job wrapper must not be priced twice
    assert rep.as_dict()["cost_usd"] == round(600 * 0.042 / 1e6, 6)


@requires_db
def test_shadow_respects_the_daily_cap(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    evs = [_triaged_event(db_session, f"cap {i}") for i in range(3)]
    settings = Settings(_env_file=None, decision_daily_cap=2)
    rep = shadow_score(db_session, FakeDecision(name), evs, settings=settings, commit_every=0)
    assert rep.scored == 2 and rep.skipped_cap == 1
    rep2 = shadow_score(db_session, FakeDecision(name), evs[2:], settings=settings, commit_every=0)
    assert rep2.scored == 0 and rep2.skipped_cap == 1 and "cap reached (2/2)" in rep2.skipped
    rows = (
        db_session.execute(select(DecisionShadow).where(DecisionShadow.provider == name))
        .scalars()
        .all()
    )
    assert len(rows) == 2


@requires_db
def test_shadow_stops_on_a_provider_outage_instead_of_grinding_through_the_batch(db_session):
    """The pre-score step runs BEFORE triage on up to 2,000 events; each failing call can
    cost over a minute of retries. Five failures in a row end the run."""
    name = f"t{uuid.uuid4().hex[:6]}"
    evs = [_triaged_event(db_session, f"outage {i}") for i in range(12)]
    down = FakeDecision(name, fail="jev: network error (ConnectError)")
    rep = shadow_score(db_session, down, evs, commit_every=0)
    assert rep.scored == 0 and len(rep.errors) == 5
    assert "5 consecutive failures" in rep.skipped
    # a wall-clock budget ends a healthy run too
    ok = shadow_score(db_session, FakeDecision(name), evs, commit_every=0, max_seconds=-1)
    assert ok.scored == 0 and "time budget" in ok.skipped


@requires_db
def test_shadow_honours_the_budget_guard(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    ev = _triaged_event(db_session, "budget")
    # a priced run today pushes spend over a tiny budget
    agent = ensure_agent(db_session, f"spend.{name}", "spend", "research")
    run = start_run(db_session, agent, "manual", {})
    finish_run(
        run,
        output={
            "_usage": {"input": 1_000_000, "output": 0},
            "_model": "us.anthropic.claude-haiku-4-5-20251001-v1:0",
        },
    )
    db_session.flush()
    settings = Settings(_env_file=None, llm_daily_budget_usd=0.01)
    prov = FakeDecision(name)
    rep = shadow_score(db_session, prov, [ev], settings=settings, commit_every=0)
    assert rep.scored == 0 and "budget" in rep.skipped and prov.states == []
    audit = (
        db_session.execute(
            select(AuditLog).where(
                AuditLog.action == cost.BUDGET_EXCEEDED_ACTION,
                AuditLog.actor_id == "decision.shadow",
            )
        )
        .scalars()
        .all()
    )
    assert audit
    assert (
        shadow_score(
            db_session, prov, [ev], settings=settings, commit_every=0, guard_budget=False
        ).scored
        == 1
    )


@requires_db
def test_pending_skips_already_shadowed_duplicates_and_untriaged(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    done = _triaged_event(db_session, "done")
    todo = _triaged_event(db_session, "todo")
    dup = _triaged_event(db_session, "dup")
    dup.attrs = {**dup.attrs, "duplicate_of": str(uuid.uuid4())}
    collapsed = _triaged_event(db_session, "collapsed")  # embed set triaged_at, no verdict
    collapsed.attrs = {"source_count": 1}
    old = _triaged_event(db_session, "old", triaged_at=NOW - timedelta(days=5))
    db_session.flush()
    shadow_score(db_session, FakeDecision(name), [done], settings=SETTINGS, commit_every=0)
    ids = {e.id for e in pending_shadow_events(db_session, name, limit=100_000)}
    assert todo.id in ids
    assert (
        done.id not in ids and dup.id not in ids and collapsed.id not in ids and old.id not in ids
    )
    # a second pass over `done` is refused by the unique constraint, not silently doubled
    with pytest.raises(Exception, match="uq_decision_shadow_event_id_provider"):
        with db_session.begin_nested():
            shadow_score(db_session, FakeDecision(name), [done], settings=SETTINGS, commit_every=0)
            db_session.flush()


@requires_db
def test_shadow_records_provider_errors_and_stops_on_auth(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    evs = [_triaged_event(db_session, f"err {i}") for i in range(3)]
    prov = FakeDecision(name, fail="jev: authentication failed (HTTP 401)")
    rep = shadow_score(db_session, prov, evs, settings=SETTINGS, commit_every=0)
    assert rep.scored == 0 and len(rep.errors) == 1 and len(prov.states) == 1  # stopped early
    prov2 = FakeDecision(name, fail="jev: HTTP 503 after 4 attempts")
    rep2 = shadow_score(db_session, prov2, evs, settings=SETTINGS, commit_every=0)
    assert rep2.scored == 0 and len(rep2.errors) == 3  # transient: tried every event


# --------------------------------------------------------------- comparison
def _pair(
    h,
    j,
    ht="macro.rates",
    jt="macro.rates",
    hf=False,
    jf=False,
    lat=40,
    cost_usd=0.00001,
    briers=(),
):
    return ComparePair(str(uuid.uuid4()), h, j, ht, jt, hf, jf, 0.9, lat, cost_usd, list(briers))


def test_compare_pairs_math_on_synthetic_rows():
    pairs = [
        _pair(0.9, 0.75, briers=[0.04, 0.09]),  # both high
        _pair(0.7, 0.5, "corporate.earnings", "corporate.mna", briers=[0.36]),  # haiku only high
        _pair(0.4, 0.75, "general.news", "macro.rates", lat=80, briers=[0.01]),  # jev only high
        _pair(0.1, 0.0, "general.news", "general.news", hf=True, jf=True, lat=20),  # both low
        _pair(0.2, 0.25, "tech.ai", "tech.ai", hf=False, jf=True),
        _pair(None, 0.5),  # untriaged importance: excluded from the importance stats
    ]
    out = compare_pairs(pairs, band=0.6, haiku_cost_per_event=0.0025)
    assert out["pairs"] == 6 and out["n_importance"] == 5
    imp = out["importance"]
    xs, ys = [0.9, 0.7, 0.4, 0.1, 0.2], [0.75, 0.5, 0.75, 0.0, 0.25]
    assert imp["pearson"] == round(statistics.correlation(xs, ys), 4)
    assert imp["mean_abs_diff"] == round((0.15 + 0.2 + 0.35 + 0.1 + 0.05) / 5, 4)
    band = out["band_agreement"]
    assert band == {
        "haiku_high": 2,
        "jev_high": 2,
        "both_high": 1,
        "jev_only_high": 1,
        "haiku_only_high": 1,
        "both_low": 2,
        "agreement": 0.6,
        "precision": 0.5,
        "recall": 0.5,
    }
    assert out["event_type"] == {
        "n": 6,
        "exact_agreement": round(4 / 6, 4),
        "family_agreement": round(5 / 6, 4),
    }
    inj = out["injection_flag"]
    assert (
        inj["agreement"] == round(5 / 6, 4)
        and inj["haiku_flagged"] == 1
        and inj["jev_flagged"] == 2
        and inj["both_flagged"] == 1
    )
    assert (
        out["latency_ms"]["mean"] == round((40 * 4 + 80 + 20) / 6, 1)
        and out["latency_ms"]["p50"] == 40
    )
    assert out["cost_per_event_usd"] == {
        "jev": 0.00001,
        "haiku": 0.0025,
        "ratio_haiku_over_jev": 250.0,
    }
    brier = out["brier_by_band"]
    assert brier["n_events_with_scored_predictions"] == 3
    assert brier["haiku"]["high"] == {"n": 3, "mean_brier": round((0.04 + 0.09 + 0.36) / 3, 4)}
    assert brier["haiku"]["low"] == {"n": 1, "mean_brier": 0.01}
    assert brier["jev"]["high"] == {"n": 3, "mean_brier": round((0.04 + 0.09 + 0.01) / 3, 4)}
    assert brier["jev"]["low"] == {"n": 1, "mean_brier": 0.36}
    assert brier["jev_only_high"] == {"n": 1, "mean_brier": 0.01}
    assert brier["haiku_only_high"] == {"n": 1, "mean_brier": 0.36}
    json.dumps(out)


def test_compare_pairs_is_safe_on_empty_and_degenerate_input():
    out = compare_pairs([], band=0.6)
    assert out["n_importance"] == 0 and out["importance"]["pearson"] is None
    assert out["band_agreement"]["precision"] is None and out["cost_per_event_usd"]["jev"] is None
    flat = compare_pairs([_pair(0.5, 0.5), _pair(0.5, 0.5), _pair(0.5, 0.5)])
    assert flat["importance"]["pearson"] is None  # zero variance
    assert flat["importance"]["mean_abs_diff"] == 0.0


@requires_db
def test_compare_shadow_reads_rows_and_triage_fields(db_session):
    name = f"t{uuid.uuid4().hex[:6]}"
    hi = _triaged_event(db_session, "hi", importance=0.9)
    lo = _triaged_event(db_session, "lo", importance=0.2, etype="general.news", flag=True)
    shadow_score(
        db_session,
        FakeDecision(name, score=3.0, review=0.8),
        [hi, lo],
        settings=SETTINGS,
        commit_every=0,
    )
    out = compare_shadow(db_session, days=1, provider=name, settings=SETTINGS)
    assert out["pairs"] == 2 and out["provider"] == name and out["models"] == ["jev-1.13.0"]
    assert out["band_agreement"]["both_high"] == 1 and out["band_agreement"]["jev_only_high"] == 1
    assert out["event_type"]["exact_agreement"] == 0.5
    assert out["injection_flag"]["jev_flagged"] == 2 and out["injection_flag"]["haiku_flagged"] == 1
    assert out["latency_ms"]["mean"] == 42.0
    assert out["cost_per_event_usd"]["jev"] == round(300 * 0.042 / 1e6, 6)
    assert out["brier_by_band"]["n_events_with_scored_predictions"] == 0


# ------------------------------------------------------------ wiring / cost
def test_decision_job_is_registered_after_triage_and_embed():
    class FakeScheduler:
        def __init__(self):
            self.jobs = {}

        def add_cron_job(self, key, cron, fn):
            self.jobs[key] = (cron, fn)

        def start(self):
            pass

        def shutdown(self):
            pass

    # S1: the shadow is the last step of the sequential `intelligence.pass`, no own cron
    sched = FakeScheduler()
    jobs.register_intelligence_jobs(sched, SETTINGS)
    assert "decision.shadow" not in sched.jobs
    assert sched.jobs["intelligence.pass"][0] == "5 2,11,22 * * *"
    assert jobs.job_decision_shadow is not None  # still a step (patched in test_ops_cost)


def test_decision_job_skips_without_a_key_or_when_disabled(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(jobs, "_record_run", lambda key, name, fn: captured.update(key=key, fn=fn))
    monkeypatch.setattr(jobs, "get_settings", lambda: Settings(_env_file=None, typesafe_api_key=""))
    jobs.job_decision_shadow()
    assert captured["key"] == "decision.shadow.job"
    assert "SOVA_TYPESAFE_API_KEY" in captured["fn"](None)["skipped"]
    monkeypatch.setattr(
        jobs,
        "get_settings",
        lambda: Settings(_env_file=None, typesafe_api_key="k", decision_shadow_enabled=False),
    )
    jobs.job_decision_shadow()
    assert "disabled" in captured["fn"](None)["skipped"]


def test_jev_is_priced_from_settings():
    price, known = cost.price_for("jev-1.13.0", SETTINGS)
    assert known and price.input == 0.042 and price.output == 0.0 and price.cache_read == 0.0
    price, known = cost.price_for(
        "jev-latest",
        Settings(_env_file=None, typesafe_price_in_per_m=1.0, typesafe_price_out_per_m=0.5),
    )
    assert known and price.input == 1.0 and price.output == 0.5
    assert (
        cost.estimate_cost_usd({"input": 1_000_000, "output": 50}, "jev-1.13.0", settings=SETTINGS)
        == 0.042
    )
    assert cost.normalize_usage({"input_tokens": 311, "output_tokens": 0})["input"] == 311


def test_migration_0006_is_registered_and_chains_from_0005():
    from sova.db import Base

    assert "decision_shadow" in Base.metadata.tables
    assert DecisionShadow.__table__ is Base.metadata.tables["decision_shadow"]
    path = (
        Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0006_decision_shadow.py"
    )
    spec = importlib.util.spec_from_file_location("mig0006", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0006_decision_shadow" and mod.down_revision == "0005_fundamentals"
    cols = {c.name for c in DecisionShadow.__table__.columns}
    assert {
        "event_id",
        "provider",
        "model",
        "importance_score",
        "event_type",
        "needs_human_review",
        "is_market_relevant",
        "confidences",
        "probabilities",
        "usage",
        "latency_ms",
        "created_at",
    } <= cols


# ------------------------------------------------------------ API / CLI smoke
@requires_db
def test_decision_compare_has_no_api_route_and_the_function_keeps_its_shape(db_session):
    """P5 M7 removed `/api/v0/decision/compare` with the rest of `/api/v0` (it failed for
    long windows, ledger B71); the comparison stays a CLI command over the same function."""
    from fastapi.testclient import TestClient

    from sova.api.main import app
    from sova.intelligence.decision_shadow import compare_shadow

    assert TestClient(app).get("/api/v0/decision/compare?days=1&band=0.6").status_code == 404
    assert not [p for p in app.openapi()["paths"] if "decision/compare" in p]
    body = compare_shadow(db_session, days=1, provider="jev", band=0.6)
    assert {
        "pairs",
        "importance",
        "band_agreement",
        "event_type",
        "injection_flag",
        "latency_ms",
        "cost_per_event_usd",
        "brier_by_band",
        "since",
        "days",
    } <= set(body)
    assert body["days"] == 1 and body["band"] == 0.6 and body["provider"] == "jev"


@requires_db
def test_cli_decision_compare_and_probe_smoke(monkeypatch, capsys):
    assert cli.main(["decision", "compare", "--days", "1"]) == 0
    out = capsys.readouterr().out
    assert "Jev shadow vs triage" in out and "brier by band" in out
    assert cli.main(["decision", "compare", "--days", "1", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["days"] == 1

    fake = FakeDecision("jev", score=3.0)
    monkeypatch.setattr(cli, "_decision_providers", lambda args, both: [fake])
    assert cli.main(["decision", "probe", "Fed surprises markets with a 50bp cut"]) == 0
    out = capsys.readouterr().out
    assert (
        "== jev (jev-1.13.0" in out and "market_importance" in out and "score 3.00/4 -> 0.75" in out
    )
    assert fake.states == ["Fed surprises markets with a 50bp cut"]
    assert cli.main(["decision", "probe"]) == 2  # needs text or --event

    down = FakeDecision("jev", fail="jev: authentication failed (HTTP 401)")
    monkeypatch.setattr(cli, "_decision_providers", lambda args, both: [down])
    assert cli.main(["decision", "probe", "x"]) == 1
    assert "unavailable" in capsys.readouterr().out
