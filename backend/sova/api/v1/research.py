"""Research the owner asks for (P5 plan §8, the launch tier): `POST /research/runs`,
the `launch_research` tool, and `GET /research/runs/{id}`.

A launch only QUEUES. It publishes one `event.triaged` message on the DB bus, the way
triage does, marked as owner-requested; the worker's swarm consumer picks it up in its
next intelligence pass, inside the daily budget (`budget_guard`) and the per-pass cap
(`swarm_max_per_run`). Nothing here imports the scheduler or runs a model.

What an owner request changes, and what it does not:
- It goes to the front of the queue (`OWNER_PRIORITY` above any triage priority).
- It skips triage's bars (importance, market relevance): the owner asked.
- It does NOT skip the consumer's own rules. A message older than `swarm_max_age_h`
  expires, and an event that repeats a storyline researched in the last
  `swarm_storyline_window_h` hours is consumed without a swarm. `run_status` reports
  either as `skipped` with the reason, so the request never fails silently.

Macro-event runs are not here. `run_macro_event` runs only synchronously from the CLI
and the worker has no consumer for it; queueing one would mean a new scheduled consumer
with its own budget and caps, which is a worker change, not an API one.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from sova.api.v1 import news
from sova.api.v1.access import Principal
from sova.api.v1.schemas import MutationResult, ResearchRunOut
from sova.config import Settings
from sova.models import Agent, AgentMessage, AgentRun, AuditLog, Event
from sova.services import audit

TOPIC = "event.triaged"
QUEUED_ACTION = "research.queued"
OWNER_PRIORITY = 2.0  # triage priorities stay below about 1.3
REQUESTER_KEY = "owner.request"
# One owner launch at a time, in every process: the cap and the "already waiting" check
# below read what earlier launches committed, so two launches must not read together.
LAUNCH_LOCK = "research.owner_launch"


def _event(session: Session, raw_id: str) -> Event:
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="event id must be a UUID") from exc
    event = session.get(Event, ident)
    if event is None:
        raise HTTPException(status_code=404, detail="no such event")
    return event


def launches_today(session: Session, now: datetime | None = None) -> int:
    """Owner-requested launches queued since midnight UTC, whoever asked and through
    which door: counted from the audit rows, which nothing can delete."""
    now = now or datetime.now(UTC)
    start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(
        session.execute(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.action == QUEUED_ACTION, AuditLog.ts >= start)
        ).scalar_one()
    )


def queue_swarm(
    session: Session,
    p: Principal,
    settings: Settings,
    event_id: str,
    reason: str,
    *,
    via: str = "api",
    now: datetime | None = None,
) -> MutationResult:
    """Queue one research swarm on a stored event for the worker. Admin only. Refused
    (409) when an owner request for the event is already waiting in the queue, or when
    today's LLM spend has reached the daily budget and the budget is a hard stop (the
    worker would skip it); refused (429, `research_daily_cap: ...`) when
    `SOVA_RESEARCH_OWNER_DAILY_CAP` owner-requested launches were already queued today
    (UTC). The cap is here, in the one function every door calls (REST, chat, MCP), so no
    door can go round it, and the whole function runs under one advisory lock held to the
    end of the caller's transaction, so two launches at once cannot both pass it.

    An event triage has already queued (a waiting message that is not the owner's) is not
    refused: that message is raised in place - owner priority, marked owner-requested,
    its age restarted - so the owner's request is the same queue entry, counts against
    the cap, has one audit row and is found by `run_status` under the message's id."""
    from sova.intelligence.agents import ensure_agent, publish
    from sova.intelligence.cost import spend_today
    from sova.intelligence.triage import swarm_priority

    if not p.is_admin or p.viewing_as:
        raise HTTPException(status_code=403, detail="admin only")
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": LAUNCH_LOCK})
    now = now or datetime.now(UTC)
    event = _event(session, event_id)
    queued = list(
        session.execute(
            select(AgentMessage)
            .where(
                AgentMessage.topic == TOPIC,
                AgentMessage.processed_at.is_(None),
                AgentMessage.body["event_id"].astext == str(event.id),
            )
            .order_by(AgentMessage.created_at)
        ).scalars()
    )
    mine = next((m for m in queued if (m.body or {}).get("owner_requested")), None)
    if mine is not None:
        raise HTTPException(
            status_code=409,
            detail=f"this event is already waiting for a research slot (run {mine.id})",
        )
    waiting = None
    if queued:
        # Triage queued it. Take the row, unless the worker's consumer holds it: then the
        # swarm is starting now and there is nothing left to raise.
        waiting = session.execute(
            select(AgentMessage)
            .where(AgentMessage.id == queued[0].id, AgentMessage.processed_at.is_(None))
            .with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if waiting is None:
            raise HTTPException(
                status_code=409,
                detail="the worker is starting research on this event right now "
                f"(run {queued[0].id})",
            )
    cap = int(settings.research_owner_daily_cap)
    used = launches_today(session, now)
    if used >= cap:
        raise HTTPException(
            status_code=429,
            detail=f"research_daily_cap: {used} of {cap} owner-requested research launches "
            "used today (UTC); the next one is possible after midnight UTC",
        )
    budget = float(settings.llm_daily_budget_usd or 0)
    if budget > 0 and settings.llm_budget_hard_stop:
        spent = float(spend_today(session, now, settings=settings).total_usd)
        if spent >= budget:
            raise HTTPException(
                status_code=409,
                detail=f"today's LLM spend (${spent:.2f}) has reached the daily budget "
                f"(${budget:.2f}); the worker would skip this until tomorrow (UTC)",
            )
    triage = (event.attrs or {}).get("triage") or {}
    importance = float(event.importance or 0)
    relevance = float(triage.get("market_relevance") or 0)
    base = swarm_priority(
        importance, relevance, int((event.attrs or {}).get("source_count", 1) or 1)
    )
    asked = {
        "priority": round(OWNER_PRIORITY + base, 4),
        "owner_requested": True,
        "requested_by": p.actor.id,
        "requested_via": via,
        "reason": reason.strip()[:500],
    }
    raised_from = None
    if waiting is not None:
        # Triage's own message for this event: make it the owner's instead of a second
        # one. A new dict, so the JSONB column is written; the age restarts so it does not
        # expire as old news minutes after the owner asked.
        message = waiting
        raised_from = (message.body or {}).get("priority")
        message.body = {**(message.body or {}), **asked}
        message.created_at = now
    else:
        requester = ensure_agent(session, REQUESTER_KEY, "Owner research requests", "orchestrator")
        message = publish(
            session,
            requester,
            TOPIC,
            {
                "event_id": str(event.id),
                "importance": round(importance, 2),
                "market_relevance": round(relevance, 2),
                "horizon": triage.get("horizon"),
                "event_type": event.event_type,
                "needs_human_review": news.flagged(event.attrs),
                **asked,
            },
        )
    session.flush()
    entry = audit.record(
        session,
        "user",
        QUEUED_ACTION,
        actor_id=p.actor.id,
        object_type="research_run",
        object_id=str(message.id),
        before={"priority": raised_from} if waiting is not None else None,
        after={
            "kind": "swarm",
            "event_id": str(event.id),
            "priority": message.body["priority"],
            "raised_in_place": waiting is not None,
        },
        context={"via": via, "reason": reason.strip()[:500]},
    )
    session.flush()
    return MutationResult(
        audit_id=entry.id,
        detail=str(message.id),
        after={"run_id": str(message.id), "kind": "swarm", "state": "queued"},
    )


def _swarm_run(session: Session, message: AgentMessage) -> AgentRun | None:
    """The orchestrator run the consumer started for this message, if it did."""
    if message.processed_at is None:
        return None
    return (
        session.execute(
            select(AgentRun)
            .join(Agent, Agent.id == AgentRun.agent_id)
            .where(
                Agent.key == "orchestrator",
                AgentRun.started_at >= message.created_at,
                AgentRun.input["event_id"].astext == str(message.body.get("event_id")),
                AgentRun.input["swarm"].astext == "research",
            )
            .order_by(AgentRun.started_at)
            .limit(1)
        )
        .scalars()
        .first()
    )


def run_status(session: Session, p: Principal, settings: Settings, raw_id: str) -> ResearchRunOut:
    """Where an owner-requested research run stands. Admin only."""
    if not p.is_admin:
        raise HTTPException(status_code=403, detail="admin only")
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="run id must be a UUID") from exc
    message = session.get(AgentMessage, ident)
    body: dict[str, Any] = (message.body or {}) if message is not None else {}
    if message is None or message.topic != TOPIC or not body.get("owner_requested"):
        raise HTTPException(status_code=404, detail="no such research run")
    event = _event(session, str(body.get("event_id")))
    note = news.swarm_note(event, True, message, settings)
    run = _swarm_run(session, message) if note.state == "opened" else None
    registered = (run.output or {}).get("registered") if run is not None else None
    return ResearchRunOut(
        id=str(message.id),
        kind="swarm",
        state=note.state if note.state in ("queued", "opened", "skipped") else "queued",
        detail=note.reason,
        event_id=str(event.id),
        event_title=event.title,
        needs_human_review=news.flagged(event.attrs),
        priority=note.priority,
        requested_by=body.get("requested_by"),
        requested_via=body.get("requested_via"),
        queued_at=message.created_at,
        claimed_at=message.processed_at,
        swarm_run_id=str(run.id) if run is not None else None,
        swarm_status=run.status if run is not None else None,
        predictions=[str(x) for x in registered or []],
    )
