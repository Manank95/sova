"""Worker job wiring flagged by the P4 verifier: the generic `paper.run` tick must skip
strategies that own their jobs (LLM-operated / intraday), and the 24/7 markets need a
daily 1d bars job so `ctx.bars(sym, n, "1d")` and the 30h stale-data check stay fresh
for crypto in paper. No network: the scheduler is a fake and the engine is stubbed."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from sova.execution.registry import ensure_strategy_row, register
from sova.execution.strategy import CodeStrategy
from sova.worker import jobs
from sova.worker.execution_jobs import owns_its_jobs, run_paper_strategies
from tests.conftest import requires_db


class FakeScheduler:
    def __init__(self):
        self.jobs: dict[str, tuple[str, object]] = {}

    def add_cron_job(self, key, cron, fn):
        self.jobs[key] = (cron, fn)

    def start(self):
        pass

    def shutdown(self):
        pass


def test_daily_1d_bars_job_for_crypto_and_forex_is_registered(monkeypatch):
    """Verifier m7: `bars.24x7` ingests 1h only, so 1d bars for crypto went stale and
    `stale_data` (30h) would block crypto buys AND closes. A 00:10 UTC daily job pulls
    1d bars (7 days) under its own agent key."""
    sched = FakeScheduler()
    jobs.register_ingestion_jobs(sched)
    assert sched.jobs["bars.24x7"][0] == "5 */4 * * *"
    assert sched.jobs["bars.24x7.daily"][0] == "10 0 * * *"
    calls: list[tuple] = []
    monkeypatch.setattr(jobs, "job_ingest_bars", lambda *a, **kw: calls.append((a, kw)))
    sched.jobs["bars.24x7"][1]()
    sched.jobs["bars.24x7.daily"][1]()
    assert calls[0] == ((("crypto", "forex"),), {"timeframe": "1h", "days": 3})
    assert calls[1] == (
        (("crypto", "forex"),),
        {"timeframe": "1d", "days": 7, "agent_key": "ingest.bars.crypto_forex.1d"},
    )


def test_job_ingest_bars_records_under_the_given_agent_key(monkeypatch):
    recorded: list[tuple[str, str]] = []
    monkeypatch.setattr(jobs, "_record_run", lambda key, name, fn: recorded.append((key, name)))
    jobs.job_ingest_bars(("crypto", "forex"), timeframe="1h", days=3)
    jobs.job_ingest_bars(
        ("crypto", "forex"), timeframe="1d", agent_key="ingest.bars.crypto_forex.1d"
    )
    assert recorded == [
        ("ingest.bars.crypto_forex", "Bars crypto,forex 1h"),
        ("ingest.bars.crypto_forex.1d", "Bars crypto,forex 1d"),
    ]


def test_owns_its_jobs_predicate():
    class Code(CodeStrategy):
        key = "code_only"
        family = "quant"

    class Bars(Code):
        intraday_timeframe = "1m"

    class Model(Code):
        uses_llm = True

    plain = SimpleNamespace(config={})
    assert owns_its_jobs(plain, Code) is None
    assert owns_its_jobs(plain, None) is None  # unknown key: left to the engine to report
    assert "uses_llm" in owns_its_jobs(plain, Model)
    assert "intraday_timeframe" in owns_its_jobs(plain, Bars)
    assert "intraday_timeframe" in owns_its_jobs(
        SimpleNamespace(config={"intraday_timeframe": "5m"}), Code
    )


@requires_db
def test_paper_run_skips_strategies_that_own_their_jobs(db_session, monkeypatch):
    """Verifier M1(a): the 21:30 UTC tick builds its engine WITHOUT an LLM; ticking
    a strategy with a model there is not a brief (and used to suppress the real one). LLM /
    intraday strategies are reported as skipped, code-only strategies still tick."""
    from sova.execution import engine as engine_mod
    from sova.execution.engine import RunReport

    ticked: list[str] = []

    class FakeEngine:
        def __init__(self, session, broker, **kwargs):
            self.session, self.broker = session, broker

        def reconcile_submitted(self, now=None):
            return RunReport("*", uuid.uuid4())

        def run_schedule(self, key):
            ticked.append(key)
            return RunReport(key, uuid.uuid4(), signals=0)

    monkeypatch.setattr(engine_mod, "ExecutionEngine", FakeEngine)
    nonce = uuid.uuid4().hex[:6].lower()

    class Code(CodeStrategy):
        key = f"codej_{nonce}"
        family = "quant"
        default_config = {"universe": []}

    class Model(Code):
        key = f"modelj_{nonce}"
        uses_llm = True

    class Bars(Code):
        key = f"barsj_{nonce}"
        intraday_timeframe = "5m"

    for cls in (Model, Code, Bars):
        register(cls)
        ensure_strategy_row(db_session, cls).status = "paper"
    db_session.flush()
    out = run_paper_strategies(db_session, now=datetime(2026, 9, 19, 21, 30, tzinfo=UTC))
    assert Code.key in ticked and Model.key not in ticked and Bars.key not in ticked
    assert out["strategies"][Model.key]["skipped"].startswith("owns its jobs: uses_llm")
    assert out["strategies"][Bars.key]["skipped"].startswith("owns its jobs: intraday_timeframe")
    assert out["strategies"][Code.key]["signals"] == 0
    assert out["skipped"] >= 2 and out["count"] >= 3


@requires_db
def test_record_run_marks_the_run_failed_but_keeps_the_output_on_jobfailed(db_session, monkeypatch):
    """A job whose model step failed after it wrote its report raises JobFailed(output=...):
    the agent run is `failed` (not `succeeded` with an `error` key buried in the output),
    the output is kept and the transaction is committed, not rolled back."""
    from contextlib import contextmanager

    from sqlalchemy import select

    from sova.models import Agent, AgentRun, AuditLog

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(jobs, "session_scope", scope)
    key = f"zz.jobfailed.{uuid.uuid4().hex[:6]}"

    def body(session):
        raise jobs.JobFailed("model call failed: boom", output={"market": "US", "error": "boom"})

    jobs._record_run(key, "jobfailed test", body)
    run = db_session.execute(
        select(AgentRun).join(Agent, Agent.id == AgentRun.agent_id).where(Agent.key == key)
    ).scalar_one()
    assert run.status == "failed" and run.error == "JobFailed: model call failed: boom"
    assert run.output == {"market": "US", "error": "boom"} and run.finished_at is not None
    audits = db_session.execute(
        select(AuditLog).where(AuditLog.actor_id == key, AuditLog.action == "job.failed")
    ).scalars().all()  # fmt: skip
    assert len(audits) == 1


@requires_db
def test_record_run_retries_once_after_a_deadlock(db_session, monkeypatch):
    """Live 2026-10-11: triage deadlocked against a concurrent writer and the run was
    simply marked failed. A deadlock must roll the attempt back and run once more."""
    from contextlib import contextmanager

    from sqlalchemy.exc import OperationalError

    from sova.models import Agent, AgentRun

    @contextmanager
    def scope():
        yield db_session

    monkeypatch.setattr(jobs, "session_scope", scope)
    slept: list[float] = []
    calls = {"n": 0}

    class DeadlockDetected(Exception):
        pass

    def flaky(session):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OperationalError("UPDATE events ...", {}, DeadlockDetected("deadlock detected"))
        return {"ok": calls["n"]}

    key = f"zz.retry.{uuid.uuid4().hex[:6]}"
    jobs._record_run(key, "retry test", flaky, _sleep=slept.append)
    assert calls["n"] == 2 and slept == [jobs.DEADLOCK_RETRY_DELAY_S]
    assert jobs.is_deadlock(OperationalError("x", {}, DeadlockDetected("deadlock detected")))
    runs = [
        r
        for r in db_session.query(AgentRun)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .filter(Agent.key == key)  # this job's runs only - not every live agent run
        if r.output == {"ok": 2}
    ]
    assert len(runs) == 1 and runs[0].status == "succeeded"
