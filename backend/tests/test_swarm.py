"""Research swarm against live Postgres with a scripted LLM (no network, no model)."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from sova.intelligence.llm_json import ScriptedLLM
from sova.intelligence.swarm import (
    ROLE_CHAIN,
    ROLE_DEVIL,
    ROLE_FLOW,
    ROLE_GEO,
    ROLE_SECTOR,
    ROLE_SYNTH,
    run_swarm,
)
from sova.knowledge.seed_loader import run_seed
from sova.models import (
    Agent,
    AgentMessage,
    AgentRun,
    Claim,
    Document,
    Edge,
    Entity,
    Event,
    EventEntity,
    Instrument,
    Prediction,
    Skill,
    SkillVersion,
    Source,
)
from tests.conftest import own_rows_only, requires_db, seed_pack

pytestmark = requires_db

NOW = datetime.now(UTC).replace(microsecond=0)
T0 = NOW - timedelta(hours=6)
IRAN = "ZZ Iran (test)"
CRUDE = "ZZ Crude Oil (test)"
SYMBOL = "ZZUSO"
DOC1_TITLE = "ZZ Tanker attacked near Hormuz (test)"
DOC2_TITLE = "ZZ Iran vows response to tanker incident (test)"
LEAK_TITLE = "ZZ LEAK ceasefire announced two days later (test)"


# ------------------------------------------------------------------ fixtures
def _doc(source, title, published_at):
    return Document(
        source_id=source.id,
        url=f"https://example.test/{uuid.uuid4().hex[:8]}",
        title=title,
        published_at=published_at,
        content_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
        text_excerpt=f"{title}. Brent settled +4.2% d/d at $78.10.",
    )


def _scenario(
    session, *, event_type="geopolitics.conflict", tags=None, leak_doc=False, embedding=None
):
    seed_pack(session)  # baseline + agent role skills must exist for load_skills
    source = Source(kind="rss", name="ZZ Test Wire", url="https://example.test/feed")
    session.add(source)
    session.flush()
    docs = [_doc(source, DOC1_TITLE, T0), _doc(source, DOC2_TITLE, T0 + timedelta(hours=1))]
    if leak_doc:
        docs.append(_doc(source, LEAK_TITLE, NOW + timedelta(days=2)))
    iran = Entity(kind="country", name=IRAN, canonical={"iso2": "IR"})
    crude = Entity(kind="commodity", name=CRUDE)
    session.add_all([*docs, iran, crude])
    session.flush()
    event = Event(
        title=DOC1_TITLE,
        summary="UKMTO-reported incident east of Fujairah; transit continuing per AIS.",
        event_type=event_type,
        occurred_at=T0,
        importance=Decimal("0.8"),
        tags=tags
        if tags is not None
        else ["geopolitics.conflict", "country:IR", "commodity:crude_oil"],
        created_by_kind="system",
        created_by_id="test",
        embedding=embedding,
    )
    session.add(event)
    session.flush()
    for d in docs:
        session.add(
            Claim(
                event_id=event.id,
                document_id=d.id,
                text=d.title,
                claim_time=d.published_at,
                confidence=Decimal("0.5"),
                extracted_by="ingest.test",
            )
        )
    session.add_all(
        [
            EventEntity(event_id=event.id, entity_id=iran.id, role="subject"),
            EventEntity(event_id=event.id, entity_id=crude.id, role="affected"),
        ]
    )
    inst = Instrument(
        symbol=SYMBOL,
        exchange="TEST",
        asset_class="etf",
        currency="USD",
        name="ZZ US Oil Fund (test)",
        entity_id=crude.id,
    )
    session.add(inst)
    session.flush()
    return SimpleNamespace(event=event, docs=docs, iran=iran, crude=crude, inst=inst)


# ---------------------------------------------------------- scripted replies
def analyst(tag="geo", n_claims=2, edges=None):
    return {
        "claims": [
            {
                "text": f"{tag} claim {i}: ICE Brent settled $78.10, +4.2% d/d (ICE).",
                "confidence": 0.8,
                "provenance": "EXTRACTED",
            }
            for i in range(n_claims)
        ],
        "affected_entities": [IRAN, CRUDE],
        "affected_instruments": [SYMBOL],
        "edges": edges
        if edges is not None
        else [
            {
                "src": "event",
                "dst": CRUDE,
                "relation": "affects",
                "rationale": "supply-risk premium; hours-days",
                "provenance": "INFERRED",
                "weight": 0.7,
            }
        ],
    }


IRAN_EDGE = [
    {
        "src": IRAN,
        "dst": CRUDE,
        "relation": "causes",
        "rationale": "exporter and Hormuz chokepoint; days",
        "provenance": "INFERRED",
        "weight": 0.6,
    }
]


def candidate(**over):
    base = {
        "instrument_symbol": SYMBOL,
        "entity_name": CRUDE,
        "market": "US_ETF",
        "direction": "up",
        "magnitude_min_pct": 2.0,
        "magnitude_max_pct": 8.0,
        "horizon_hours": 120,
        "confidence": 0.65,
        "rationale": "chain c-1 link 1: risk premium persists while incident unresolved",
        "falsifier": "Brent settles below pre-event close on two consecutive sessions before day 5",
        "base_rate_note": "5 of 7 Gulf tanker incidents 2019-2024 held +2% at 5 sessions",
        "claim": f"{SYMBOL} closes 2-8% above its as-of price within 120 hours",
        "priced_in_check": "initial +4.2% gap documented; targets persistence",
        "link_index": 1,
    }
    return {**base, **over}


def chain(*cands):
    return {
        "candidate_predictions": list(cands) or [candidate()],
        "weakest_link": "de-escalation within 48h",
    }


def devil(n=1, haircut=0.1, keep=True):
    return {
        "verdicts": [
            {
                "index": i,
                "objections": ["first-order move partly priced"],
                "priced_in": False,
                "confidence_haircut": haircut,
                "keep": keep,
            }
            for i in range(n)
        ]
    }


def final(**over):
    return {
        **candidate(),
        "candidate_index": 0,
        "evidence_event_ids": [],
        "final_confidence": 0.55,
        **over,
    }


def synth(*finals, abstain=None):
    return {"final_predictions": list(finals), "abstain_reason": abstain}


def script(*finals, analysts=None, cands=None, verdicts=None):
    analysts = analysts or [analyst("geo"), analyst("sector", edges=IRAN_EDGE)]
    return ScriptedLLM(
        [*analysts, cands or chain(), verdicts or devil(), synth(*(finals or [final()]))]
    )


def _runs(session, parent_id):
    rows = session.execute(
        select(AgentRun, Agent.key)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(AgentRun.parent_run_id == parent_id)
    ).all()
    return {key: run for run, key in rows}


def _user_prompts(llm):
    return [m["content"] for call in llm.calls for m in call if m["role"] == "user"]


# -------------------------------------------------------------------- tests
def test_seed_loader_loads_agent_skills(db_session):
    report = run_seed(db_session)
    keys = set(db_session.execute(select(Skill.key)).scalars())
    expected = {
        "agent.triage",
        "agent.research.geopolitics-macro",
        "agent.research.sector-company",
        "agent.research.flow",
        "agent.research.chain-of-events",
        "agent.research.devils-advocate",
        "agent.research.synthesizer",
    }
    assert expected <= keys
    assert not {k for k in keys if k.endswith("README")}
    active = (
        db_session.execute(
            select(SkillVersion)
            .join(Skill)
            .where(Skill.key == "agent.triage", SkillVersion.status == "active")
        )
        .scalars()
        .all()
    )
    assert len(active) == 1 and "Last reviewed: 2026-11-22" in active[0].content
    again = run_seed(db_session)  # idempotent: nothing new, everything unchanged
    assert again.skill_versions_created == 0
    total = report.skill_versions_unchanged + report.skill_versions_created
    assert again.skill_versions_unchanged == total >= 11 + 7


def test_happy_path_registers_prediction_with_runs(db_session):
    sc = _scenario(db_session)
    llm = script()
    as_of = NOW
    res = run_swarm(db_session, llm, sc.event.id, as_of=as_of, mode="retrodiction")

    assert len(llm.calls) == 5  # flow analyst skipped
    parent = db_session.get(AgentRun, res.parent_run_id)
    assert parent.status == "succeeded" and parent.trigger == "event"
    assert parent.tokens_in == 50 and parent.tokens_out == 100 == res.tokens_out
    runs = _runs(db_session, parent.id)
    assert set(runs) == {ROLE_GEO[0], ROLE_SECTOR[0], ROLE_CHAIN[0], ROLE_DEVIL[0], ROLE_SYNTH[0]}
    assert all(r.status == "succeeded" for r in runs.values())
    synth_input = runs[ROLE_SYNTH[0]].input
    assert ROLE_SYNTH[2] in synth_input["skill_versions"]
    assert "seed.10-analyst-standards" in synth_input["skill_versions"]
    assert synth_input["missing_skills"] == []

    assert res.claims_added == 4
    stored = (
        db_session.execute(
            select(Claim).where(
                Claim.event_id == sc.event.id, Claim.extracted_by.in_([ROLE_GEO[0], ROLE_SECTOR[0]])
            )
        )
        .scalars()
        .all()
    )
    assert len(stored) == 4
    assert res.edges_added == 2
    edges = (  # scope to this swarm: the dev DB holds real swarm edges too (lessons/0008)
        db_session.execute(
            select(Edge).where(
                Edge.created_by_id.in_([ROLE_GEO[0], ROLE_SECTOR[0]]),
                Edge.evidence["swarm_run_id"].astext == str(parent.id),
            )
        )
        .scalars()
        .all()
    )
    assert {(e.src_type, e.relation) for e in edges} == {("event", "affects"), ("entity", "causes")}
    assert all(e.evidence["swarm_run_id"] == str(parent.id) for e in edges)

    assert (
        res.candidate_predictions == 1
        and len(res.registered_prediction_ids) == 1
        and not res.rejected
    )
    pred = db_session.get(Prediction, res.registered_prediction_ids[0])
    assert pred.mode == "retrodiction" and pred.as_of == as_of
    assert pred.instrument_id == sc.inst.id and pred.confidence == Decimal("0.55")
    assert pred.horizon_end == as_of + timedelta(hours=120) and pred.horizon_start == as_of
    assert pred.attrs["swarm_run_id"] == str(parent.id)
    assert pred.attrs["devils_advocate"]["confidence_haircut"] == 0.1
    assert pred.attrs["falsifier"].startswith("Brent settles")
    assert pred.skill_version_id is not None
    synth_agent = db_session.execute(select(Agent).where(Agent.key == ROLE_SYNTH[0])).scalar_one()
    assert pred.agent_id == synth_agent.id
    msg = (
        db_session.execute(
            select(AgentMessage)
            .where(AgentMessage.topic == "research.completed")
            .order_by(AgentMessage.created_at.desc())
        )
        .scalars()
        .first()
    )
    assert msg.body["event_id"] == str(sc.event.id) and msg.body["registered"] == [str(pred.id)]


def test_flow_analyst_runs_for_filing_events(db_session):
    sc = _scenario(
        db_session, event_type="filing.institutional", tags=["filing.institutional", "flow"]
    )
    llm = script(analysts=[analyst("geo"), analyst("sector", edges=[]), analyst("flow", edges=[])])
    res = run_swarm(db_session, llm, sc.event.id)
    assert len(llm.calls) == 6
    runs = _runs(db_session, res.parent_run_id)
    assert ROLE_FLOW[0] in runs and runs[ROLE_FLOW[0]].status == "succeeded"
    assert res.claims_added == 6
    assert not any("flow analyst skipped" in n for n in res.notes)


def test_flow_analyst_skipped_without_flow_tags(db_session):
    sc = _scenario(db_session)
    res = run_swarm(db_session, script(), sc.event.id)
    assert ROLE_FLOW[0] not in _runs(db_session, res.parent_run_id)
    assert any("flow analyst skipped" in n for n in res.notes)


def test_invalid_final_predictions_are_rejected_not_fatal(db_session):
    sc = _scenario(db_session)
    llm = script(final(final_confidence=1.5), final(horizon_hours=-24, candidate_index=None))
    res = run_swarm(db_session, llm, sc.event.id, as_of=NOW, mode="retrodiction")
    assert res.registered_prediction_ids == []
    assert len(res.rejected) == 2
    reasons = " | ".join(r["reason"] for r in res.rejected)
    assert "confidence" in reasons and "horizon_end" in reasons
    assert res.rejected[0]["prediction"]["final_confidence"] == 1.5
    parent = db_session.get(AgentRun, res.parent_run_id)
    assert parent.status == "succeeded" and len(parent.output["rejected"]) == 2
    assert (
        db_session.execute(
            select(Prediction).where(Prediction.attrs["swarm_run_id"].astext == str(parent.id))
        )
        .scalars()
        .all()
        == []
    )


def test_llm_reply_failing_validation_once_is_retried(db_session):
    sc = _scenario(db_session)
    bad = {"claims": [{"text": "x", "confidence": 7, "provenance": "GUESSED"}]}
    llm = script(analysts=[bad, analyst("geo"), analyst("sector", edges=IRAN_EDGE)])
    res = run_swarm(db_session, llm, sc.event.id)
    assert len(llm.calls) == 6  # one retry
    assert "not valid" in llm.calls[1][-1]["content"]
    runs = _runs(db_session, res.parent_run_id)
    assert runs[ROLE_GEO[0]].status == "succeeded" and runs[ROLE_GEO[0]].tokens_in == 20
    assert res.tokens_in == 60 and res.claims_added == 4


def test_time_cutoff_excludes_later_documents(db_session):
    sc = _scenario(db_session, leak_doc=True)
    llm = script()
    res = run_swarm(db_session, llm, sc.event.id, time_cutoff=NOW)
    prompts = _user_prompts(llm)
    assert len(prompts) == 5
    assert all(LEAK_TITLE not in p for p in prompts)
    assert all(DOC2_TITLE in p for p in prompts)
    assert any("excluded post-cutoff claim" in n for n in res.notes)


def test_as_of_defaults_cutoff_and_states_knowledge_limit(db_session):
    sc = _scenario(db_session, leak_doc=True)
    llm = script()
    as_of = NOW
    run_swarm(db_session, llm, sc.event.id, as_of=as_of, mode="retrodiction")
    line = (
        f"Current date/time: {as_of.isoformat()}. "
        "You have NO knowledge of anything after this moment."
    )
    for call in llm.calls:
        # the cutoff sits in the role block (2nd system message); the baseline skill
        # block stays byte-identical across roles so it can be prompt-cached
        assert any(line in m["content"] for m in call if m["role"] == "system")
        assert line in [m for m in call if m["role"] == "user"][0]["content"]
    assert all(LEAK_TITLE not in p for p in _user_prompts(llm))


def test_unresolvable_edges_go_to_notes(db_session):
    sc = _scenario(db_session)
    ghost = [
        {
            "src": "event",
            "dst": "Nonexistent Corp ZZ",
            "relation": "affects",
            "rationale": "?",
            "provenance": "INFERRED",
        }
    ]
    llm = script(analysts=[analyst("geo", edges=ghost), analyst("sector", edges=IRAN_EDGE)])
    res = run_swarm(db_session, llm, sc.event.id)
    assert res.edges_added == 1
    assert any("unresolved edge" in n and "Nonexistent Corp ZZ" in n for n in res.notes)


def test_max_predictions_cap(db_session):
    sc = _scenario(db_session)
    finals = [final(candidate_index=i, horizon_hours=24 * (i + 1)) for i in range(3)]
    llm = script(*finals, cands=chain(candidate(), candidate(), candidate()), verdicts=devil(3))
    res = run_swarm(db_session, llm, sc.event.id, max_predictions=1)
    assert len(res.registered_prediction_ids) == 1
    assert [r["reason"] for r in res.rejected] == ["max_predictions (1) reached"] * 2


def test_unknown_instrument_falls_back_to_entity_then_rejects(db_session):
    sc = _scenario(db_session)
    llm = script(
        final(instrument_symbol="ZZNOPE", entity_name=CRUDE),
        final(instrument_symbol="ZZNOPE2", entity_name="ZZ Nobody (test)"),
    )
    res = run_swarm(db_session, llm, sc.event.id)
    assert len(res.registered_prediction_ids) == 1 and len(res.rejected) == 1
    pred = db_session.get(Prediction, res.registered_prediction_ids[0])
    assert pred.instrument_id is None and pred.entity_id == sc.crude.id
    assert "instrument or an entity" in res.rejected[0]["reason"]
    assert sum("unknown instrument" in n for n in res.notes) == 2


def test_claims_capped_per_role(db_session):
    sc = _scenario(db_session)
    llm = script(analysts=[analyst("geo", n_claims=10), analyst("sector", edges=IRAN_EDGE)])
    res = run_swarm(db_session, llm, sc.event.id)
    geo_claims = (
        db_session.execute(
            select(Claim).where(Claim.event_id == sc.event.id, Claim.extracted_by == ROLE_GEO[0])
        )
        .scalars()
        .all()
    )
    assert len(geo_claims) == 8 and res.claims_added == 10
    assert any("claims dropped (cap 8)" in n for n in res.notes)


def test_llm_failure_marks_runs_failed_and_reraises(db_session):
    # "the latest parent run" must be this swarm's, not one the live worker just started
    own_rows_only(db_session, AgentRun)
    sc = _scenario(db_session)
    llm = ScriptedLLM([analyst("geo")])  # second role finds no reply
    with pytest.raises(RuntimeError, match="no replies left"):
        run_swarm(db_session, llm, sc.event.id)
    parent = (
        db_session.execute(
            select(AgentRun)
            .where(AgentRun.parent_run_id.is_(None))
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    assert parent.status == "failed" and "no replies left" in parent.error
    runs = _runs(db_session, parent.id)
    assert runs[ROLE_GEO[0]].status == "succeeded"
    assert runs[ROLE_SECTOR[0]].status == "failed"
    assert ROLE_CHAIN[0] not in runs


def test_historical_analogues_appear_in_context(db_session):
    vec = ScriptedLLM([]).embed(["hormuz tanker"])[0]
    sc = _scenario(db_session, embedding=vec)
    old = Event(
        title="ZZ 2019 Gulf tanker incidents analogue (test)",
        event_type="geopolitics.conflict",
        occurred_at=T0 - timedelta(days=60),
        embedding=vec,
        created_by_kind="system",
        created_by_id="test",
    )
    db_session.add(old)
    db_session.flush()
    llm = script(final(evidence_event_ids=[str(old.id)]))
    res = run_swarm(db_session, llm, sc.event.id)
    assert all(old.title in p for p in _user_prompts(llm))
    assert not any("analogues skipped" in n for n in res.notes)
    pred = db_session.get(Prediction, res.registered_prediction_ids[0])
    derived = (
        db_session.execute(
            select(Edge).where(
                Edge.src_type == "prediction",
                Edge.src_id == pred.id,
                Edge.relation == "derived_from",
            )
        )
        .scalars()
        .all()
    )
    assert {e.dst_id for e in derived} == {sc.event.id, old.id}


def test_no_candidates_skips_debate(db_session):
    sc = _scenario(db_session)
    llm = ScriptedLLM(
        [analyst("geo"), analyst("sector", edges=IRAN_EDGE), {"candidate_predictions": []}]
    )
    res = run_swarm(db_session, llm, sc.event.id)
    assert len(llm.calls) == 3 and res.candidate_predictions == 0
    assert res.registered_prediction_ids == [] and any("no candidates" in n for n in res.notes)
    assert db_session.get(AgentRun, res.parent_run_id).status == "succeeded"


@requires_db
def test_macro_event_without_linked_entities_gets_proxy_scope_and_vocabulary(db_session):
    """First live swarms abstained with 'no instruments in scope' on a Fed hike: macro
    triggers have no entity-linked instruments. Proxies (ETF/index/future/FX/crypto) must
    always be in scope, triage symbols honoured, unknown ones noted, vocabulary rendered."""
    from sova.intelligence.swarm import _build_context

    seed_pack(db_session)
    event = Event(
        title="Fed approves interest rate hike, signals one more to come this year",
        summary="FOMC raised the target range by 25bp.",
        event_type="macro.rates",
        occurred_at=T0,
        importance=Decimal("0.75"),
        tags=["macro.rates"],
        created_by_kind="system",
        created_by_id="test",
        attrs={"triage": {"affected_symbols": ["SPY", "ZZNOTREAL"]}},
    )
    db_session.add(event)
    db_session.flush()
    notes: list = []
    ctx = _build_context(db_session, event, None, None, notes)
    symbols = {i.symbol for i in ctx.instruments}
    assert {"SPY", "CL=F", "USDJPY=X", "^NSEI"} <= symbols  # proxies from the seed
    assert not any(i.asset_class == "equity" for i in ctx.instruments)  # no entity links
    assert ctx.scope_reason["SPY"] == "triage" and ctx.scope_reason["CL=F"] == "proxy"
    assert any("ZZNOTREAL" in n for n in notes)
    pack = ctx.render()
    assert "Graph vocabulary" in pack and "Federal Reserve" in pack
    assert "[proxy]" in pack and "[triage]" in pack


@requires_db
def test_signed_magnitudes_normalised_and_weekend_horizon_extended(db_session):
    """Live smoke 2026-09-19: three of four Fed-hike predictions were rejected because the
    model wrote '-1.2 to -3.0' for a down move (min > max), and the 48h horizon opened on
    a Saturday would have ended before a single US session close."""
    from sova.knowledge import calendar as mcal

    sc = _scenario(db_session)
    saturday = datetime(2026, 9, 19, 8, 55, tzinfo=UTC)
    llm = script(
        final(direction="down", magnitude_min_pct=-1.2, magnitude_max_pct=-3.0, horizon_hours=48)
    )
    res = run_swarm(db_session, llm, sc.event.id, as_of=saturday, mode="retrodiction")
    assert len(res.registered_prediction_ids) == 1 and res.rejected == []
    pred = db_session.get(Prediction, res.registered_prediction_ids[0])
    assert (pred.magnitude_min_pct, pred.magnitude_max_pct) == (Decimal("1.2"), Decimal("3.0"))
    first_close = mcal.next_close("US", saturday)  # Monday 2026-09-21 20:00 UTC
    assert pred.horizon_end >= first_close and pred.horizon_end > saturday + timedelta(hours=48)
    assert pred.attrs["horizon_extended_to"] == pred.horizon_end.isoformat()
    # the pack tells every role what time it is and when markets reopen
    assert "## Clock" in _user_prompts(llm)[0] and "US: closed" in _user_prompts(llm)[0]


@requires_db
def test_edges_resolve_seed_aliases(db_session):
    """Analysts write 'JPY', 'DXY', 'EM'...; seed aliases must resolve instead of landing in
    the unresolved-edge notes (first live swarms lost every FX/segment edge this way)."""
    sc = _scenario(db_session)
    alias_edges = [
        {
            "src": "event",
            "dst": "JPY",
            "relation": "affects",
            "rationale": "carry unwind",
            "provenance": "INFERRED",
            "weight": 0.5,
        },
        {
            "src": "DXY",
            "dst": "EM",
            "relation": "affects",
            "rationale": "dollar strength drains EM",
            "provenance": "INFERRED",
            "weight": 0.5,
        },
    ]
    llm = script(analysts=[analyst("geo", edges=alias_edges), analyst("sector", edges=[])])
    res = run_swarm(db_session, llm, sc.event.id, as_of=NOW, mode="retrodiction")
    assert not [n for n in res.notes if "unresolved edge" in n], res.notes
    yen = db_session.execute(select(Entity).where(Entity.name == "Japanese Yen")).scalar_one()
    dollar = db_session.execute(select(Entity).where(Entity.name == "US Dollar")).scalar_one()
    em = db_session.execute(select(Entity).where(Entity.name == "Emerging Markets")).scalar_one()
    edges = (
        db_session.execute(
            select(Edge).where(Edge.evidence["swarm_run_id"].astext == str(res.parent_run_id))
        )
        .scalars()
        .all()
    )
    assert {e.dst_id for e in edges} >= {yen.id, em.id}
    assert dollar.id in {e.src_id for e in edges}


# ------------------------------------------------- market context (lessons/0021)
def _daily_bars(session, inst, closes, end: datetime):
    """One 1d bar per calendar day ending at `end` (stamped 04:00 UTC like yfinance)."""
    from sova.models import Bar

    day = end.replace(hour=4, minute=0, second=0, microsecond=0)
    for k, close in enumerate(reversed(closes)):
        c = Decimal(str(close))
        ts = day - timedelta(days=k)
        session.add(
            Bar(instrument_id=inst.id, ts=ts, timeframe="1d", open=c, high=c, low=c, close=c)
        )
    session.flush()


def test_pack_carries_stored_prices_and_the_price_rule(db_session):
    sc = _scenario(db_session)
    closes = [100 + i for i in range(24)] + [98.32]  # last stored close 98.32
    _daily_bars(db_session, sc.inst, closes, NOW - timedelta(days=3))  # closed whatever the weekday
    llm = script()
    res = run_swarm(db_session, llm, sc.event.id)
    prompts = _user_prompts(llm)
    assert all("## Market snapshot" in p for p in prompts)
    line = next(ln for ln in prompts[0].splitlines() if ln.startswith(f"- {SYMBOL}: last close"))
    assert "98.32" in line and "1d -20.1%" in line and "20d range" in line and "daily vol" in line
    # chain and synthesizer are told to quote only snapshot levels and to check priced-in
    assert "never from memory" in prompts[-1] and "never from memory" in prompts[-3]
    assert not any("market context skipped" in n for n in res.notes)


def test_snapshot_under_retrodiction_uses_only_closes_known_at_the_cutoff(db_session):
    from sova.intelligence.market_context import snapshot_lines

    sc = _scenario(db_session)
    as_of = datetime(2026, 9, 16, 15, 0, tzinfo=UTC)  # Wednesday, US session still open
    # bars stamped Sep 1..Sep 17: Sep 16's close (16:00 ET) and Sep 17 are in the future
    _daily_bars(db_session, sc.inst, [50 + i for i in range(17)], datetime(2026, 9, 17, tzinfo=UTC))
    lines = snapshot_lines(db_session, [sc.inst], as_of)
    assert len(lines) == 1 and "(2026-09-15)" in lines[0] and "64.00" in lines[0]
    assert "65.00" not in lines[0] and "66.00" not in lines[0]
    assert snapshot_lines(db_session, [], as_of) == []


def test_live_snapshot_ignores_a_session_still_in_progress_and_dates_by_session(db_session):
    """A 24/7 daily bar stamped today is still forming: live, the last CLOSE is yesterday's.
    The date shown is the session's, not the stamp's (India bars are stamped 18:30 UTC the
    day before)."""
    from sova.intelligence.market_context import snapshot_lines
    from sova.models import Bar

    crypto = Instrument(symbol="ZZBTC", exchange="TEST", asset_class="crypto", currency="USD")
    db_session.add(crypto)
    db_session.flush()
    today = NOW.replace(hour=0, minute=0, second=0, microsecond=0)
    for k, close in enumerate([100, 110, 121, 999]):  # 999 = the forming bar
        c = Decimal(str(close))
        ts = today - timedelta(days=3 - k)
        db_session.add(
            Bar(instrument_id=crypto.id, ts=ts, timeframe="1d", open=c, high=c, low=c, close=c)
        )
    db_session.flush()
    (line,) = snapshot_lines(db_session, [crypto])
    assert "last close 121.00" in line and "999" not in line and "1d +10.0%" in line
    assert f"({(today - timedelta(days=1)).date().isoformat()})" in line


def test_pack_shows_the_swarms_own_recent_calls_live_only(db_session):
    sc = _scenario(db_session)
    first = run_swarm(db_session, script(), sc.event.id)
    assert len(first.registered_prediction_ids) == 1
    llm = script()
    run_swarm(db_session, llm, sc.event.id)
    prompt = _user_prompts(llm)[0]
    assert "## Recent swarm calls on these instruments" in prompt
    assert f"- {SYMBOL}: 1 call(s) in 7d" in prompt and "none scored" in prompt
    assert f"| trigger: {DOC1_TITLE[:90]}" in prompt  # which storyline the call was made on
    # under retrodiction the live ledger is the future: the section is absent
    retro = script()
    run_swarm(db_session, retro, sc.event.id, as_of=NOW, mode="retrodiction")
    assert all("## Recent swarm calls" not in p for p in _user_prompts(retro))
