"""Ops / cost workstream (owner decisions 2026-10-11): worker cadence from settings, the
swarm daily cap, LLM cost math at list prices, spend aggregation from agent_runs, the
daily budget guard, the AlphaVantage soft skip, and the cost CLI / API.

No network. DB tests run inside the rolled-back `db_session` with nonced agent keys and
compare deltas, never absolutes (lessons/0008)."""

from __future__ import annotations

import logging
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from sova.config import Settings
from sova.ingestion.news.alphavantage_news import AlphaVantageNewsSource
from sova.intelligence import cost
from sova.intelligence.agents import ORCHESTRATOR_KEY, ensure_agent, finish_run, start_run
from sova.models import AuditLog, Source
from sova.providers.base import NewsSource, SourceCheck, SourceNotEntitled, SourceUnavailable
from sova.worker import jobs
from tests.conftest import requires_db

SETTINGS = Settings(_env_file=None)
HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
USAGE = {"input": 50_000, "output": 15_000, "cache_read": 90_000, "cache_write": 13_000}


class FakeScheduler:
    def __init__(self):
        self.jobs: dict[str, tuple[str, object]] = {}

    def add_cron_job(self, key, cron, fn):
        self.jobs[key] = (cron, fn)

    def start(self):
        pass

    def shutdown(self):
        pass


def _crons(settings) -> dict[str, str]:
    sched = FakeScheduler()
    jobs.register_ingestion_jobs(sched, settings)
    jobs.register_intelligence_jobs(sched, settings)
    return {k: v[0] for k, v in sched.jobs.items()}


# ------------------------------------------------------------------ cadence
def test_default_cadence_is_three_llm_passes_a_day():
    crons = _crons(SETTINGS)
    assert crons["ingest.news"] == "0 */2 * * *"
    assert crons["triage"] == "5 2,11,22 * * *"
    assert crons["embed"] == "20 2,11,22 * * *"
    assert crons["swarm"] == "25 2,11,22 * * *"
    assert crons["score"] == "0 23 * * *"
    # bars unchanged
    assert crons["bars.us"] == "15 21 * * 1-5" and crons["bars.in"] == "15 10 * * 1-5"
    assert crons["bars.24x7"] == "5 */4 * * *" and crons["bars.24x7.daily"] == "10 0 * * *"
    for cron in crons.values():  # every default must be a valid crontab for APScheduler
        CronTrigger.from_crontab(cron, timezone="UTC")
    assert SETTINGS.triage_limit == 150 and SETTINGS.embed_limit == 500
    assert SETTINGS.swarm_daily_cap == 6 and SETTINGS.swarm_max_per_run == 2
    assert SETTINGS.llm_daily_budget_usd == 3.0 and SETTINGS.llm_budget_hard_stop is True


def test_old_cadence_is_reachable_via_settings():
    old = SETTINGS.model_copy(
        update={
            "cron_news_ingest": "*/15 * * * *",
            "cron_triage": "10,40 * * * *",
            "cron_embed": "20,50 * * * *",
            "cron_swarm": "25 * * * *",
        }
    )
    crons = _crons(old)
    assert crons["ingest.news"] == "*/15 * * * *" and crons["triage"] == "10,40 * * * *"
    assert crons["embed"] == "20,50 * * * *" and crons["swarm"] == "25 * * * *"
    # the registered callables are the job functions, unchanged names
    sched = FakeScheduler()
    jobs.register_intelligence_jobs(sched, old)
    assert sched.jobs["triage"][1] is jobs.job_triage
    assert sched.jobs["embed"][1] is jobs.job_embed
    assert sched.jobs["swarm"][1] is jobs.job_swarm_consumer


def test_triage_and_embed_jobs_use_the_settings_limits_and_the_budget_guard(monkeypatch):
    from sova.intelligence import embeddings as embeddings_mod
    from sova.intelligence import triage as triage_mod

    seen: dict = {}
    monkeypatch.setattr(jobs, "_record_run", lambda key, name, fn: seen.update(out=fn("S")))
    monkeypatch.setattr(jobs, "_llm", lambda: "LLM")
    monkeypatch.setattr(
        jobs,
        "get_settings",
        lambda: SETTINGS.model_copy(update={"triage_limit": 77, "embed_limit": 333}),
    )
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: seen.update(job=job))

    class Rep:
        def __init__(self, **kw):
            self.__dict__.update(kw)

    def fake_triage(session, llm, limit):
        seen["limit"] = limit
        return Rep(triaged=1)

    monkeypatch.setattr(triage_mod, "triage_pending", fake_triage)
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: True)
    jobs.job_triage()
    assert seen["limit"] == 77 and seen["out"] == {"triaged": 1}
    jobs.job_triage(limit=5)
    assert seen["limit"] == 5

    def fake_embed(session, llm, limit):
        seen["embed_limit"] = limit
        return Rep(embedded=2)

    monkeypatch.setattr(embeddings_mod, "process_new_events", fake_embed)
    jobs.job_embed()
    assert seen["embed_limit"] == 333

    # budget exhausted: recorded as skipped, triage never called
    seen.clear()
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: False)
    monkeypatch.setattr(triage_mod, "triage_pending", lambda *a, **k: pytest.fail("called"))
    jobs.job_triage()
    assert "budget" in seen["out"]["skipped"] and "limit" not in seen


# ---------------------------------------------------------------- swarm cap
def test_swarm_budget_math():
    assert jobs.swarm_budget(used_today=0, daily_cap=6, per_run=2) == 2
    assert jobs.swarm_budget(5, 6, 2) == 1
    assert jobs.swarm_budget(6, 6, 2) == 0
    assert jobs.swarm_budget(9, 6, 2) == 0  # manual runs can overshoot; never negative
    assert jobs.swarm_budget(0, 6, 10) == 6  # per-run never exceeds the day


@requires_db
def test_swarm_consumer_respects_the_daily_cap(db_session, monkeypatch):
    before = jobs.swarms_run_today(db_session)  # live DB may already hold today's swarms
    orch = ensure_agent(db_session, ORCHESTRATOR_KEY, "Orchestrator", "orchestrator")
    for _ in range(2):
        finish_run(start_run(db_session, orch, "event", {"swarm": "research"}), output={})
    db_session.flush()
    assert jobs.swarms_run_today(db_session) == before + 2
    settings = SETTINGS.model_copy(update={"swarm_daily_cap": before + 3, "swarm_max_per_run": 2})
    assert jobs.swarm_allowance(db_session, settings) == (1, before + 2)

    captured: dict = {}
    monkeypatch.setattr(
        jobs, "_record_run", lambda key, name, fn: captured.update(out=fn(db_session))
    )
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)
    monkeypatch.setattr(jobs, "_llm", lambda: None)
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: True)
    monkeypatch.setattr(
        jobs,
        "consume_swarms",
        lambda session, llm, max_swarms, max_age_h=None: {
            "swarms": [],
            "failed": 0,
            "max": max_swarms,
            "max_age_h": max_age_h,
        },
    )
    jobs.job_swarm_consumer()
    out = captured["out"]
    assert out["max"] == 1 and out["daily"] == {"used_today": before + 2, "cap": before + 3}
    assert out["max_age_h"] == settings.swarm_max_age_h  # stale queue items expire first
    assert isinstance(out["pending"], int)
    # an explicit smaller max_swarms wins; a bigger one does not
    jobs.job_swarm_consumer(max_swarms=0)
    assert captured["out"]["skipped"].startswith("daily swarm cap reached") or (
        captured["out"].get("max") == 0
    )
    # the day is spent -> skipped, no consume
    finish_run(start_run(db_session, orch, "event", {"swarm": "research"}), output={})
    db_session.flush()
    monkeypatch.setattr(jobs, "consume_swarms", lambda *a, **k: pytest.fail("cap ignored"))
    jobs.job_swarm_consumer()
    assert "daily swarm cap reached" in captured["out"]["skipped"]
    # budget exhausted -> skipped before the cap is even consulted
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: False)
    jobs.job_swarm_consumer()
    assert "budget" in captured["out"]["skipped"]


# ------------------------------------------------------------------ pricing
def test_estimate_cost_per_model_including_cache_tokens():
    assert cost.estimate_cost_usd(USAGE, HAIKU) == pytest.approx(0.05 + 0.075 + 0.009 + 0.01625)
    assert cost.estimate_cost_usd(USAGE, "anthropic.claude-sonnet-4-5-20250929-v1:0") == (
        pytest.approx(0.15 + 0.225 + 0.027 + 0.04875)
    )
    assert cost.estimate_cost_usd(USAGE, "us.anthropic.claude-opus-4-1-20250805-v1:0") == (
        pytest.approx(0.75 + 1.125 + 0.135 + 0.24375)
    )
    assert cost.estimate_cost_usd({"input": 1_000_000}, "amazon.titan-embed-text-v2:0") == (
        pytest.approx(0.02)
    )
    # longest prefix wins: Opus 4 ($15) vs Opus 4.5 ($5); Sonnet 5 ($2) vs Sonnet 4.x ($3)
    assert cost.price_for("anthropic.claude-opus-4-20250514-v1:0")[0].input == 15.0
    assert cost.price_for("global.anthropic.claude-opus-4-5-20251101-v1:0")[0].input == 5.0
    assert cost.price_for("anthropic.claude-sonnet-5-20260201-v1:0")[0].input == 2.0
    # first-party ids and alias usage keys are accepted; None usage is free
    assert cost.estimate_cost_usd({"tokens_in": 1_000_000}, "claude-haiku-4-5") == 1.0
    assert cost.estimate_cost_usd(None, HAIKU) == 0.0
    assert cost.estimate_cost_usd({"input": 10**9}, "scripted") == 0.0


def test_unknown_model_uses_the_configurable_default_price():
    settings = SETTINGS.model_copy(
        update={"llm_default_price_in_per_m": 2.0, "llm_default_price_out_per_m": 4.0}
    )
    price, known = cost.price_for("mystery-model-v9", settings)
    assert known is False and (price.input, price.output) == (2.0, 4.0)
    assert (price.cache_read, price.cache_write) == (pytest.approx(0.2), pytest.approx(2.5))
    usage = {"input": 1_000_000, "output": 1_000_000}
    assert cost.estimate_cost_usd(usage, "mystery-model-v9", settings=settings) == 6.0
    assert cost.price_for(HAIKU, settings)[1] is True


# -------------------------------------------------------------------- ledger
def _runs_for_nonce(db_session, nonce):
    orch = ensure_agent(db_session, f"zz.orch.{nonce}", "o", "orchestrator")
    geo = ensure_agent(db_session, f"zz.geo.{nonce}", "g", "research")
    brief = ensure_agent(db_session, f"zz.brief.{nonce}", "b", "strategy")
    model = f"anthropic.claude-haiku-4-5-{nonce}"
    parent = start_run(db_session, orch, "event", {})
    child = start_run(db_session, geo, "event", {}, parent_run_id=parent.id)
    finish_run(
        child,
        output={"_usage": {"input": 1_000_000, "output": 0}, "_model": model},
        tokens_in=1_000_000,
        tokens_out=0,
    )
    # the orchestrator parent carries the children's totals: must NOT be counted again
    finish_run(parent, output={"registered": []}, tokens_in=1_000_000, tokens_out=0)
    legacy = start_run(db_session, brief, "schedule", {})
    finish_run(legacy, output={"note": "no _usage"}, tokens_in=200_000, tokens_out=100_000)
    db_session.flush()
    return orch, geo, brief, model


@requires_db
def test_spend_aggregates_agent_runs_without_double_counting(db_session):
    nonce = uuid.uuid4().hex[:8]
    orch, geo, brief, model = _runs_for_nonce(db_session, nonce)
    settings = SETTINGS.model_copy(update={"llm_provider": "bedrock", "bedrock_model_id": HAIKU})
    now = datetime.now(UTC)
    since, until = now - timedelta(hours=1), now + timedelta(minutes=1)

    rep = cost.spend(db_session, since, until, by="agent", settings=settings)
    rows = {r.key: r for r in rep.rows if nonce in r.key}
    assert set(rows) == {geo.key, brief.key}  # parent skipped
    assert rows[geo.key].cost_usd == pytest.approx(1.0) and rows[geo.key].runs == 1
    assert rows[brief.key].cost_usd == pytest.approx(0.2 + 0.5)  # tokens priced uncached
    assert rows[brief.key].input == 200_000 and rows[brief.key].output == 100_000
    assert rep.total_usd >= 1.7 and rep.unknown_models == []

    by_model = cost.spend(db_session, since, until, by="model", settings=settings)
    assert {r.key: r.cost_usd for r in by_model.rows}[model] == pytest.approx(1.0)
    by_day = cost.spend(db_session, since, until, by="day", settings=settings)
    today = {r.key: r for r in by_day.rows}[now.date().isoformat()]
    assert today.cost_usd >= 1.7
    assert by_day.as_dict()["rows"][0]["key"] == by_day.rows[0].key

    # window: nothing of ours after `until`
    later = cost.spend(db_session, until, until + timedelta(hours=1), settings=settings)
    assert not [r for r in later.rows if nonce in r.key]
    assert cost.spend_today(db_session, settings=settings).total_usd >= 1.7
    with pytest.raises(ValueError):
        cost.spend(db_session, since, until, by="week")


@requires_db
def test_budget_guard_blocks_audits_once_per_job_and_day(db_session):
    nonce = uuid.uuid4().hex[:8]
    agent = ensure_agent(db_session, f"zz.spend.{nonce}", "s", "research")
    run = start_run(db_session, agent, "schedule", {})
    finish_run(run, output={"_usage": {"input": 5_000_000}, "_model": HAIKU})  # $5 today
    db_session.flush()
    job = f"job.{nonce}"
    tight = SETTINGS.model_copy(update={"llm_daily_budget_usd": 3.0, "llm_budget_hard_stop": True})

    assert cost.budget_guard(db_session, job, settings=tight) is False
    assert cost.budget_guard(db_session, job, settings=tight) is False

    def audits(name):
        return (
            db_session.execute(
                select(AuditLog).where(
                    AuditLog.action == cost.BUDGET_EXCEEDED_ACTION, AuditLog.actor_id == name
                )
            )
            .scalars()
            .all()
        )

    rows = audits(job)
    assert len(rows) == 1 and rows[0].actor_kind == "system" and rows[0].object_id == job
    assert rows[0].context["budget_usd"] == 3.0 and rows[0].context["spend_usd"] >= 5.0
    assert rows[0].context["day"] == datetime.now(UTC).date().isoformat()
    # each job gets its own once-a-day audit
    assert cost.budget_guard(db_session, job + ".b", settings=tight) is False
    assert len(audits(job + ".b")) == 1
    # soft mode: audited, but the job may run
    soft = tight.model_copy(update={"llm_budget_hard_stop": False})
    assert cost.budget_guard(db_session, job + ".soft", settings=soft) is True
    assert audits(job + ".soft")[0].context["hard_stop"] is False
    # generous budget: allowed, nothing audited; 0 disables the guard entirely
    loose = tight.model_copy(update={"llm_daily_budget_usd": 1_000_000.0})
    assert cost.budget_guard(db_session, job + ".ok", settings=loose) is True
    assert audits(job + ".ok") == []
    off = tight.model_copy(update={"llm_daily_budget_usd": 0.0})
    assert cost.budget_guard(db_session, job + ".off", settings=off) is True
    assert audits(job + ".off") == []


# ------------------------------------------------------------- AlphaVantage
PREMIUM = {
    "Information": "Thank you for using Alpha Vantage! This is a premium endpoint. You may "
    "subscribe to any of the premium plans at https://www.alphavantage.co/premium/"
}


def _client(payload):
    return httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    )


def test_alphavantage_premium_reply_is_not_entitled_and_budget_matches_the_free_tier():
    source = AlphaVantageNewsSource("key", client=_client(PREMIUM))
    assert source._budget.per_day == 25 and source._budget.per_minute == 5
    with pytest.raises(SourceNotEntitled) as exc:
        source.fetch(None)
    assert isinstance(exc.value, SourceUnavailable) and "premium" in str(exc.value)
    chk = source.check()
    assert chk.ok is False and chk.configured is False and "not entitled" in chk.detail
    throttled = AlphaVantageNewsSource("key", client=_client({"Note": "5 calls per minute"}))
    with pytest.raises(SourceNotEntitled):
        throttled.fetch(None)
    # a bad request / bad key is still a real failure
    bad = AlphaVantageNewsSource("key", client=_client({"Error Message": "Invalid API call"}))
    with pytest.raises(SourceUnavailable) as exc2:
        bad.fetch(None)
    assert not isinstance(exc2.value, SourceNotEntitled)
    assert bad.check().configured is True and bad.check().ok is False


@requires_db
def test_ingest_records_not_entitled_as_skipped_and_logs_once_a_day(db_session, caplog):
    from sova.ingestion.news import service
    from sova.ingestion.news.service import ingest_source_safe

    nonce = uuid.uuid4().hex[:8]

    class Premium(NewsSource):
        name = f"zz.premium.{nonce}"

        def fetch(self, since, limit=100):
            raise SourceNotEntitled(f"{self.name}: Information: premium endpoint")

        def check(self) -> SourceCheck:
            return SourceCheck(self.name, False, "n/a", configured=False)

    with caplog.at_level(logging.INFO, logger=service.__name__):
        first = ingest_source_safe(db_session, Premium())
        second = ingest_source_safe(db_session, Premium())
    assert first.skipped and "premium" in first.skipped and first.errors == []
    assert first.fetched == 0 and first.as_dict()["skipped"] == first.skipped
    assert second.skipped == first.skipped
    row = db_session.execute(select(Source).where(Source.name == Premium.name)).scalar_one()
    assert "premium" in row.config["last_skip"] and row.config["last_skip_at"]
    assert "last_error" not in row.config  # a soft skip is never recorded as a failure
    infos = [r for r in caplog.records if r.levelno == logging.INFO and Premium.name in r.message]
    assert len(infos) == 1 and "not entitled" in infos[0].message


# ------------------------------------------------------------- CLI and API
@requires_db
def test_cost_cli_prints_rows_total_and_budget(db_session, capsys, monkeypatch):
    from sova import cli

    nonce = uuid.uuid4().hex[:8]
    _orch, geo, brief, model = _runs_for_nonce(db_session, nonce)

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(cli, "session_scope", scope)
    assert cli.main(["cost", "today"]) == 0
    out = capsys.readouterr().out
    assert geo.key in out and brief.key in out and "total: $" in out and "budget:" in out
    assert "list prices" in out
    assert cli.main(["cost", "month", "--by", "model"]) == 0
    assert model in capsys.readouterr().out
    assert cli.main(["cost", "today", "--by", "day"]) == 0
    assert datetime.now(UTC).date().isoformat() in capsys.readouterr().out


@requires_db
def test_cost_endpoint_shape():
    from fastapi.testclient import TestClient

    from sova.api.main import app

    resp = TestClient(app).get("/api/v0/cost?days=3")
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 3
    assert {"since", "until", "total_usd", "today_usd", "budget_usd", "hard_stop"} <= set(body)
    assert isinstance(body["by_day"], list) and isinstance(body["by_agent"], list)
    assert body["today_usd"] <= body["total_usd"] + 1e-9
    for row in body["by_day"]:
        assert {"key", "runs", "input", "output", "cache_read", "cache_write", "cost_usd"} <= set(
            row
        )


# ------------------------------------------------------------------ Haiku 5.x rows
def test_haiku_5_5_ids_price_at_the_placeholder_not_the_unverified_5x_row():
    """Longest prefix wins: every Haiku 5.5 id lands on the `-5-5` placeholder (Haiku 4.5
    rates, a deliberate over-estimate) even though the shorter `anthropic.claude-haiku-5`
    row exists; that shorter row is explicitly unverified and only catches other 5.x ids."""
    for mid in (
        "us.anthropic.claude-haiku-5-5",
        "anthropic.claude-haiku-5-5",
        "global.anthropic.claude-haiku-5-5-20260401-v1:0",
        "claude-haiku-5-5",
    ):
        price, known = cost.price_for(mid)
        assert known, mid
        assert (price.input, price.output, price.cache_read, price.cache_write) == (
            1.00,
            5.00,
            0.10,
            1.25,
        ), mid
        assert "placeholder" in price.label.lower(), mid
    generic, known = cost.price_for("anthropic.claude-haiku-5-0")
    assert known and (generic.input, generic.output) == (0.10, 0.50)
    assert "unverified" in generic.label.lower() and "5-5" in generic.label
    assert cost.estimate_cost_usd({"tokens_in": 1_000_000}, "us.anthropic.claude-haiku-5-5") == 1.0
