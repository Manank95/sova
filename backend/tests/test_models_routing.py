"""Model routing (sova.intelligence.models): one helper decides which model every agent
calls; `sova agents list|set-model` is the owner's knob. Two levels: agents.default_model (DB)
> provider default (S5, 2026-11-07; env map, alias and per-strategy levels are gone). The dev
DB is shared (lessons/0008): tests use nonce agent keys or save/restore a shared row inside the
rolled-back transaction, and the CLI runs against the test session via a patched
`session_scope`."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from sova.config import Settings
from sova.intelligence import cost, models
from sova.intelligence.agents import ensure_agent, finish_run, start_run
from sova.intelligence.llm_json import ScriptedLLM
from sova.intelligence.triage import TRIAGE_AGENT_KEY, triage_pending
from sova.models import Agent, AuditLog, Event
from sova.providers.decision.llm import LLMDecisionProvider
from tests.conftest import own_rows_only, requires_db

ECHO = Settings(_env_file=None, llm_provider="echo")
BEDROCK = ECHO.model_copy(update={"llm_provider": "bedrock", "bedrock_model_id": "prov-default"})


class RecordingLLM(ScriptedLLM):
    def chat(self, messages, model=None, temperature=None):
        self.models = getattr(self, "models", []) + [model]
        return super().chat(messages, model=model, temperature=temperature)


# ------------------------------------------------------------------ pure
def test_provider_default_follows_the_provider():
    assert models.provider_default_model(ECHO) is None
    assert models.provider_default_model(BEDROCK) == "prov-default"
    ollama = ECHO.model_copy(update={"llm_provider": "ollama", "ollama_chat_model": "qwen3:8b"})
    assert models.provider_default_model(ollama) == "qwen3:8b"


def test_precedence_without_a_db_session():
    key = "agent.daily_picks"
    assert models.explain_model(None, key, ECHO) == {"model": None, "source": "none"}
    assert models.explain_model(None, key, BEDROCK) == {
        "model": "prov-default",
        "source": "provider_default",
    }
    assert models.resolve_model(None, key, BEDROCK) == "prov-default"
    # S5: no env map, no per-agent alias, no caller fallback - Settings ignores stale keys
    stale = Settings(_env_file=None, llm_provider="echo", model_overrides=f"{key}=x")
    assert not hasattr(stale, "model_override_map")
    assert models.explain_model(None, key, stale)["source"] == "none"


def test_haiku_5_5_is_priced_by_prefix_and_by_substring():
    for mid in (
        "us.anthropic.claude-haiku-5-5",
        "global.anthropic.claude-haiku-5-5",
        "anthropic.claude-haiku-5-5",
        # the bare first-party id "claude-haiku-5-5" is the Anthropic API row since
        # 2026-11-21 (tests/test_anthropic_provider.py), not this Bedrock placeholder
        "arn:aws:bedrock:us-west-2:1:inference-profile/us.anthropic.claude-haiku-5-5",
    ):
        price, known = cost.price_for(mid, ECHO)
        assert known, mid
        assert (price.input, price.output, price.cache_read, price.cache_write) == (
            1.0,
            5.0,
            0.10,
            1.25,
        ), mid
        assert "verify" in price.label.lower()
    # the longer prefix wins over the generic "claude-haiku-5" row
    assert cost.price_for("anthropic.claude-haiku-5-0", ECHO)[0].input == 0.10
    assert cost.estimate_cost_usd(
        {"input": 1_000_000, "cache_read": 1_000_000}, "us.anthropic.claude-haiku-5-5"
    ) == pytest.approx(1.10)


# ------------------------------------------------------------------ DB
@requires_db
def test_db_default_model_wins_and_set_agent_model_audits(db_session):
    key = f"zz.route.{uuid.uuid4().hex[:8]}"
    agent = ensure_agent(db_session, key, "routing test agent", "research")
    over = BEDROCK
    assert models.explain_model(db_session, key, over) == {
        "model": "prov-default",
        "source": "provider_default",
    }
    res = models.set_agent_model(db_session, key, " db-model ", actor_id="test", settings=over)
    assert res["before"] is None and res["after"] == "db-model"
    assert res["effective"] == {"model": "db-model", "source": "db"}
    assert res["price_known"] is False  # not in PRICE_TABLE -> the CLI warns
    assert models.resolve_model(db_session, key, over) == "db-model"
    rows = (
        db_session.execute(
            select(AuditLog).where(
                AuditLog.action == models.MODEL_CHANGED_ACTION, AuditLog.object_id == str(agent.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    assert rows[0].before == {"default_model": None} and rows[0].after == {
        "default_model": "db-model"
    }
    assert rows[0].context["agent_key"] == key and rows[0].actor_kind == "user"
    # "default" clears the override; the env override shows through again
    res = models.set_agent_model(db_session, key, "default", settings=over)
    assert res["after"] is None and res["effective"]["source"] == "provider_default"
    assert agent.default_model is None
    # unknown keys are refused; registry keys get a row created on demand
    with pytest.raises(KeyError):
        models.set_agent_model(db_session, f"zz.nope.{uuid.uuid4().hex[:6]}", "m")
    res = models.set_agent_model(db_session, "decision.llm", "dm", settings=ECHO)
    assert res["effective"] == {"model": "dm", "source": "db"}
    row = db_session.execute(select(Agent).where(Agent.key == "decision.llm")).scalar_one()
    assert row.kind == "research" and row.default_model == "dm"


@requires_db
def test_list_agents_reports_runs_spend_and_effective_model(db_session):
    key = f"zz.list.{uuid.uuid4().hex[:8]}"
    agent = ensure_agent(db_session, key, "listing test agent", "strategy")
    agent.default_model = "anthropic.claude-haiku-4-5-test"
    run = start_run(db_session, agent, "manual", {})
    finish_run(
        run,
        output={"_usage": {"input": 1_000_000, "output": 0}, "_model": agent.default_model},
        tokens_in=1_000_000,
        tokens_out=0,
    )
    db_session.flush()
    rows = models.list_agents(db_session, BEDROCK, days=30)
    by_key = {r["key"]: r for r in rows}
    assert key in by_key  # listed because it spent money, not because it is in the registry
    mine = by_key[key]
    assert mine["runs"] == 1 and mine["spend_usd"] == pytest.approx(1.0)
    assert mine["effective_model"] == "anthropic.claude-haiku-4-5-test" and mine["source"] == "db"
    assert mine["kind"] == "strategy" and mine["llm"] is False
    for reg in models.AGENT_REGISTRY:  # registry agents always appear, even without a row
        assert reg in by_key and by_key[reg]["llm"] is True
    assert by_key["research.synthesizer"]["effective_model"] in (
        "prov-default",
        *[r["default_model"] for r in rows if r["key"] == "research.synthesizer"],
    )
    assert rows[0]["spend_usd"] >= rows[-1]["spend_usd"]  # sorted by spend


@requires_db
def test_agents_cli_list_and_set_model(db_session, capsys, monkeypatch):
    from sova import cli

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(cli, "session_scope", scope)
    key = f"zz.cli.{uuid.uuid4().hex[:8]}"
    ensure_agent(db_session, key, "cli routing agent", "research")
    assert cli.main(["agents", "set-model", key, "zz-cli-model"]) == 0
    out = capsys.readouterr().out
    assert f"{key}: default_model - -> zz-cli-model" in out and "(db)" in out
    assert "not in cost.PRICE_TABLE" in out
    assert cli.main(["agents", "list", "--all"]) == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith(key))
    assert "zz-cli-model" in line and " db " in line
    assert "sova agents set-model" in out
    assert cli.main(["agents", "list"]) == 0
    out = capsys.readouterr().out
    assert "research.synthesizer" in out and "strategy_elicitor" in out and "triage" in out
    assert cli.main(["agents", "set-model", key, "default"]) == 0
    assert "-> - (cleared)" in capsys.readouterr().out
    assert (
        db_session.execute(select(Agent).where(Agent.key == key)).scalar_one().default_model is None
    )
    assert cli.main(["agents", "set-model", f"zz.unknown.{uuid.uuid4().hex[:6]}", "m"]) == 2
    assert "unknown agent" in capsys.readouterr().out
    assert cli.main(["agents", "set-model"]) == 2


@requires_db
def test_triage_consults_the_agent_row_for_its_model(db_session, monkeypatch):
    import sova.intelligence.triage as triage_mod

    # its own agent row and its own event: writing default_model on the live `triage` row
    # would lock the row the worker's triage job reads (and the pass took ~2 s scanning
    # the live untriaged pool)
    nonce = uuid.uuid4().hex[:8]
    key = f"{TRIAGE_AGENT_KEY}.t{nonce}"
    monkeypatch.setattr(triage_mod, "TRIAGE_AGENT_KEY", key)
    own_rows_only(db_session, Event)
    agent = ensure_agent(db_session, key, "Triage analyst", "research")
    agent.default_model = f"zz-triage-{nonce}"
    ev = Event(
        title=f"{nonce} routing test event",
        summary="routing",
        event_type="general.news",
        occurred_at=datetime.now(UTC),
        discovered_at=datetime.now(UTC) + timedelta(minutes=5),
        dedup_key=f"route-{nonce}",
        created_by_kind="system",
        created_by_id="test",
    )
    db_session.add(ev)
    db_session.flush()
    llm = RecordingLLM([{"items": []}])
    rep = triage_pending(db_session, llm, limit=1, commit_each_batch=False)
    assert rep.considered == 1 and llm.models == [f"zz-triage-{nonce}"]
    # an explicit model still wins over the row (the CLI --model style of override)
    llm2 = RecordingLLM([{"items": []}])
    triage_pending(db_session, llm2, limit=1, commit_each_batch=False, model="explicit")
    assert llm2.models == ["explicit"]


@requires_db
def test_decision_llm_adapter_routes_through_decision_llm_key(db_session):
    explicit = LLMDecisionProvider(ScriptedLLM([]), model="pinned")
    assert explicit._model == "pinned"
    routed = LLMDecisionProvider(ScriptedLLM([]))
    assert routed._model == models.resolve_model_standalone("decision.llm")
