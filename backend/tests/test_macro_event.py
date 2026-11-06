"""On-demand macro-event SOP (sova.intelligence.macro_event): pack, validation, one model
call, predictions, report. Pure tests for the helpers; DB tests use nonce'd events and
the rolled-back session (lessons/0008)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from sova.intelligence import macro_event as me
from sova.intelligence.llm_json import ScriptedLLM
from sova.models import Agent, AgentRun, Bar, Event, Instrument, Prediction
from tests.conftest import requires_db

NOW = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)  # Friday, before the US open


def _reply(calls, scenario="Divided government priced as gridlock.", abstain=None):
    return {
        "scenario": scenario,
        "calls": calls,
        "abstain_reason": abstain,
        "injection_flag": False,
    }


def _call(symbol, direction="down", conf=0.45, move=2.0, horizon=2, **kw):
    return {
        "symbol": symbol,
        "direction": direction,
        "confidence": conf,
        "expected_move_pct": move,
        "horizon_sessions": horizon,
        "thesis": kw.pop("thesis", "appropriations shift; weakest link 0.6"),
        "falsifier": kw.pop("falsifier", "bipartisan statement within 48h"),
        "key_risks": kw.pop("key_risks", ["short covering"]),
        **kw,
    }


# ------------------------------------------------------------------------ pure helpers
def test_derive_terms_drops_stopwords_and_keeps_owner_words():
    terms = me.derive_terms(
        "US midterms: Democrats take both the House and Senate; Trump says veto", ["gridlock"]
    )
    assert "midterms" in terms and "democrats" in terms and "gridlock" in terms
    assert "house" in terms and "senate" in terms  # capitalised names are kept whatever length
    assert "veto" not in terms  # short lower-case words are too noisy
    for noise in ("the", "says", "and", "take", "both"):
        assert noise not in terms
    assert len(terms) <= 12 and len(set(terms)) == len(terms)


def test_validate_calls_enforces_universe_bounds_and_cap():
    cfg = {**me.DEFAULTS, "max_calls": 2}
    reply = me.MacroReply.model_validate(
        _reply(
            [
                _call("ita", conf=0.5),  # case-insensitive match -> kept as ITA
                _call("FOO", conf=0.6),  # not allowed
                _call("SOXX", conf=0.9),  # confidence outside the honest band
                _call("TLT", direction="up", conf=0.4, move=0.1),  # move too small
                _call("XLE", conf=0.45, move=2.0),  # kept
                _call("XLE", conf=0.3),  # duplicate symbol
                _call("GLD", direction="up", conf=0.3),  # over the cap (2)
            ]
        )
    )
    kept, dropped = me.validate_calls(reply, me.HEDGE_UNIVERSE, cfg)
    assert [c.symbol for c in kept] == ["ITA", "XLE"]  # most confident first
    reasons = {d["symbol"]: d["reason"] for d in dropped}
    assert "not an allowed symbol" in reasons["FOO"]
    assert "honest band" in reasons["SOXX"]
    assert "outside bounds" in reasons["TLT"]
    assert "second call" in reasons["XLE"]
    assert "more than 2 calls" in reasons["GLD"]


def test_render_report_states_advisory_and_strict_scoring():
    run = me.MacroEventRun(
        event_text="test event",
        terms=["test"],
        generated_at=NOW.isoformat(timespec="minutes"),
        session_day="2026-11-06",
        universe=["SPY"],
        abstain_reason="nothing has a mechanism",
    )
    md = me.render_report(run)
    assert "ADVISORY ONLY" in md and "No call." in md and "nothing has a mechanism" in md
    assert "HIT only when the close-to-close move" in md


# --------------------------------------------------------------------------- DB tests
def _seed_event(session, title, nonce, importance="0.65", occurred=NOW - timedelta(hours=10)):
    ev = Event(
        title=f"{title} {nonce}",
        summary=title,
        event_type="policy.election",
        occurred_at=occurred,
        discovered_at=occurred,  # known before the fixed NOW of these tests
        importance=Decimal(importance),
        dedup_key=f"me-{uuid.uuid4().hex[:20]}",
        created_by_kind="system",
        created_by_id="test",
        attrs={"triage": {"affected_symbols": ["SPY", "ITA"], "why": "sweep"}},
    )
    session.add(ev)
    session.flush()
    return ev


def _instrument(session, symbol):
    inst = session.execute(
        select(Instrument).where(Instrument.symbol == symbol, Instrument.is_active)
    ).scalar_one_or_none()
    if inst is None:
        inst = Instrument(
            symbol=symbol, exchange="TEST", asset_class="etf", currency="USD", name=symbol
        )
        session.add(inst)
        session.flush()
    return inst


def _bars(session, inst, closes, end=NOW - timedelta(days=1)):
    for i, c in enumerate(reversed(closes)):
        day = (end - timedelta(days=i)).replace(hour=5, minute=0, second=0, microsecond=0)
        session.add(
            Bar(
                instrument_id=inst.id,
                ts=day,
                timeframe="1d",
                open=Decimal(c),
                high=Decimal(c) * Decimal("1.01"),
                low=Decimal(c) * Decimal("0.99"),
                close=Decimal(c),
                volume=Decimal("1000"),
                source="test",
            )
        )
    session.flush()


@requires_db
def test_run_registers_valid_calls_and_writes_report(db_session, tmp_path):
    nonce = uuid.uuid4().hex[:8]
    ev = _seed_event(db_session, "Democrats sweep Congress in midterms", nonce)
    sym = f"ME{nonce[:4].upper()}"  # a private instrument so no stored bars interfere
    inst = _instrument(db_session, sym)
    _bars(db_session, inst, ["100", "101", "99", "102", "98"])
    llm = ScriptedLLM(
        [
            _reply(
                [
                    _call(sym, direction="down", conf=0.45, move=2.0, horizon=2),
                    _call("NOPE", direction="up", conf=0.5),
                ]
            )
        ]
    )
    run = me.run_macro_event(
        db_session,
        llm,
        event_text=f"US midterms {nonce}: Democrats sweep Congress",
        symbols=[sym, "NOPE2"],
        cfg={"report_dir": tmp_path},
        now=NOW,
        model="scripted-model",
    )
    assert run.llm_error is None and not run.abstained
    assert [c["symbol"] for c in run.calls] == [sym]
    assert any(d["symbol"] == "NOPE" for d in run.dropped)
    assert any("NOPE2" in n for n in run.notes)  # not seeded -> listed, universe shrunk
    # the matching stored event made it into the pack (untrusted frame) and the report
    assert ev.title in llm.calls[0][-1]["content"]
    assert "UNTRUSTED" in llm.calls[0][-2]["content"]
    # the dev DB holds real midterm events too (lessons/0008): ours is among them, not alone
    assert str(ev.id) in {e["id"] for e in run.events_used}
    # one live prediction on the symbol by agent.macro_event with the pack + event as evidence
    pred = db_session.execute(
        select(Prediction)
        .join(Agent, Agent.id == Prediction.agent_id)
        .where(Agent.key == me.AGENT_KEY, Prediction.instrument_id == inst.id)
    ).scalar_one()
    assert pred.direction == "down" and float(pred.magnitude_min_pct) == 2.0
    assert float(pred.confidence) == 0.45 and pred.mode == "live"
    assert pred.horizon_end > NOW and pred.attrs["horizon_sessions"] == 2
    assert pred.attrs["last_close"] == 98.0 and "98.00" in pred.claim
    # pack event is pre-triaged (never opens a swarm); agent run succeeded with usage
    pack = db_session.get(Event, uuid.UUID(run.pack_event_id))
    assert pack.event_type == me.PACK_EVENT_TYPE and pack.triaged_at is not None
    arun = db_session.get(AgentRun, uuid.UUID(run.agent_run_id))
    assert (
        arun.status == "succeeded" and arun.output["_model"] == "scripted"
    )  # ScriptedLLM reports its own name
    # report written and self-describing
    assert run.report_path and run.report_path.startswith(str(tmp_path))
    text = open(run.report_path).read()
    assert "ADVISORY ONLY" in text and sym in text and "NOPE" in text and str(pred.id) in text


@requires_db
def test_run_records_model_failure_and_registers_nothing(db_session, tmp_path):
    nonce = uuid.uuid4().hex[:8]
    sym = f"MF{nonce[:4].upper()}"
    _instrument(db_session, sym)
    before = db_session.execute(
        select(Prediction)
        .join(Agent, Agent.id == Prediction.agent_id)
        .where(Agent.key == me.AGENT_KEY)
    ).all()
    run = me.run_macro_event(
        db_session,
        ScriptedLLM([]),  # raises: no replies left
        event_text=f"central bank surprise {nonce}",
        symbols=[sym],
        cfg={"report_dir": tmp_path},
        now=NOW,
        model="scripted-model",
    )
    assert run.llm_error and "ScriptedLLM" in run.llm_error and run.abstained
    arun = db_session.get(AgentRun, uuid.UUID(run.agent_run_id))
    assert arun.status == "failed"
    after = db_session.execute(
        select(Prediction)
        .join(Agent, Agent.id == Prediction.agent_id)
        .where(Agent.key == me.AGENT_KEY)
    ).all()
    assert len(after) == len(before)
    assert run.report_path and "model call failed" in open(run.report_path).read()


@requires_db
def test_run_abstains_when_model_abstains(db_session, tmp_path):
    nonce = uuid.uuid4().hex[:8]
    sym = f"MA{nonce[:4].upper()}"
    _instrument(db_session, sym)
    run = me.run_macro_event(
        db_session,
        ScriptedLLM([_reply([], abstain="preview, not an outcome")]),
        event_text=f"polls ahead of the vote {nonce}",
        symbols=[sym],
        cfg={"report_dir": tmp_path},
        now=NOW,
        write_file=False,
        model="scripted-model",
    )
    assert run.abstained and run.abstain_reason == "preview, not an outcome"
    assert run.pack_event_id is None and run.report_path is None
    assert "No call." in run.report_md
