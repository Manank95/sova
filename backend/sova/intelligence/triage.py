"""Triage agent (cheap model tier): scores new events for importance and market
relevance, refines the rule-based event type, tags a horizon, and opens research
swarms by publishing `event.triaged` for anything above threshold.

Rule-based canonicalization (P1) stays as the fast pre-filter; triage is the
first LLM touch and runs in batches to keep cost low."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.ingestion.events.canonicalizer import TAXONOMY
from sova.intelligence.agents import ensure_agent, finish_run, publish, start_run
from sova.intelligence.llm_json import StructuredOutputError, call_structured
from sova.intelligence.skills import load_skills
from sova.models import Entity, Event, EventEntity
from sova.providers.base import LLMProvider

log = logging.getLogger(__name__)

TRIAGE_AGENT_KEY = "triage"
KNOWN_TYPES = {etype for etype, _ in TAXONOMY} | {"general.news"}
HORIZONS = ("hours", "days", "weeks", "months", "none")

FALLBACK_RUBRIC = """You are Sova's triage analyst. Score each event for a global macro/
equities/commodities/crypto trader who acts on hours-to-months horizons.
importance (0-1): 0.9+ war/major sanctions/central-bank surprise/systemic shock; 0.6-0.8
material sector or large-cap news, official data surprises; 0.3-0.5 routine corporate or
policy news; <0.3 human-interest, lifestyle, minor local. market_relevance (0-1): how
directly tradeable instruments are affected. Prefer the most specific event_type."""


class TriageItem(BaseModel):
    event_id: str
    importance: float = Field(ge=0, le=1)
    market_relevance: float = Field(ge=0, le=1)
    event_type: str
    horizon: Literal["hours", "days", "weeks", "months", "none"] = "none"
    affected_symbols: list[str] = Field(default_factory=list)
    affected_entities: list[str] = Field(default_factory=list)
    why: str = Field(max_length=300)
    injection_flag: bool = False


class TriageBatch(BaseModel):
    items: list[TriageItem]


@dataclass
class TriageReport:
    considered: int = 0
    triaged: int = 0
    swarms_opened: int = 0
    injections_flagged: int = 0
    tokens_in: int = 0  # uncached input
    tokens_out: int = 0
    cache_read: int = 0
    cache_write: int = 0
    model: str | None = None
    errors: list[str] = field(default_factory=list)

    @property
    def usage(self) -> dict[str, int]:
        """Same shape as StructuredResult.usage; priced by intelligence/cost.py."""
        return {
            "input": self.tokens_in,
            "output": self.tokens_out,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
        }


def _event_block(session: Session, ev: Event) -> str:
    names = (
        session.execute(
            select(Entity.name)
            .join(EventEntity, EventEntity.entity_id == Entity.id)
            .where(EventEntity.event_id == ev.id)
            .limit(8)
        )
        .scalars()
        .all()
    )
    return (
        f"- event_id: {ev.id}\n  rule_type: {ev.event_type}\n  title: {ev.title[:300]}\n"
        f"  summary: {(ev.summary or '')[:400]}\n  tags: {', '.join(ev.tags[:10])}\n"
        f"  sources: {ev.attrs.get('source_count', 1)}  entities: {', '.join(names)}"
    )


def triage_pending(
    session: Session,
    llm: LLMProvider,
    limit: int = 60,
    batch_size: int = 15,
    open_swarm_threshold: float = 0.6,
    commit_each_batch: bool = True,
    model: str | None = None,
) -> TriageReport:
    report = TriageReport()
    if model is None:
        from sova.intelligence.models import resolve_model

        model = resolve_model(session, TRIAGE_AGENT_KEY)
    events = (
        session.execute(
            select(Event)
            .where(Event.triaged_at.is_(None), ~Event.attrs.has_key("duplicate_of"))
            .order_by(Event.discovered_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    events = [e for e in events if not e.attrs.get("duplicate_of")]
    report.considered = len(events)
    if not events:
        return report

    agent = ensure_agent(session, TRIAGE_AGENT_KEY, "Triage analyst", "research")
    skills = load_skills(
        session, ["agent.triage", "seed.10-analyst-standards", "seed.01-sector-taxonomy"]
    )
    system = skills.as_system_prompt(
        FALLBACK_RUBRIC
        if "agent.triage" in skills.missing
        else "You are Sova's triage analyst. Follow the triage skill exactly."
    )
    # Same system prompt for every batch -> a cacheable prefix (call_structured flags
    # every block but the last; the values line is tiny, the skills block is the prefix).
    system = [
        system,
        f"Valid event_type values: {sorted(KNOWN_TYPES)}. Valid horizon values: {list(HORIZONS)}.",
    ]
    run = start_run(
        session, agent, "schedule", {"events": len(events), "skills": skills.version_ids}
    )
    now = datetime.now(UTC)

    try:
        for i in range(0, len(events), batch_size):
            chunk = events[i : i + batch_size]
            by_id = {str(e.id): e for e in chunk}
            user = "Score every event below. Return one item per event_id.\n\n" + "\n".join(
                _event_block(session, e) for e in chunk
            )
            try:
                result = call_structured(llm, TriageBatch, system, user, model=model)
            except StructuredOutputError as exc:
                report.errors.append(str(exc)[:300])
                continue
            report.tokens_in += result.tokens_in or 0
            report.tokens_out += result.tokens_out or 0
            report.cache_read += result.cache_read_tokens
            report.cache_write += result.cache_write_tokens
            report.model = report.model or result.model
            for item in result.data.items:
                ev = by_id.get(item.event_id)
                if ev is None:
                    continue
                attrs = dict(ev.attrs)
                if item.event_type in KNOWN_TYPES and item.event_type != ev.event_type:
                    attrs["rule_event_type"] = ev.event_type
                    ev.event_type = item.event_type
                attrs["triage"] = {
                    "importance": round(item.importance, 2),
                    "market_relevance": round(item.market_relevance, 2),
                    "horizon": item.horizon,
                    "why": item.why,
                    "affected_symbols": item.affected_symbols[:10],
                    "affected_entities": item.affected_entities[:10],
                    "model": result.model,
                }
                if item.injection_flag:
                    attrs["injection_flag"] = True
                    report.injections_flagged += 1
                ev.attrs = attrs
                ev.importance = Decimal(str(round(item.importance, 2)))
                ev.tags = sorted(set(ev.tags) | {f"horizon:{item.horizon}"})
                ev.triaged_at = now
                report.triaged += 1
                if item.importance >= open_swarm_threshold:
                    publish(
                        session,
                        agent,
                        "event.triaged",
                        {
                            "event_id": str(ev.id),
                            "importance": round(item.importance, 2),
                            "horizon": item.horizon,
                            "event_type": ev.event_type,
                            "needs_human_review": bool(item.injection_flag),
                        },
                    )
                    report.swarms_opened += 1
    except Exception as exc:  # provider/network failure: never leave a zombie 'running' run
        finish_run(
            run,
            output={
                "partial": report.triaged,
                "errors": report.errors[:5],
                "_usage": report.usage,  # what the failed run still cost
                "_model": report.model,
            },
            error=f"{type(exc).__name__}: {exc}"[:500],
        )
        session.flush()
        if commit_each_batch:
            # One 5-minute transaction over 150 events deadlocked against a concurrent
            # writer (embed's duplicate collapse also touches events.triaged_at). Commit
            # per batch so locks live ~30 s; the run row is committed with the batch.
            session.commit()
        raise
    finish_run(
        run,
        output={k: v for k, v in report.__dict__.items() if k != "errors"}
        | {"errors": report.errors[:5], "_usage": report.usage, "_model": report.model},
        tokens_in=report.tokens_in,
        tokens_out=report.tokens_out,
    )
    session.flush()
    return report
