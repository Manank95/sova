"""Agent registry helpers and the DB-backed message bus."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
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


def take_messages(session: Session, topic: str, limit: int = 50) -> list[AgentMessage]:
    """Claim unprocessed messages for a topic (FOR UPDATE SKIP LOCKED) and mark them processed."""
    rows = (
        session.execute(
            select(AgentMessage)
            .where(AgentMessage.topic == topic, AgentMessage.processed_at.is_(None))
            .order_by(AgentMessage.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for row in rows:
        row.processed_at = now
    return rows
