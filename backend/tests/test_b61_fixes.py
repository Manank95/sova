"""Ledger B61: outlet count in the triage rank, historical links once importance exists,
tokens of failed model calls, and the doctor row for follower positions past their horizon."""

import hashlib
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import BaseModel
from sqlalchemy import func, select

from sova.config import Settings
from sova.intelligence.embeddings import (
    HISTORY_LINKED_ATTR,
    collapse_near_duplicates,
    embed_pending_events,
    link_triaged_history,
    process_new_events,
)
from sova.intelligence.llm_json import (
    ScriptedLLM,
    StructuredOutputError,
    call_structured,
    failed_call_output,
)
from sova.intelligence.triage import (
    TRIAGE_AGENT_KEY,
    outlet_counts,
    select_untriaged,
    source_boost,
    triage_pending,
)
from sova.models import (
    Agent,
    AgentMessage,
    AgentRun,
    Claim,
    DecisionShadow,
    Document,
    Edge,
    Event,
    Source,
)
from sova.ops import doctor
from sova.providers.base import LLMRefusal, LLMResponse
from tests.conftest import own_rows_only, requires_db

NOW = datetime.now(UTC)
FUTURE = datetime(2031, 2, 1, 12, 0, tzinfo=UTC)  # a clock no dev-DB row can be near


class _Out(BaseModel):
    answer: str


def _event(session, title, occurred_at=NOW, discovered_at=None):
    ev = Event(
        title=title,
        summary=title,
        event_type="general.news",
        occurred_at=occurred_at,
        dedup_key=uuid.uuid4().hex[:40],
        created_by_kind="system",
        created_by_id="test",
    )
    session.add(ev)
    session.flush()
    if discovered_at is not None:
        ev.discovered_at = discovered_at
        session.flush()
    return ev


def _source(session):
    src = Source(kind="rss", name=f"test.b61.{uuid.uuid4().hex[:10]}")
    session.add(src)
    session.flush()
    return src


def _report(session, ev, src, url):
    """One document from `url` reporting `ev` (a claim cites it, as ingestion writes it)."""
    doc = Document(
        source_id=src.id,
        url=url,
        title=ev.title,
        content_hash=hashlib.sha256(uuid.uuid4().bytes).hexdigest(),
    )
    session.add(doc)
    session.flush()
    session.add(Claim(event_id=ev.id, document_id=doc.id, text=ev.title))
    session.flush()


def _prescore(session, ev, score):
    session.add(
        DecisionShadow(
            event_id=ev.id,
            provider="jev",
            model="jev-test",
            importance_score=Decimal(str(score)),
        )
    )
    session.flush()


def _item(ev, importance, relevance=0.2):
    return {
        "event_id": str(ev.id),
        "importance": importance,
        "market_relevance": relevance,
        "event_type": "general.news",
        "horizon": "days",
        "why": "test",
    }


def _last_triage_run(session):
    agent = session.execute(select(Agent).where(Agent.key == TRIAGE_AGENT_KEY)).scalar_one()
    return (
        session.execute(
            select(AgentRun)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )


# ------------------------------------------------------- 1. outlets in the triage rank
def test_source_boost_is_bounded_and_can_be_switched_off():
    assert source_boost(1, 0.1, 4) == 1.0 and source_boost(None, 0.1, 4) == 1.0
    assert source_boost(2, 0.1, 4) == pytest.approx(1.1)
    assert source_boost(5, 0.1, 4) == pytest.approx(1.4)
    assert source_boost(50, 0.1, 4) == pytest.approx(1.4)  # saturates
    assert source_boost(50, 0.0, 4) == 1.0 and source_boost(50, 0.1, 0) == 1.0
    assert source_boost("junk", 0.1, 4) == 1.0


@requires_db
def test_outlets_raise_the_triage_rank_but_repeats_and_the_floor_do_not(db_session):
    own_rows_only(db_session, Event)  # the pool is this test's events (lessons/0008)
    src = _source(db_session)
    at = FUTURE - timedelta(minutes=5)
    single = _event(db_session, "ZZ b61 one outlet, best pre-score", discovered_at=at)
    multi = _event(db_session, "ZZ b61 three outlets", discovered_at=at)
    repeat = _event(db_session, "ZZ b61 one feed repeating a title", discovered_at=at)
    junk = _event(db_session, "ZZ b61 many outlets under the floor", discovered_at=at)
    _report(db_session, single, src, "https://www.one.example/a")
    for host in ("one.example", "WWW.Two.example", "three.example:8443"):
        _report(db_session, multi, src, f"https://{host}/story")
    for i in range(6):
        _report(db_session, repeat, src, f"https://filings.example/doc/{i}")
    repeat.attrs = {"source_count": 6}
    for i in range(6):
        _report(db_session, junk, src, f"https://outlet{i}.example/x")
    for ev, score in ((single, 0.30), (multi, 0.26), (repeat, 0.28), (junk, 0.09)):
        _prescore(db_session, ev, score)

    counts = outlet_counts(db_session, [e.id for e in (single, multi, repeat, junk)])
    assert [counts[str(e.id)] for e in (single, multi, repeat, junk)] == [1, 3, 1, 6]

    def pick(limit, **kw):
        events, scores, below = select_untriaged(
            db_session, limit, window_h=48, min_prescore=0.1, now=FUTURE, **kw
        )
        return [e.id for e in events], scores, below

    off, _, _ = pick(3, source_boost_step=0.0, source_boost_cap=4)
    assert off == [single.id, repeat.id, multi.id]  # the old order: raw pre-score
    on, scores, below = pick(3, source_boost_step=0.1, source_boost_cap=4)
    # 0.26 x 1.2 = 0.312 beats 0.30; six documents from one host earn nothing
    assert on == [multi.id, single.id, repeat.id]
    assert scores[str(multi.id)] == pytest.approx(0.26)  # the stored pre-score stays raw
    assert below == 1 and junk.id not in on  # the floor is tested before the boost
    assert pick(1, source_boost_step=0.1, source_boost_cap=4)[0] == [multi.id]
    # bounded: with one extra outlet counted, 0.26 x 1.1 = 0.286 no longer wins
    assert pick(1, source_boost_step=0.1, source_boost_cap=1)[0] == [single.id]
    # None = the settings (0.10 per extra outlet, 4 at most)
    assert pick(1)[0] == [multi.id]


@requires_db
def test_a_collapsed_duplicate_hands_its_outlet_to_the_canonical_event(db_session):
    own_rows_only(db_session, Event)
    src = _source(db_session)
    canon = _event(db_session, "ZZ b61 same story", occurred_at=NOW - timedelta(hours=2))
    dup = _event(db_session, "ZZ b61 same story", occurred_at=NOW)
    _report(db_session, canon, src, "https://first.example/a")
    _report(db_session, dup, src, "https://second.example/b")
    assert embed_pending_events(db_session, ScriptedLLM([]), limit=10) == 2
    assert outlet_counts(db_session, [canon.id])[str(canon.id)] == 1
    assert collapse_near_duplicates(db_session, dup).id == canon.id
    db_session.flush()
    assert outlet_counts(db_session, [canon.id])[str(canon.id)] == 2


# ------------------------------------------- 2. historical links once importance exists
@requires_db
def test_history_is_linked_after_triage_sets_importance_and_only_once(db_session):
    own_rows_only(db_session, Event)
    llm = ScriptedLLM([])
    old = _event(db_session, "ZZ b61 pipeline sabotage", occurred_at=NOW - timedelta(days=90))
    fresh = _event(db_session, "ZZ b61 pipeline sabotage", occurred_at=NOW)
    minor = _event(db_session, "ZZ b61 pipeline sabotage", occurred_at=NOW - timedelta(hours=60))

    def links(ev):
        return db_session.execute(
            select(Edge.dst_id).where(Edge.src_id == ev.id, Edge.relation == "links_to")
        ).all()

    # embed step, as in the worker: before triage, so importance is NULL and nothing links
    rep = process_new_events(db_session, llm, limit=10)
    assert rep.embedded == 3 and rep.historical_links == 0 and links(fresh) == []
    assert HISTORY_LINKED_ATTR not in fresh.attrs  # not marked: still to be looked at

    llm = ScriptedLLM([{"items": [_item(fresh, 0.8), _item(minor, 0.2), _item(old, 0.1)]}])
    report = triage_pending(db_session, llm, limit=10, commit_each_batch=False)
    assert report.triaged == 3 and report.historical_links == 1 and not report.errors
    assert [r.dst_id for r in links(fresh)] == [old.id]
    assert fresh.attrs[HISTORY_LINKED_ATTR]["links"] == 1
    assert links(minor) == [] and HISTORY_LINKED_ATTR not in minor.attrs  # under 0.5

    # N more passes over the same window add nothing (lessons/0022)
    for _ in range(3):
        assert link_triaged_history(db_session) == 0
        assert process_new_events(db_session, ScriptedLLM([]), limit=10).historical_links == 0
    assert len(links(fresh)) == 1
    told = db_session.execute(
        select(func.count(AgentMessage.id)).where(
            AgentMessage.topic == "event.linked_history",
            AgentMessage.body["event_id"].astext == str(fresh.id),
        )
    ).scalar_one()
    assert told == 1
    # a lost mark cannot duplicate the edge either
    fresh.attrs = {k: v for k, v in fresh.attrs.items() if k != HISTORY_LINKED_ATTR}
    db_session.flush()
    assert link_triaged_history(db_session) == 0 and len(links(fresh)) == 1


@requires_db
def test_the_embed_step_links_events_another_path_made_important(db_session):
    own_rows_only(db_session, Event)
    _event(db_session, "ZZ b61 port strike", occurred_at=NOW - timedelta(days=45))
    fresh = _event(db_session, "ZZ b61 port strike", occurred_at=NOW)
    no_vec = _event(db_session, "ZZ b61 port strike, no embedding yet", occurred_at=NOW)
    assert process_new_events(db_session, ScriptedLLM([]), limit=10).historical_links == 0
    for ev in (fresh, no_vec):
        ev.importance, ev.triaged_at = Decimal("0.7"), NOW
    no_vec.embedding = None
    db_session.flush()
    assert link_triaged_history(db_session, lookback_days=7) == 1
    assert HISTORY_LINKED_ATTR in fresh.attrs
    assert HISTORY_LINKED_ATTR not in no_vec.attrs  # looked at once it has an embedding


# ------------------------------------------------- 3. tokens of failed model calls
def test_a_failed_structured_call_carries_the_tokens_of_every_answered_attempt():
    with pytest.raises(StructuredOutputError) as err:
        call_structured(ScriptedLLM(["not json", "still not json"]), _Out, "sys", "user")
    assert err.value.usage_by_model == {
        "scripted": {
            "input": 20,
            "output": 40,
            "cache_read": 0,
            "cache_write": 0,
            "calls": 2,
            "max_prompt": 10,
        }
    }
    out = failed_call_output(err.value)
    assert out["_usage"] == {"input": 20, "output": 40, "cache_read": 0, "cache_write": 0}
    assert out["_model"] == "scripted" and out["_usage_by_model"]["scripted"]["calls"] == 2


def test_a_truncated_reply_and_its_retry_are_both_counted():
    cut = LLMResponse(
        text='{"answer": "abc',
        model="m-cut",
        tokens_in=100,
        tokens_out=64,
        cache_read_tokens=900,
        raw={"stopReason": "max_tokens"},
    )
    with pytest.raises(StructuredOutputError, match="truncated") as err:
        call_structured(ScriptedLLM([cut, cut]), _Out, "sys", "user", max_tokens=64)
    assert failed_call_output(err.value)["_usage"] == {
        "input": 200,
        "output": 128,
        "cache_read": 1800,
        "cache_write": 0,
    }
    assert err.value.usage_by_model["m-cut"]["max_prompt"] == 1000  # a maximum, not a sum


def test_an_outage_after_an_answered_attempt_keeps_that_attempt():
    # one unusable reply, then the provider fails ("no replies left")
    with pytest.raises(RuntimeError) as err:
        call_structured(ScriptedLLM(["not json"]), _Out, "sys", "user")
    assert failed_call_output(err.value)["_usage"]["input"] == 10
    # nothing answered -> nothing reported -> nothing to price
    with pytest.raises(RuntimeError) as err:
        call_structured(ScriptedLLM([]), _Out, "sys", "user")
    assert failed_call_output(err.value) == {}


class _RefusingLLM(ScriptedLLM):
    def chat(self, messages, model=None, temperature=None, max_tokens=None):
        if not self._replies:
            raise LLMRefusal(
                "declined", model="m-refuse", usage={"input": 700, "output": 3, "cache_read": 50}
            )
        return super().chat(messages, model=model, temperature=temperature, max_tokens=max_tokens)


@requires_db
def test_triage_records_the_tokens_of_unparseable_and_refused_batches(db_session):
    from sova.intelligence.cost import run_parts

    own_rows_only(db_session, Event)
    evs = [
        _event(db_session, f"ZZ b61 tokens {i}", discovered_at=NOW - timedelta(minutes=i))
        for i in range(3)
    ]
    # batch 1 (newest event): two unusable replies; batch 2: scored; batch 3: refused
    llm = _RefusingLLM(["garbage", "more garbage", {"items": [_item(evs[1], 0.3)]}])
    rep = triage_pending(db_session, llm, limit=3, batch_size=1, commit_each_batch=False)
    assert rep.triaged == 1 and rep.refused == 1 and len(rep.errors) == 2
    assert rep.usage == {"input": 730, "output": 63, "cache_read": 50, "cache_write": 0}
    assert rep.usage_by_model["scripted"]["calls"] == 3
    assert rep.usage_by_model["m-refuse"]["input"] == 700
    run = _last_triage_run(db_session)
    assert run.status == "succeeded" and (run.tokens_in, run.tokens_out) == (730, 63)
    assert run.output["_usage"] == rep.usage
    parts = dict(run_parts(run, None, Settings(_env_file=None)))
    assert sum(p["input"] for p in parts.values()) == 730  # what `sova cost` prices
    assert evs[0].triaged_at is None  # the unparseable batch stays in the pool


@requires_db
def test_a_triage_pass_that_dies_keeps_what_the_answered_attempts_cost(db_session):
    own_rows_only(db_session, Event)
    _event(db_session, "ZZ b61 outage")
    with pytest.raises(RuntimeError):
        triage_pending(db_session, ScriptedLLM(["garbage"]), limit=1, commit_each_batch=False)
    run = _last_triage_run(db_session)
    assert run.status == "failed" and (run.tokens_in, run.tokens_out) == (10, 20)
    assert run.output["_usage"]["input"] == 10
    assert run.output["_usage_by_model"]["scripted"]["calls"] == 1


@requires_db
def test_a_failed_theme_call_is_recorded_with_its_tokens(db_session):
    from sova.intelligence import themes

    report = themes.ThemeReport()
    got = themes._call(
        db_session, ScriptedLLM(["garbage", "garbage"]), _Out, "sys", "user", report, "map", 256
    )
    assert got is None and report.errors
    agent = db_session.execute(
        select(Agent).where(Agent.key == themes.THEME_AGENT_KEY)
    ).scalar_one()
    run = (
        db_session.execute(
            select(AgentRun)
            .where(AgentRun.agent_id == agent.id)
            .order_by(AgentRun.started_at.desc())
        )
        .scalars()
        .first()
    )
    assert run.status == "failed" and "StructuredOutputError" in run.error
    assert run.output["_usage"] == {"input": 20, "output": 40, "cache_read": 0, "cache_write": 0}
    assert run.output["_model"] == "scripted"


# ------------------------------------- 4. doctor: follower positions past their horizon
def _doctor_ctx(tmp_path, monkeypatch, rows):
    from sova.strategies import call_follower

    @contextmanager
    def sessions():
        yield object()

    monkeypatch.setattr(call_follower, "overdue_readonly", lambda session, now=None: rows)
    return doctor.DoctorContext(
        settings=Settings(_env_file=None, data_dir=str(tmp_path)),
        repo=tmp_path,
        now=NOW,
        session_factory=sessions,
    )


def _late(symbol, hours, exit_="refused by stale_data"):
    return {"symbol": symbol, "hours_past": hours, "exit": exit_}


def test_doctor_warns_with_the_symbols_and_how_overdue(tmp_path, monkeypatch):
    rows = [_late("XLE", 30.5), _late("GLD", 130.0, "no exit decision yet")]
    (check,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, rows))
    assert check.name == "follower" and check.status == doctor.WARN
    assert check.detail.startswith("2 position(s) past their call's horizon: GLD 5.4 d overdue")
    assert "XLE 30.5 h overdue (refused by stale_data)" in check.detail
    assert "sova worker status" in check.hint
    assert "WARN  follower" in doctor.render([check], now=NOW)
    assert doctor.exit_code([check]) == 0  # a warning, not a failure

    many = [_late(f"S{i}", 10 + i) for i in range(11)]
    (check,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, many))
    assert check.detail.startswith("11 position(s)") and check.detail.endswith("+3 more")


def test_doctor_follower_row_when_nothing_is_overdue_or_not_set_up(tmp_path, monkeypatch):
    (ok,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, []))
    assert ok.status == doctor.OK
    (skip,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, None))
    assert skip.status == doctor.SKIP and "not set up" in skip.detail

    def boom(session, now=None):
        raise RuntimeError("db down")

    from sova.strategies import call_follower

    ctx = _doctor_ctx(tmp_path, monkeypatch, [])
    monkeypatch.setattr(call_follower, "overdue_readonly", boom)
    (skip,) = doctor.check_follower(ctx)
    assert skip.status == doctor.SKIP and "RuntimeError" in skip.detail
    assert doctor.check_follower in doctor.PROBES


def test_doctor_follower_is_quiet_while_an_exit_only_waits_for_the_market(tmp_path, monkeypatch):
    """A horizon that ends over a weekend is normal: an approved exit waits for a fill slot
    and an unproposed one for the next paper run. Refused or long-waiting exits still warn."""
    waiting = [
        {
            "symbol": "AAA",
            "hours_past": 40.0,
            "exit": "approved 2026-11-21, waiting for a fill slot",
        },
        {"symbol": "BBB", "hours_past": 6.0, "exit": "no exit decision yet"},
    ]
    (ok,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, waiting))
    assert ok.status == doctor.OK and ok.detail.startswith("2 position(s)")
    late = [
        *waiting,
        {"symbol": "CCC", "hours_past": 30.0, "exit": "no exit decision yet"},
        {"symbol": "DDD", "hours_past": 2.0, "exit": "refused 2026-11-21 by stale_data"},
        {
            "symbol": "EEE",
            "hours_past": 120.0,
            "exit": "approved 2026-11-18, waiting for a fill slot",
        },
    ]
    (warn,) = doctor.check_follower(_doctor_ctx(tmp_path, monkeypatch, late))
    assert warn.status == doctor.WARN and warn.detail.startswith("3 position(s)")
    assert "AAA" not in warn.detail and all(s in warn.detail for s in ("CCC", "DDD", "EEE"))
