"""Agent registry helpers and the DB-backed message bus."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.models import Agent, AgentMessage, AgentRun

ORCHESTRATOR_KEY = "orchestrator"


def ensure_agent(
    session: Session, key: str, name: str, kind: str, config: dict | None = None
) -> Agent:
    agent = session.execute(select(Agent).where(Agent.key == key)).scalar_one_or_none()
    if agent is None:
        agent = Agent(key=key, name=name, kind=kind, config=config or {})
        session.add(agent)
        session.flush()
    return agent


def start_run(
    session: Session, agent: Agent, trigger: str, input: dict[str, Any], parent_run_id=None
) -> AgentRun:
    run = AgentRun(
        agent_id=agent.id,
        trigger=trigger,
        status="running",
        input=input,
        parent_run_id=parent_run_id,
        started_at=datetime.now(UTC),  # wall clock, not the transaction timestamp
    )
    session.add(run)
    session.flush()
    return run


def finish_run(
    run: AgentRun,
    output: dict[str, Any] | None = None,
    error: str | None = None,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
) -> None:
    run.finished_at = datetime.now(UTC)
    run.status = "failed" if error else "succeeded"
    run.output = output or {}
    run.error = error
    run.tokens_in = tokens_in
    run.tokens_out = tokens_out


def publish(
    session: Session,
    from_agent: Agent,
    topic: str,
    body: dict[str, Any],
    to_agent: Agent | None = None,
) -> AgentMessage:
    msg = AgentMessage(
        from_agent_id=from_agent.id,
        to_agent_id=to_agent.id if to_agent else None,
        topic=topic,
        body=body,
    )
    session.add(msg)
    return msg


def take_messages(
    session: Session, topic: str, limit: int = 50, *, prioritize: bool = False
) -> list[AgentMessage]:
    """Claim unprocessed messages for a topic (FOR UPDATE SKIP LOCKED) and mark them processed.

    FIFO by default. `prioritize=True` orders by `body.priority` (importance x market
    relevance, triage.swarm_priority), falling back to `body.importance` for messages
    queued before 2026-11-21 - highest first, oldest first within a tie - so a capped
    consumer spends its budget on the most consequential item queued, not the oldest one
    (lessons/0019: the FIFO consumer researched Nov 2 earnings transcripts on Nov 4 while
    the midterm sweep waited; lessons/0021: importance alone ties at 0.65)."""
    stmt = select(AgentMessage).where(
        AgentMessage.topic == topic, AgentMessage.processed_at.is_(None)
    )
    if prioritize:
        stmt = stmt.order_by(
            func.coalesce(
                AgentMessage.body["priority"].as_float(),
                AgentMessage.body["importance"].as_float(),
            )
            .desc()
            .nulls_last(),
            AgentMessage.created_at,
        )
    else:
        stmt = stmt.order_by(AgentMessage.created_at)
    rows = session.execute(stmt.limit(limit).with_for_update(skip_locked=True)).scalars().all()
    now = datetime.now(UTC)
    for row in rows:
        row.processed_at = now
    return rows


def expire_messages(session: Session, topic: str, max_age: timedelta) -> int:
    """Mark unclaimed messages older than `max_age` processed (body gets `expired_at`) so a
    slow consumer never works on stale items. Returns how many expired."""
    now = datetime.now(UTC)
    rows = (
        session.execute(
            select(AgentMessage)
            .where(
                AgentMessage.topic == topic,
                AgentMessage.processed_at.is_(None),
                AgentMessage.created_at < now - max_age,
            )
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.processed_at = now
        row.body = {**(row.body or {}), "expired_at": now.isoformat()}
    return len(rows)
