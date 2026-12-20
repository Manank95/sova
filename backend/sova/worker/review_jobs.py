"""`review.weekly`: the weekly self-improvement review (sova/intelligence/review.py).

Saturday 06:00 UTC by default (`SOVA_CRON_REVIEW_WEEKLY`; crontab numbering, 6 =
Saturday). One model call per ISO week (a second scheduled fire in the same week, e.g.
after a worker restart, makes none; the owner's `sova review weekly` is not limited),
budget-guarded like every LLM job (`budget_guard` runs inside
`run_weekly_review`); a budget stop is recorded as `{"skipped": ...}`, not a failure. A
model failure raises `JobFailed` with the output, so the run is `failed` and priced.

A weekly job that fires once has one chance: a worker that is down at 06:00, or the
owner's `sova review weekly` holding the review's lock at that minute, would lose the week
(the scheduler runs a fire it missed by more than a second not at all). So a second job,
`review.weekly.retry`, fires every hour for the rest of that day and runs the review only
when it is still owed (`retry_due`): no scheduled run of it started today, or the last one
found the lock taken. Otherwise it returns without a run row. The one-model-call-per-ISO-
week rule is unchanged (`run_weekly_review(scheduled=True)` checks it under the lock).

Registering the job changes nothing in a worker that is already running: the compose
worker runs the code baked into its image (`build: ./backend`), so the job exists only
in a worker rebuilt from this code (`make worker-up` after a build).
"""

from __future__ import annotations

from datetime import UTC, datetime

from sova.config import Settings, get_settings
from sova.providers.base import SchedulerPort
from sova.worker.jobs import JobFailed, _record_run


def job_review_weekly() -> None:
    from sova.db import session_scope
    from sova.intelligence import review
    from sova.intelligence.agents import ensure_agent
    from sova.models import AgentRun
    from sova.providers.llm import get_llm_provider

    # The reviewer is a research agent; `_record_run` would create it as an ingest one.
    with session_scope() as session:
        ensure_agent(session, review.AGENT_KEY, review.AGENT_NAME, "research")

    def run(session):
        from sqlalchemy import select

        from sova.models import Agent

        settings = get_settings()
        # `_record_run` flushed this job's own run row in this session: the proposals it
        # writes name that run (`created_by_id`), so Review can show which run drafted what.
        current = session.execute(
            select(AgentRun)
            .join(Agent, Agent.id == AgentRun.agent_id)
            .where(Agent.key == review.AGENT_KEY, AgentRun.status == "running")
            .order_by(AgentRun.started_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        out = review.run_weekly_review(
            session, get_llm_provider(settings), run=current, settings=settings, scheduled=True
        )
        if out.get("error"):
            raise JobFailed(f"weekly review model call failed: {out['error']}", out)
        return out

    _record_run(review.AGENT_KEY, review.AGENT_NAME, run)


LOCK_TAKEN = "another weekly review is running"  # `run_weekly_review`'s skip text


def retry_due(session, now: datetime | None = None) -> bool:
    """Whether today's scheduled review is still owed: no scheduled run of the reviewer
    started today (the worker was down when it fired), or the latest one was skipped
    because another review held the lock. A run that made its call, failed, or was stopped
    by the budget or the week rule is not tried again today."""
    from sqlalchemy import select

    from sova.intelligence import review
    from sova.models import Agent, AgentRun

    now = now or datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    last = session.execute(
        select(AgentRun)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            Agent.key == review.AGENT_KEY,
            AgentRun.trigger == "schedule",
            AgentRun.started_at >= midnight,
        )
        .order_by(AgentRun.started_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if last is None:
        return True
    if last.status == "running":
        return False
    out = last.output if isinstance(last.output, dict) else {}
    return LOCK_TAKEN in str(out.get("skipped") or "")


def job_review_weekly_retry() -> None:
    from sova.db import session_scope

    with session_scope() as session:
        due = retry_due(session)
    if due:
        job_review_weekly()


def retry_cron(cron: str) -> str | None:
    """Hourly for the rest of the day `cron` fires on, or None when `cron` is not a plain
    "minute hour * * weekday" (then there is no retry; the job itself is unchanged)."""
    fields = (cron or "").split()
    if len(fields) != 5 or not (fields[0].isdigit() and fields[1].isdigit()):
        return None
    minute, hour = int(fields[0]), int(fields[1])
    if fields[2] != "*" or fields[3] != "*" or hour >= 23 or minute > 59:
        return None
    return f"{minute} {hour + 1}-23 * * {fields[4]}"


def register_review_jobs(scheduler: SchedulerPort, settings: Settings | None = None) -> None:
    s = settings or get_settings()
    scheduler.add_cron_job("review.weekly", s.cron_review_weekly, job_review_weekly)
    retry = retry_cron(s.cron_review_weekly)
    if retry:
        scheduler.add_cron_job("review.weekly.retry", retry, job_review_weekly_retry)
