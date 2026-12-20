"""`review.weekly`: the weekly self-improvement review (sova/intelligence/review.py).

Saturday 06:00 UTC by default (`SOVA_CRON_REVIEW_WEEKLY`; crontab numbering, 6 =
Saturday). One model call per ISO week (a second scheduled fire in the same week, e.g.
after a worker restart, makes none; the owner's `sova review weekly` is not limited),
budget-guarded like every LLM job (`budget_guard` runs inside
`run_weekly_review`); a budget stop is recorded as `{"skipped": ...}`, not a failure. A
model failure raises `JobFailed` with the output, so the run is `failed` and priced.

Registering the job changes nothing in a worker that is already running: the compose
worker runs the code baked into its image (`build: ./backend`), so the job exists only
in a worker rebuilt from this code (`make worker-up` after a build).
"""

from __future__ import annotations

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


def register_review_jobs(scheduler: SchedulerPort, settings: Settings | None = None) -> None:
    s = settings or get_settings()
    scheduler.add_cron_job("review.weekly", s.cron_review_weekly, job_review_weekly)
