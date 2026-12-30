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
from sova.intelligence.agents import ensure_agent, finish_run, start_run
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
    # one sequential pass (triage -> embed -> swarms -> decision shadow) per LLM slot
    assert crons["intelligence.pass"] == "5 2,11,22 * * *"
    assert "triage" not in crons and "embed" not in crons and "swarm" not in crons
    assert "decision.shadow" not in crons
    assert crons["score"] == "0 23 * * *"
    # bars unchanged
    assert crons["bars.us"] == "15 21 * * 1-5" and crons["bars.in"] == "15 10 * * 1-5"
    assert crons["bars.24x7"] == "5 */4 * * *" and crons["bars.24x7.daily"] == "10 0 * * *"
    for cron in crons.values():  # every default must be a valid crontab for APScheduler
        CronTrigger.from_crontab(cron, timezone="UTC")
    assert SETTINGS.triage_limit == 150 and SETTINGS.embed_limit == 2000
    assert SETTINGS.swarm_max_per_run == 2 and SETTINGS.swarm_max_age_h == 36.0
    assert SETTINGS.llm_daily_budget_usd == 3.0 and SETTINGS.llm_budget_hard_stop is True


def test_old_cadence_is_reachable_via_settings():
    old = SETTINGS.model_copy(
        update={"cron_news_ingest": "*/15 * * * *", "cron_triage": "10,40 * * * *"}
    )
    crons = _crons(old)
    assert crons["ingest.news"] == "*/15 * * * *"
    assert crons["intelligence.pass"] == "10,40 * * * *"
    sched = FakeScheduler()
    jobs.register_intelligence_jobs(sched, old)
    assert sched.jobs["intelligence.pass"][1] is jobs.job_intelligence_pass


def test_intelligence_pass_runs_every_step_and_survives_a_failing_one(monkeypatch):
    """S1: one sequential job replaces four crons with
    minute offsets; a step that raises is logged and the next step still runs."""
    order: list[str] = []
    monkeypatch.setattr(jobs, "job_prescore", lambda: order.append("prescore"))
    monkeypatch.setattr(jobs, "job_themes", lambda: order.append("themes"))
    monkeypatch.setattr(jobs, "job_triage", lambda: order.append("triage"))

    def boom():
        order.append("embed")
        raise RuntimeError("embed exploded")

    monkeypatch.setattr(jobs, "job_embed", boom)
    monkeypatch.setattr(jobs, "job_swarm_consumer", lambda: order.append("swarm"))
    monkeypatch.setattr(jobs, "job_decision_shadow", lambda: order.append("shadow"))
    jobs.job_intelligence_pass()
    # prescore first: triage ranks by it (lessons/0021)
    # embed before triage (duplicates collapse first); themes before the swarm reads them
    assert order == ["prescore", "embed", "triage", "themes", "swarm", "shadow"]
    assert jobs.INTELLIGENCE_STEPS[0] == "prescore"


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

    def fake_triage(session, llm, limit, **kw):
        seen["limit"] = limit
        seen["kw"] = kw
        return Rep(triaged=1)

    monkeypatch.setattr(triage_mod, "triage_pending", fake_triage)
    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: True)
    jobs.job_triage()
    assert seen["limit"] == 77 and seen["out"] == {"triaged": 1}
    assert seen["kw"] == {"window_h": 48.0, "min_prescore": 0.1, "swarm_min_relevance": 0.5}
    jobs.job_triage(limit=5)
    assert seen["limit"] == 5

    def fake_embed(session, llm, limit, **kw):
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
@requires_db
def test_swarm_consumer_respects_the_per_run_cap(db_session, monkeypatch):
    """S2: the per-pass count and the USD budget are the only caps (no per-day swarm count)."""
    settings = SETTINGS.model_copy(update={"swarm_max_per_run": 1})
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
        lambda session, llm, max_swarms, max_age_h=None, **kw: {
            "swarms": [],
            "failed": 0,
            "max": max_swarms,
            "max_age_h": max_age_h,
        },
    )
    jobs.job_swarm_consumer()
    out = captured["out"]
    assert out["max"] == 1 and "daily" not in out
    assert out["max_age_h"] == settings.swarm_max_age_h  # stale queue items expire first
    assert isinstance(out["pending"], int)
    captured.clear()
    jobs.job_swarm_consumer(max_swarms=0)
    assert captured["out"]["skipped"] == "swarm_max_per_run is 0"
    # an explicit bigger max_swarms does not raise the per-run cap
    jobs.job_swarm_consumer(max_swarms=5)
    assert captured["out"]["max"] == 1
    # budget exhausted -> skipped before anything is consumed
    monkeypatch.setattr(jobs, "consume_swarms", lambda *a, **k: pytest.fail("budget ignored"))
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


@requires_db
def test_etf_brief_is_skipped_when_the_budget_is_exhausted(db_session, monkeypatch):
    from sova.worker import intraday_jobs

    monkeypatch.setattr(cost, "budget_guard", lambda session, job, **kw: job != "etf.brief")
    friday_0946_et = datetime(2026, 9, 18, 13, 46, tzinfo=UTC)
    out = intraday_jobs.run_briefs(db_session, now=friday_0946_et)
    assert "budget" in out["skipped"]
    # force (manual run) bypasses the guard; with no LLM strategy deployed it is a no-op
    monkeypatch.setattr(cost, "budget_guard", lambda *a, **k: pytest.fail("guard consulted"))
    monkeypatch.setattr(intraday_jobs, "intraday_strategies", lambda session: [])
    assert intraday_jobs.run_briefs(db_session, now=friday_0946_et, force=True)["count"] == 0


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
    """`GET /api/v1/ops/cost` (it replaced `/api/v0/cost` in P5 M7): admin, read only."""
    from fastapi.testclient import TestClient

    from sova.api.main import app

    client = TestClient(app)
    assert client.get("/api/v0/cost?days=3").status_code == 404
    by_day = client.get("/api/v1/ops/cost?range=7d&by=day")
    assert by_day.status_code == 200
    body = by_day.json()
    assert body["range"] == "7d" and body["by"] == "day"
    assert {"since", "until", "total_usd", "runs", "rows", "unknown_models"} <= set(body)
    for row in body["rows"]:
        assert {
            "key",
            "label",
            "runs",
            "input",
            "output",
            "cache_read",
            "cache_write",
            "cost_usd",
        } <= set(row)
    today = client.get("/api/v1/ops/cost").json()
    assert today["range"] == "today" and today["by"] == "agent"
    assert today["total_usd"] <= body["total_usd"] + 1e-9
    assert client.get("/api/v1/ops/cost?range=year").status_code == 422
    assert client.get("/api/v1/ops/cost?by=nothing").status_code == 422


# ------------------------------------------------------------------ Haiku 5.x rows
def test_haiku_5_5_ids_price_at_the_placeholder_not_the_unverified_5x_row():
    """Longest prefix wins: every Haiku 5.5 id lands on the `-5-5` placeholder (Haiku 4.5
    rates, a deliberate over-estimate) even though the shorter `anthropic.claude-haiku-5`
    row exists; that shorter row is explicitly unverified and only catches other 5.x ids."""
    for mid in (
        "us.anthropic.claude-haiku-5-5",
        "anthropic.claude-haiku-5-5",
        "global.anthropic.claude-haiku-5-5-20260401-v1:0",
    ):  # the bare first-party id "claude-haiku-5-5" has its own Anthropic API row
        # (tests/test_anthropic_provider.py)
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
