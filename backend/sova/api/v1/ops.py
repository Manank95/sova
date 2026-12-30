"""Operations reads (admin): the worker's health, its jobs and their history, the doctor's
checks, what the models cost, data quality and the audit log. Service functions for
`/api/v1/ops/*` (routes in `ops_routes.py`) and for the `ops_health` / `llm_cost` tools.

Everything here reads. Nothing writes a row or a file: the doctor's data-directory probe,
which creates and removes a file, is replaced by a permission check (`check_data_dir_ro`),
and the model probe (`sova doctor --llm`) is never run from the API.

Error texts, audit values and check details can quote fetched text (a feed's error page, a
headline inside an exception). They leave as plain strings, cut to a bounded length, for a
text renderer; nothing here parses or acts on them (lessons/0002, 0029).
"""

from __future__ import annotations

import os
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

import sova
from sova.api.v1 import activity, rows, wording
from sova.api.v1.schemas import (
    AuditLogPage,
    AuditLogRow,
    BarGap,
    CallCoverageRow,
    DoctorCheck,
    LlmBudget,
    OpsAgentRow,
    OpsAgentsOut,
    OpsBudgetOut,
    OpsCostOut,
    OpsCostRow,
    OpsDataQualityOut,
    OpsDoctorOut,
    OpsHealth,
    OpsJob,
    OpsJobRun,
    OpsJobRunsPage,
    OpsJobsOut,
    SplitApplied,
    WorkerHealth,
)
from sova.config import Settings
from sova.execution import manifest
from sova.models import Agent, AgentRun, AuditLog, Event, User

TEXT_MAX = 500  # an error or a check detail on the wire


def _text(value: Any, limit: int = TEXT_MAX) -> str:
    """Untrusted text for the wire: one bounded plain string."""
    return str(value or "")[:limit]


def worker_health(settings: Settings, now: datetime | None = None) -> WorkerHealth:
    from sova.worker import heartbeat as hb

    now = now or datetime.now(UTC)
    beat = hb.read_heartbeat(hb.heartbeat_path(settings))
    age = hb.heartbeat_age(beat, now)
    problems = hb.problems_of(beat)
    return WorkerHealth(
        healthy=hb.is_fresh(beat, now=now) and not problems,
        heartbeat_at=hb.heartbeat_time(beat),
        age_seconds=age.total_seconds() if age is not None else None,
        problems=[_text(x) for x in problems],
    )


def health(session: Session, settings: Settings, now: datetime | None = None) -> OpsHealth:
    from sova.intelligence.cost import spend_today

    now = now or datetime.now(UTC)
    spent = float(spend_today(session, now, settings=settings).total_usd)
    return OpsHealth(
        version=sova.__version__,
        database="up",
        worker=worker_health(settings, now),
        llm=LlmBudget(
            today_usd=round(spent, 4),
            budget_usd=float(settings.llm_daily_budget_usd or 0),
            hard_stop=bool(settings.llm_budget_hard_stop),
        ),
        running=activity.running(session, now),
    )


def cost(session: Session, settings: Settings, days: int = 1, by: str = "agent") -> dict[str, Any]:
    """Priced LLM usage of the last `days` UTC days (1 = today), as `sova cost` prints."""
    from sova.intelligence.cost import day_start, spend

    now = datetime.now(UTC)
    since = day_start(now) - timedelta(days=max(1, int(days)) - 1)
    return spend(session, since, now + timedelta(seconds=1), by=by, settings=settings).as_dict()


# ------------------------------------------------------------------------------ jobs
# The agent keys a scheduled job records its runs under, where they differ from the job
# key (`_record_run(...)` in sova/worker/*_jobs.py). A job not listed records under its own
# key. `tests/test_api_v1_m7.py` checks every registered job against the worker modules.
JOB_AGENTS: dict[str, tuple[str, ...]] = {
    "heartbeat": ("system.heartbeat",),
    "bars.us": ("ingest.bars.equity_etf_index_future",),
    "bars.in": ("ingest.bars.equity_index",),
    "bars.24x7": ("ingest.bars.crypto_forex",),
    "bars.24x7.daily": ("ingest.bars.crypto_forex.1d",),
    # One recorded run per step, in the order they run (`job_intelligence_pass`).
    "intelligence.pass": (
        "prescore.job",
        "embeddings.job",
        "triage.job",
        "themes.job",
        "swarm.consumer",
        "decision.shadow.job",
    ),
    "score": ("scorer.job",),
    "paper.fill.nse": ("paper.fill",),
    "paper.fill.us": ("paper.fill",),
    "review.weekly.retry": ("review.weekly",),
    # A strategy's own jobs say it in its folder (`recorded_as:` in strategy.yaml).
    **{
        job.job: manifest.recorded_as(m, job)
        for m in manifest.manifests().values()
        for job in m.schedule
        if manifest.recorded_as(m, job) != (job.job,)
    },
}

_REGISTERED: list[tuple[str, str]] | None = None
_REGISTERED_LOCK = threading.Lock()


def registered_jobs() -> list[tuple[str, str]]:
    """(job key, crontab) of every job this code registers, in registration order. Read
    by handing the worker's own `register_jobs` a recorder: no scheduler is built or
    started, nothing runs, no database is touched. Kept for the life of the process (the
    cron strings come from Settings, which a process reads once)."""
    global _REGISTERED
    with _REGISTERED_LOCK:
        if _REGISTERED is None:
            from sova.providers.base import SchedulerPort
            from sova.worker import main as worker_main

            class _Recorder(SchedulerPort):
                def __init__(self) -> None:
                    self.jobs: list[tuple[str, str]] = []

                def add_cron_job(self, key: str, cron: str, fn) -> None:  # noqa: ARG002
                    self.jobs.append((str(key), str(cron)))

                def start(self) -> None:  # pragma: no cover - never started
                    raise RuntimeError("the API never starts a scheduler")

                def shutdown(self) -> None:  # pragma: no cover
                    return None

            recorder = _Recorder()
            worker_main.register_jobs(recorder)
            _REGISTERED = recorder.jobs
        return list(_REGISTERED)


def job_agents(key: str) -> tuple[str, ...]:
    return JOB_AGENTS.get(key, (key,))


def _run_out(run: AgentRun, agent_key: str) -> OpsJobRun:
    seconds = (
        (run.finished_at - run.started_at).total_seconds()
        if run.finished_at and run.started_at
        else None
    )
    # `output.skipped` means two things in the worker: a sentence (why the job did
    # nothing) or a number (how many items a job that DID run passed over, `paper.run`).
    # Only the sentence is a skip reason; the number is a count.
    raw = (run.output or {}).get("skipped") if isinstance(run.output, dict) else None
    skipped = raw if isinstance(raw, str) else None
    count = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
    return OpsJobRun(
        run_id=str(run.id),
        agent=agent_key,
        trigger=run.trigger,
        status=run.status,
        started_at=run.started_at,
        finished_at=run.finished_at,
        seconds=seconds,
        error=_text(run.error),
        skipped=_text(skipped) if skipped else "",
        skipped_count=count,
        cost_usd=float(run.cost_usd) if run.cost_usd is not None else None,
    )


def _last_scheduled(session: Session, agent_keys: set[str]) -> dict[str, OpsJobRun]:
    """agent key -> its newest run with trigger `schedule` (what `sova worker status`
    lists), one query for all of them."""
    if not agent_keys:
        return {}
    latest = (
        select(AgentRun.agent_id, func.max(AgentRun.started_at).label("at"))
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(AgentRun.trigger == "schedule", Agent.key.in_(agent_keys))
        .group_by(AgentRun.agent_id)
        .subquery()
    )
    found = session.execute(
        select(AgentRun, Agent.key)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .join(
            latest,
            (latest.c.agent_id == AgentRun.agent_id) & (latest.c.at == AgentRun.started_at),
        )
        .where(AgentRun.trigger == "schedule")
    ).all()
    out: dict[str, OpsJobRun] = {}
    for run, key in found:
        if key not in out or run.started_at > out[key].started_at:
            out[key] = _run_out(run, key)
    return out


RUN_SEVERITY = {"failed": 2, "running": 1, "succeeded": 0}


def worst_run(runs: list[OpsJobRun]) -> OpsJobRun | None:
    """Of the newest scheduled run of each agent a job records under, the one to show as
    the job's state: a failed step before a running one before a succeeded one, the
    newest among equals. A job of several steps (`intelligence.pass`) is therefore not
    shown green because its LAST step succeeded after an earlier one failed."""
    if not runs:
        return None
    return max(runs, key=lambda r: (RUN_SEVERITY.get(r.status, 0), r.started_at))


def pass_seconds(runs: list[OpsJobRun]) -> float | None:
    """How long the job's latest pass took: the sum of its steps' durations (the steps
    run one after another). None when it never ran or while any step has no duration yet
    (still running)."""
    if not runs or any(r.seconds is None for r in runs):
        return None
    return round(sum(r.seconds for r in runs), 3)


def jobs(session: Session, settings: Settings, now: datetime | None = None) -> OpsJobsOut:
    """Every job this code registers: its schedule, when the running worker fires it next
    (from the heartbeat file), and the newest scheduled run of each agent it records
    under (`last_runs`, in step order; `last_run` is the worst of them, `worst_run`).
    Runs are recorded per AGENT, not per job: jobs that record under the same agent
    (`paper.fill`, `.nse`, `.us`) show the same runs, and `shared_with` names the others
    so the screen can say so."""
    from sova.api.v1.strategies import scheduled_jobs

    now = now or datetime.now(UTC)
    registered = registered_jobs()
    next_runs = scheduled_jobs(settings)
    wanted = {a for key, _ in registered for a in job_agents(key)}
    last = _last_scheduled(session, wanted)
    users_of: dict[str, list[str]] = {}
    for key, _ in registered:
        for agent in job_agents(key):
            users_of.setdefault(agent, []).append(key)
    titles = {j.job: j.title for m in manifest.manifests().values() for j in m.schedule}
    out: list[OpsJob] = []
    for key, cron in registered:
        agents = job_agents(key)
        runs = [last[a] for a in agents if a in last]
        shared = [k for a in agents for k in users_of[a] if k != key]
        out.append(
            OpsJob(
                key=key,
                title=titles.get(key, ""),
                schedule=cron,
                agents=list(agents),
                registered=key in next_runs,
                next_fire=next_runs.get(key),
                last_run=worst_run(runs),
                last_runs=runs,
                pass_started_at=min((r.started_at for r in runs), default=None),
                pass_seconds=pass_seconds(runs),
                shared_with=list(dict.fromkeys(shared)),
            )
        )
    known = {key for key, _ in registered}
    unknown = sorted(k for k in next_runs if k not in known)
    notes: list[str] = []
    worker = worker_health(settings, now)
    if worker.heartbeat_at is None:
        notes.append("no worker heartbeat: next fire times are unknown (make worker-up)")
    elif not worker.healthy:
        notes.append("the worker's heartbeat is stale or unhealthy: next fire times may be old")
    missing = [j.key for j in out if not j.registered]
    if missing and worker.heartbeat_at is not None:
        notes.append(
            "not in the running worker (it was built from older code): " + ", ".join(missing)
        )
    return OpsJobsOut(as_of=now, worker=worker, jobs=out, unknown=unknown, notes=notes)


def job_runs(
    session: Session, key: str, cursor: str | None = None, limit: int | None = None
) -> OpsJobRunsPage:
    """The recorded runs of one job, newest first, every trigger (a manual run of the same
    agent is part of its history). 404 for a key this code does not register."""
    if key not in {k for k, _ in registered_jobs()}:
        raise HTTPException(status_code=404, detail="no such job")
    agents = job_agents(key)
    n = rows.clamp(limit)
    stmt = (
        select(AgentRun, Agent.key)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(Agent.key.in_(agents))
    )
    found = session.execute(rows._page(stmt, AgentRun.started_at, AgentRun.id, cursor, n)).all()
    page = found[:n]
    more = len(found) > n
    return OpsJobRunsPage(
        key=key,
        agents=list(agents),
        items=[_run_out(run, agent_key) for run, agent_key in page],
        next_cursor=rows.encode_cursor(page[-1][0].started_at, page[-1][0].id) if more else None,
    )


# ---------------------------------------------------------------------------- doctor
DOCTOR_TTL_S = 60
_DOCTOR: dict[str, Any] = {"at": 0.0, "out": None}
_DOCTOR_LOCK = threading.Lock()


def check_data_dir_ro(ctx) -> list:
    """The doctor's data-directory row without its write test: `sova doctor` creates and
    removes a probe file, the API asks the operating system instead and writes nothing."""
    from sova.ops import doctor as d

    path = ctx.data_dir()
    if not path.exists():
        return [d.Check("data dir", d.WARN, f"{path} missing", "created on first run")]
    if not os.access(path, os.W_OK | os.X_OK):
        return [
            d.Check(
                "data dir",
                d.FAIL,
                f"{path} is not writable by this process",
                "sudo chown -R $(id -u):$(id -g) data   (a root-running worker left it)",
            )
        ]
    return [d.Check("data dir", d.OK, f"{path} writable (permission check; nothing written)")]


def doctor_probes() -> list:
    """`sova doctor`'s probes for the API: the data-directory write test is replaced by a
    permission check. With `llm=False` the model row is a SKIP (bedrock) or a key-expiry
    read (anthropic): no model is called."""
    from sova.ops import doctor as d

    return [check_data_dir_ro if probe is d.check_data_dir else probe for probe in d.PROBES]


def doctor(settings: Settings, *, fresh: bool = False, runner=None) -> OpsDoctorOut:
    """The doctor's checks as data, kept for DOCTOR_TTL_S: the probes shell out to docker
    and read several tables, so one open Operations page must not run them per poll.
    `runner` is injectable for tests (it returns the list of checks)."""
    from sova.ops import doctor as d

    with _DOCTOR_LOCK:
        stored: OpsDoctorOut | None = _DOCTOR["out"]
        if not fresh and stored is not None and time.monotonic() - _DOCTOR["at"] < DOCTOR_TTL_S:
            return stored.model_copy(update={"cached": True})
        now = datetime.now(UTC)
        if runner is None:
            ctx = d.DoctorContext(settings=settings, llm=False, now=now)
            checks = d.run_doctor(ctx, doctor_probes())
        else:
            checks = runner()
        counts = {
            s: sum(1 for c in checks if c.status == s) for s in (d.OK, d.WARN, d.FAIL, d.SKIP)
        }
        out = OpsDoctorOut(
            checked_at=now,
            cached=False,
            ttl_seconds=DOCTOR_TTL_S,
            counts=counts,
            checks=[
                DoctorCheck(
                    name=_text(c.name, 80),
                    status=c.status if c.status in counts else d.FAIL,
                    detail=_text(c.detail),
                    hint=_text(c.hint),
                )
                for c in checks
            ],
            notes=[
                "no model is called from here: `sova doctor --llm` runs the model probe",
                "the data directory is checked by permission, not by writing a file",
            ],
        )
        _DOCTOR["at"], _DOCTOR["out"] = time.monotonic(), out
        return out


# ------------------------------------------------------------------------------ cost
RANGE_DAYS = {"today": 1, "7d": 7, "30d": 30}


def cost_report(
    session: Session,
    settings: Settings,
    range_key: str = "today",
    by: str = "agent",
    now: datetime | None = None,
) -> OpsCostOut:
    """`sova cost`, as data: priced usage since the start of the range (UTC days; `month`
    = since the first), grouped by agent, model, day or user."""
    from sova.intelligence.cost import SHARED_USER, day_start, month_start, spend

    now = now or datetime.now(UTC)
    if range_key == "month":
        since = month_start(now)
    else:
        since = day_start(now) - timedelta(days=RANGE_DAYS[range_key] - 1)
    until = now + timedelta(seconds=1)
    report = spend(session, since, until, by=by, settings=settings)
    labels: dict[str, str] = {}
    if by == "user":
        ids = []
        for row in report.rows:
            try:
                ids.append(uuid.UUID(row.key))
            except ValueError:
                continue
        if ids:
            labels = {
                str(i): name
                for i, name in session.execute(
                    select(User.id, User.display_name).where(User.id.in_(ids))
                )
            }
        labels[SHARED_USER] = "Shared engine (no user)"
    return OpsCostOut(
        range=range_key,  # type: ignore[arg-type]
        by=by,  # type: ignore[arg-type]
        since=since,
        until=now,
        total_usd=round(report.total_usd, 6),
        runs=report.runs,
        rows=[
            OpsCostRow(
                key=r.key,
                label=labels.get(r.key, r.key),
                runs=r.runs,
                input=r.input,
                output=r.output,
                cache_read=r.cache_read,
                cache_write=r.cache_write,
                cost_usd=round(r.cost_usd, 6),
            )
            for r in report.rows
        ],
        unknown_models=report.unknown_models,
    )


def budget(session: Session, p, settings: Settings, now: datetime | None = None) -> OpsBudgetOut:
    """Where spending stands against each limit the owner set: today against the daily
    guard, the month so far, research launches against their daily cap, and the owner's
    own chat against the monthly allowance."""
    from sova.api.v1 import research
    from sova.chat import metering
    from sova.intelligence.cost import day_start, month_start, spend, spend_today

    now = now or datetime.now(UTC)
    today = float(spend_today(session, now, settings=settings).total_usd)
    limit = float(settings.llm_daily_budget_usd or 0)
    month = spend(session, month_start(now), now + timedelta(seconds=1), settings=settings)
    if limit <= 0:
        state, used = "off", None
    else:
        used = round(100.0 * today / limit, 1)
        state = "over" if today >= limit else ("warn" if today >= 0.8 * limit else "ok")
    chat_spent, _ = metering.month_spend(session, p.actor.id, settings, now)
    return OpsBudgetOut(
        as_of=now,
        today_usd=round(today, 6),
        budget_usd=limit,
        hard_stop=bool(settings.llm_budget_hard_stop),
        used_pct=used,
        state=state,  # type: ignore[arg-type]
        resets_at=day_start(now) + timedelta(days=1),
        month_usd=round(float(month.total_usd), 6),
        month_since=month_start(now),
        research_today=research.launches_today(session, now),
        research_daily_cap=int(settings.research_owner_daily_cap),
        chat_month_usd=round(chat_spent, 6),
        chat_month_allowance_usd=metering.allowance(p, settings),
        hard_stop_effect=budget_effect(settings),
    )


# What a spent daily budget does, clause by clause from the code (2026-12-20):
# - `cost.budget_guard` is called by the worker's triage, themes, research-swarm,
#   decision-shadow and weekly-review jobs and by the strategies that ask a model: each
#   records a skipped run, or runs without its model step.
#   Embeddings (`embeddings.job`) are not guarded.
# - chat: `chat.loop.begin_turn` answers 429, and a reply in progress stops between model
#   calls (`_over_budget`).
# - research launches: `research.queue_swarm` answers 409 (dashboard, chat tool, MCP).
# - owner-run CLI commands call the model functions directly, without the guard, and
#   their spend counts (`budget_guard` docstring). `sova decision shadow` is the one
#   exception: `shadow_score` keeps its guard.
BUDGET_EFFECT_HARD = (
    "Once today's spend reaches the budget, the worker skips its model-calling jobs until "
    "midnight UTC (triage, themes, research swarms, the strategies that ask a model, the "
    "decision shadow and the weekly review; a strategy's code-only steps still run, and "
    "embeddings are not stopped), chat refuses new "
    "messages and stops a reply in progress at its next model call, research launches are "
    "refused, and commands run in a terminal are not stopped (except `sova decision "
    "shadow`) and their spend counts."
)
BUDGET_EFFECT_SOFT = (
    "The hard stop is off: once today's spend reaches the budget each model-calling worker "
    "job records one `llm.budget_exceeded` audit row a day and keeps running, and chat and "
    "research launches are not refused."
)
BUDGET_EFFECT_OFF = (
    "The daily budget guard is off (SOVA_LLM_DAILY_BUDGET_USD=0): nothing is skipped or "
    "refused because of spend."
)


def budget_effect(settings: Settings) -> str:
    if float(settings.llm_daily_budget_usd or 0) <= 0:
        return BUDGET_EFFECT_OFF
    return BUDGET_EFFECT_HARD if settings.llm_budget_hard_stop else BUDGET_EFFECT_SOFT


def agents(
    session: Session, settings: Settings, days: int = 30, include_all: bool = False
) -> OpsAgentsOut:
    """What `sova agents list` prints: per agent the DB override, the model it would call
    now and where that comes from, runs and priced spend over `days`."""
    from sova.intelligence.models import list_agents, provider_default_model

    found = list_agents(session, settings, days=days, include_all=include_all)
    return OpsAgentsOut(
        days=days,
        provider=str(settings.llm_provider),
        provider_default_model=provider_default_model(settings) or None,
        rows=[
            OpsAgentRow(
                key=r["key"],
                kind=str(r["kind"] or ""),
                default_model=r["default_model"],
                effective_model=r["effective_model"],
                source=str(r["source"] or ""),
                runs=int(r["runs"]),
                spend_usd=float(r["spend_usd"]),
                llm=bool(r["llm"]),
                exists=bool(r["exists"]),
            )
            for r in found
        ],
    )


# ---------------------------------------------------------------------- data quality
BARS_DAYS = 150
BARS_THRESHOLD = 0.35
COVERAGE_DAYS = 30
QUALITY_ROWS = 200


def bar_session_date(gap: dict[str, Any]):
    """The session a stored 1d bar belongs to. Vendors stamp a daily bar at midnight in
    the exchange's own zone (a US bar at 05:00 UTC, an NSE bar at 18:30 UTC of the day
    BEFORE), so the session date is the bar's `ts` read in the market's zone
    (`calendar.timezone_of`); the round-the-clock markets (crypto, forex) are stamped at
    00:00 UTC and read in UTC. A screen must print this, not the viewer-local date of
    `ts`."""
    from zoneinfo import ZoneInfo

    from sova.knowledge import calendar

    ts = gap["ts"]
    try:
        market = calendar.market_for(
            gap["symbol"], gap.get("asset_class") or "", gap.get("exchange") or ""
        )
        zone = calendar.timezone_of(market)
    except Exception:
        zone = None
    return ts.astimezone(ZoneInfo(zone) if zone else UTC).date()


def data_quality(
    session: Session, settings: Settings, now: datetime | None = None
) -> OpsDataQualityOut:
    """The data-quality reads the CLI already has, with the CLI's defaults: `sova
    bars-audit` (close-to-close jumps beyond 35 % in 150 days of stored 1d bars),
    `sova splits list`, the doctor's calendar coverage, `sova calls coverage` (30 days).
    Each part that fails is a note, not a 500: the others are still shown."""
    from sova.models import CorporateAction, Instrument
    from sova.ops import doctor as d

    now = now or datetime.now(UTC)
    notes: list[str] = []
    gaps: list[BarGap] = []
    splits: list[SplitApplied] = []
    coverage: list[CallCoverageRow] = []
    try:
        from sova.ingestion.marketdata.service import split_like_gaps

        found = split_like_gaps(session, days=BARS_DAYS, threshold=BARS_THRESHOLD)
        gaps = [
            BarGap(
                symbol=g["symbol"],
                ts=g["ts"],
                session_date=bar_session_date(g),
                prev_close=g["prev_close"],
                close=g["close"],
                change_pct=g["change_pct"],
            )
            for g in found[-QUALITY_ROWS:]
        ]
        if len(found) > QUALITY_ROWS:
            notes.append(f"bar gaps: the newest {QUALITY_ROWS} of {len(found)} are listed")
        if gaps:
            notes.append(
                "volatility indices and 3x ETFs can move this much for real; for a stock or "
                "ETF that split, re-pull: sova bars <symbol> --days 400"
            )
    except Exception as exc:
        session.rollback()
        notes.append(f"bars audit unavailable ({type(exc).__name__})")
    try:
        splits = [
            SplitApplied(
                symbol=symbol,
                ex_date=action.ex_date.isoformat(),
                ratio=format(action.ratio.normalize(), "f"),
                applied_at=action.applied_at,
            )
            for action, symbol in session.execute(
                select(CorporateAction, Instrument.symbol)
                .join(Instrument, Instrument.id == CorporateAction.instrument_id)
                .order_by(CorporateAction.ex_date.desc())
                .limit(QUALITY_ROWS)
            )
        ]
    except Exception as exc:
        session.rollback()
        notes.append(f"splits unavailable ({type(exc).__name__})")
    try:
        calendars = d.check_calendars(d.DoctorContext(settings=settings, now=now))
    except Exception as exc:
        calendars = [d.Check("calendar", d.FAIL, f"probe crashed: {type(exc).__name__}")]
    try:
        from sova.strategies import call_follower as cf

        coverage = [
            CallCoverageRow(
                agent=str(r.get("agent") or ""),
                symbol=str(r.get("symbol") or ""),
                direction=str(r.get("direction") or ""),
                n=int(r.get("n") or 0),
                target=r.get("target"),
                via=r.get("via"),
                reason=_text(wording.coverage(r.get("reason"))),
            )
            for r in cf.expression_coverage(session, days=COVERAGE_DAYS, now=now)[:QUALITY_ROWS]
        ]
    except Exception as exc:
        session.rollback()
        notes.append(f"call coverage unavailable ({type(exc).__name__})")
    return OpsDataQualityOut(
        as_of=now,
        bars_days=BARS_DAYS,
        bars_threshold_pct=BARS_THRESHOLD * 100,
        bar_gaps=gaps,
        splits=splits,
        calendars=[
            DoctorCheck(name=c.name, status=c.status, detail=_text(c.detail), hint=_text(c.hint))
            for c in calendars
        ],
        call_coverage_days=COVERAGE_DAYS,
        call_coverage=coverage,
        notes=notes,
    )


# ------------------------------------------------------------------------- audit log
ACTOR_KINDS = ("user", "agent", "system", "risk_engine")
AUDIT_JSON_MAX = 4000  # characters of one before / after / context value in a list
# One row asked for by its id (`id=`) is the detail view: its values come whole, up to a
# bound that is far above the largest stored value (about 26k characters on the live log).
AUDIT_JSON_ONE_MAX = 200_000


def _audit_cursor(ts: datetime, row_id: int) -> str:
    return f"{ts.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}~{int(row_id)}"


def _audit_at(cursor: str | None) -> tuple[datetime, int] | None:
    if not cursor:
        return None
    try:
        stamp, _, row_id = cursor.partition("~")
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC), int(row_id)
    except ValueError as exc:
        raise rows.BadCursor("cursor is not one this API issued") from exc


def _bounded(value: Any, limit: int = AUDIT_JSON_MAX) -> tuple[Any, bool]:
    """(a stored JSON value for the wire, whether it was cut). The columns are JSONB: an
    object as a rule, but a list, a string or a number is stored as readily, and is
    passed through. A value larger than `limit` characters is left out (None) and
    reported as cut: the caller names it in `AuditLogRow.truncated`. Nothing is put
    inside the value to say so, because a stored value could carry the same marker."""
    import json

    if value is None:
        return None, False
    if len(json.dumps(value, default=str)) > limit:
        return None, True
    return value, False


def flagged_events(session: Session, ids: list[str]) -> set[str]:
    """Of these event ids (as stored text), the ones triage flagged."""
    from sova.api.v1.news import flagged

    wanted = []
    for raw in ids:
        try:
            wanted.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return set()
    return {
        str(i)
        for i, attrs in session.execute(select(Event.id, Event.attrs).where(Event.id.in_(wanted)))
        if flagged(attrs)
    }


def flagged_objects(session: Session, objects: list[tuple[str | None, str | None]]) -> set:
    """Of these (object_type, object_id) pairs, the ones whose text is, or derives from,
    an event triage flagged as a possible prompt injection:

    - an `event` that is flagged itself;
    - a `prediction` with a flagged event among its evidence (`prediction_evidence`, read
      by its primary key);
    - a `proposal` or a `memory` whose own `evidence` list names a flagged event (the
      row is read by its primary key).

    Four small lookups by key for a page, whatever its size. Anything else (an order, a
    decision, an agent run) is not followed back: that is the audit chain's job."""
    from sova.models import Memory, PredictionEvidence, Proposal

    def ids_of(kind: str) -> dict[uuid.UUID, str]:
        out: dict[uuid.UUID, str] = {}
        for object_type, object_id in objects:
            if object_type == kind and object_id:
                try:
                    out[uuid.UUID(str(object_id))] = str(object_id)
                except ValueError:
                    continue
        return out

    behind: dict[tuple[str, str], set[str]] = {}  # object -> the event ids behind it
    for event_id in ids_of("event").values():
        behind[("event", event_id)] = {event_id}
    predictions = ids_of("prediction")
    if predictions:
        for prediction_id, event_id in session.execute(
            select(PredictionEvidence.prediction_id, PredictionEvidence.event_id).where(
                PredictionEvidence.prediction_id.in_(list(predictions))
            )
        ):
            behind.setdefault(("prediction", predictions[prediction_id]), set()).add(str(event_id))
    for kind, model in (("proposal", Proposal), ("memory", Memory)):
        wanted = ids_of(kind)
        if not wanted:
            continue
        for row_id, evidence in session.execute(
            select(model.id, model.evidence).where(model.id.in_(list(wanted)))
        ):
            for item in evidence or []:
                if isinstance(item, dict) and item.get("kind") == "event" and item.get("id"):
                    behind.setdefault((kind, wanted[row_id]), set()).add(str(item["id"]))
    marked = flagged_events(session, sorted({e for ids in behind.values() for e in ids}))
    return {key for key, ids in behind.items() if ids & marked}


def audit_rows(
    session: Session, entries: list[AuditLog], limit: int = AUDIT_JSON_MAX
) -> list[AuditLogRow]:
    marked = flagged_objects(session, [(e.object_type, e.object_id) for e in entries])
    out = []
    for e in entries:
        values, cut = {}, []
        for name in ("before", "after", "context"):
            values[name], was_cut = _bounded(getattr(e, name), limit)
            if was_cut:
                cut.append(name)
        out.append(
            AuditLogRow(
                id=e.id,
                ts=e.ts,
                actor_kind=e.actor_kind,
                actor_id=e.actor_id,
                action=e.action,
                object_type=e.object_type,
                object_id=e.object_id,
                before=values["before"],
                after=values["after"],
                context=_context(values["context"]),
                truncated=cut,
                needs_human_review=(e.object_type, e.object_id) in marked,
            )
        )
    return out


def _context(value: Any) -> dict[str, Any]:
    """`context` is an object by contract; anything else stored there is kept under
    `_value` instead of failing the row."""
    if isinstance(value, dict):
        return value
    return {} if value is None else {"_value": value}


def audit_log(
    session: Session,
    *,
    actor: str | None = None,
    action: str | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    row_id: int | None = None,
    cursor: str | None = None,
    limit: int | None = None,
) -> AuditLogPage:
    """The audit log, newest first, keyset-paged on (ts, id). `actor` is an actor kind
    (user, agent, system, risk_engine) or an exact actor id; `action` is exact, or a
    prefix when it ends with `*` (`user.*`); `row_id` is one pasted row id, returned with
    its `before` / `after` / `context` whole (a list row cuts a value over 4,000
    characters to a marker). An exact
    action is served by `ix_audit_log_action_ts` (migration 0018)."""
    n = rows.clamp(limit)
    stmt = select(AuditLog)
    if row_id is not None:
        stmt = stmt.where(AuditLog.id == int(row_id))
    if actor:
        actor = actor.strip()[:100]
        stmt = stmt.where(
            AuditLog.actor_kind == actor if actor in ACTOR_KINDS else AuditLog.actor_id == actor
        )
    if action:
        action = action.strip()[:100]
        if action.endswith("*"):
            prefix = action[:-1].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where(AuditLog.action.like(prefix + "%", escape="\\"))
        else:
            stmt = stmt.where(AuditLog.action == action)
    if object_type:
        stmt = stmt.where(AuditLog.object_type == object_type.strip()[:60])
    if object_id:
        stmt = stmt.where(AuditLog.object_id == object_id.strip()[:100])
    if since is not None:
        stmt = stmt.where(AuditLog.ts >= since)
    if until is not None:
        stmt = stmt.where(AuditLog.ts < until)
    at = _audit_at(cursor)
    if at is not None:
        stmt = stmt.where(tuple_(AuditLog.ts, AuditLog.id) < tuple_(*at))
    found = list(
        session.execute(
            stmt.order_by(AuditLog.ts.desc(), AuditLog.id.desc()).limit(n + 1)
        ).scalars()
    )
    page = found[:n]
    return AuditLogPage(
        # One row asked for by id is read whole (`AUDIT_JSON_ONE_MAX`).
        items=audit_rows(
            session, page, AUDIT_JSON_ONE_MAX if row_id is not None else AUDIT_JSON_MAX
        ),
        next_cursor=_audit_cursor(page[-1].ts, page[-1].id) if len(found) > n else None,
    )
