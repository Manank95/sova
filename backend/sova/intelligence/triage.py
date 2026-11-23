"""Triage agent (cheap model tier): scores new events for importance and market
relevance, refines the rule-based event type, tags a horizon, and opens research
swarms by publishing `event.triaged` for anything above threshold.

Rule-based canonicalization (P1) stays as the fast pre-filter; triage is the
first LLM touch and runs in batches to keep cost low."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, func, select
from sqlalchemy.orm import Session

from sova.ingestion.events.canonicalizer import TAXONOMY
from sova.intelligence.agents import ensure_agent, finish_run, publish, start_run
from sova.intelligence.llm_json import (
    StructuredOutputError,
    call_structured,
    failed_call_usage,
    merge_usage_by_model,
    usage_totals,
)
from sova.intelligence.skills import load_skills
from sova.models import Claim, DecisionShadow, Document, Entity, Event, EventEntity
from sova.providers.base import LLMProvider, LLMRefusal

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
    # how the batch was chosen (lessons/0021): events carrying a pre-score, how many the
    # floor left out, and how many high-importance events failed the relevance gate
    prescored: int = 0
    below_floor: int = 0
    not_relevant: int = 0
    refused: int = 0  # events in batches the model declined to score
    historical_links: int = 0  # links_to edges added for the events this pass made important
    # per-model token usage (a run can straddle the Bedrock backup) and whether it did
    usage_by_model: dict = field(default_factory=dict)
    backup_used: bool = False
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


def _record_failed_call(report: TriageReport, exc: BaseException) -> None:
    """Add what a failed batch call still cost (the tokens the provider reported for the
    answered attempts) to the pass totals and the per-model ledger. Before B61 an
    unparseable batch (two billed attempts) left no tokens at all, and a refusal only
    reached `usage_by_model`, so `_usage` and the run's tokens_in/out under-reported."""
    by_model = failed_call_usage(exc)
    if not by_model:
        return
    merge_usage_by_model(report.usage_by_model, by_model)
    totals = usage_totals(by_model)
    report.tokens_in += totals["input"]
    report.tokens_out += totals["output"]
    report.cache_read += totals["cache_read"]
    report.cache_write += totals["cache_write"]
    report.model = report.model or getattr(exc, "model", None) or next(iter(by_model))
    report.backup_used = report.backup_used or bool(getattr(exc, "backup_used", False))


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


def swarm_priority(importance: float, market_relevance: float, source_count: int = 1) -> float:
    """Queue priority for the research swarm: consequence x tradability, nudged up by
    corroboration (5 % per extra outlet, at most 20 %). Importance alone bunches at
    0.60-0.70, which made the queue order arbitrary: on 2026-11-12 the Nvidia CEO
    resignation (0.65, relevance 0.85-0.9) lost its slot to a 0.65 item with relevance
    0.35 (lessons/0021)."""
    extra = min(max(int(source_count or 1) - 1, 0), 4)
    return round(float(importance) * float(market_relevance) * (1 + 0.05 * extra), 3)


def source_boost(outlets: int | None, step: float, cap: int) -> float:
    """Triage-rank multiplier for a story several outlets reported:
    1 + `step` per outlet beyond the first, counted up to `cap` extra outlets - so it
    is 1.0 for a single outlet and saturates at 1 + step x cap (defaults 0.10 and 4:
    x1.1 for two outlets, x1.4 from five on). `step` <= 0 or `cap` <= 0 turns it off."""
    if step <= 0 or cap <= 0:
        return 1.0
    try:
        extra = int(outlets or 1) - 1
    except (TypeError, ValueError):
        extra = 0
    return 1.0 + float(step) * min(max(extra, 0), int(cap))


def _outlet_count_sql():
    """Distinct outlets behind an event, as a correlated scalar subquery: the URL hosts
    (lower-cased, without `www.`) of the documents its claims cite; a document without a
    URL counts as its feed. A near-duplicate collapse re-points the duplicate's claims
    to the canonical event, so the copies' outlets are counted on the event that
    competes for the slot.

    Not `attrs.source_count`: that counts documents, and one feed repeating a title
    inflates it - on 2026-11-23 the 19 untriaged events with source_count >= 5 (exchange
    filings titled "TATA STEEL Ltd (...)", a law firm's "SHAREHOLDER ALERT" releases) had
    one outlet each."""
    host = func.nullif(
        func.lower(
            func.regexp_replace(
                func.substring(Document.url, "^[a-zA-Z]+://([^/:?#]+)"), r"^www\.", ""
            )
        ),
        "",
    )
    outlet = func.coalesce(host, cast(Document.source_id, Text))
    return (
        select(func.count(func.distinct(outlet)))
        .select_from(Claim)
        .join(Document, Document.id == Claim.document_id)
        .where(Claim.event_id == Event.id)
        .correlate(Event)
        .scalar_subquery()
    )


def _source_boost_sql(step: float, cap: int):
    """`source_boost(outlets)` as a SQL expression (an event without documents counts as
    one outlet)."""
    extra = func.greatest(func.coalesce(_outlet_count_sql(), 1) - 1, 0)
    return 1.0 + float(step) * func.least(extra, int(cap))


def outlet_counts(session: Session, event_ids: list) -> dict[str, int]:
    """{event id: distinct outlets} for the given events (the rank input, for reports)."""
    if not event_ids:
        return {}
    rows = session.execute(
        select(Event.id, func.coalesce(_outlet_count_sql(), 0)).where(Event.id.in_(event_ids))
    ).all()
    return {str(i): max(int(n or 0), 1) for i, n in rows}


def select_untriaged(
    session: Session,
    limit: int,
    *,
    window_h: float | None = None,
    min_prescore: float = 0.0,
    now: datetime | None = None,
    source_boost_step: float | None = None,
    source_boost_cap: int | None = None,
) -> tuple[list[Event], dict[str, float], int]:
    """The events one triage pass scores: untriaged, not collapsed duplicates, highest
    decision-model pre-score first (`decision_shadow`: importance x market-relevance
    probability, written by the `prescore` step), newest first within a tie and for
    events without a pre-score - so with no pre-scores at all this is the old
    newest-first order. `window_h` limits the
    pool to recently discovered events (a stale high score must not outrank today's
    news); events pre-scored below `min_prescore` are left out and counted.

    Why (lessons/0021): ingestion is 2,000-4,300 events a day and a pass scores 150, so
    newest-first triaged ~15 % chosen by arrival time; GDELT and EDGAR took 59 % of the
    calls for 7 of 159 high-importance events. On 8,583 paired events the pre-score's
    top 25 % held 179 of the 184 events triage scored >= 0.6, and none of the 4,872
    events pre-scored under 0.1 was one.

    Source count (ledger B61): a near-duplicate collapse keeps the older copy, and that
    canonical event competed for a slot on its own pre-score only - how many outlets
    reported the story was not a ranking input. Scored events are now ordered by
    pre-score x `source_boost(distinct outlets)` (`SOVA_TRIAGE_SOURCE_BOOST` per extra
    outlet, at most `SOVA_TRIAGE_SOURCE_BOOST_CAP` extra outlets; None = the settings;
    outlets as in `_outlet_count_sql`). The boost only reorders: the `min_prescore` floor
    is tested on the raw pre-score, so a pile of copies cannot lift a story the decision
    model put under the floor, and the returned / stored pre-score is the raw one."""
    if source_boost_step is None or source_boost_cap is None:
        from sova.config import get_settings

        settings = get_settings()
        if source_boost_step is None:
            source_boost_step = settings.triage_source_boost
        if source_boost_cap is None:
            source_boost_cap = settings.triage_source_boost_cap
    # importance x P(market relevant): by importance alone GDELT's coded conflict rows
    # ("Russia fought Ukraine") took 58 of 150 slots on 2026-11-21; the product put the
    # top 10 % of 8,583 paired events on 158 of triage's 184 high-importance events
    # (importance alone: 127) and left 23 GDELT rows in the 150.
    score = (
        select(
            func.max(
                DecisionShadow.importance_score
                * func.coalesce(DecisionShadow.is_market_relevant, 1)
            )
        )
        .where(DecisionShadow.event_id == Event.id)
        .correlate(Event)
        .scalar_subquery()
    )
    rank = (
        score * _source_boost_sql(source_boost_step, source_boost_cap)
        if source_boost_step > 0 and source_boost_cap > 0
        else score
    )
    where = [Event.triaged_at.is_(None), ~Event.attrs.has_key("duplicate_of")]
    if window_h is not None and window_h > 0:
        where.append(
            Event.discovered_at >= (now or datetime.now(UTC)) - timedelta(hours=float(window_h))
        )
    below = 0
    if min_prescore > 0:
        below = int(
            session.execute(
                select(func.count(Event.id)).where(*where, score < min_prescore)
            ).scalar_one()
        )
    # Events nobody pre-scored (the step was skipped, capped, or the provider was down)
    # must not queue behind every scored event: they get slots in proportion to their
    # share of the pool, newest first. All scored -> pure ranking; none scored -> the old
    # newest-first order.
    n_scored = int(
        session.execute(
            select(func.count(Event.id)).where(*where, score >= min_prescore)
        ).scalar_one()
    )
    n_unscored = int(
        session.execute(select(func.count(Event.id)).where(*where, score.is_(None))).scalar_one()
    )
    pool = n_scored + n_unscored
    unscored_slots = 0 if pool == 0 else min(n_unscored, round(limit * n_unscored / pool))
    scored_slots = min(n_scored, limit - unscored_slots)
    unscored_slots = min(n_unscored, limit - scored_slots)  # hand back what scored cannot fill
    rows = []
    if scored_slots:
        rows += session.execute(
            select(Event, score.label("prescore"))
            .where(*where, score >= min_prescore)
            .order_by(rank.desc(), Event.discovered_at.desc())
            .limit(scored_slots)
        ).all()
    if unscored_slots:
        rows += session.execute(
            select(Event, score.label("prescore"))
            .where(*where, score.is_(None))
            .order_by(Event.discovered_at.desc())
            .limit(unscored_slots)
        ).all()
    events = [e for e, _ in rows if not e.attrs.get("duplicate_of")]
    scores = {str(e.id): float(sc) for e, sc in rows if sc is not None}
    return events, scores, below


def triage_pending(
    session: Session,
    llm: LLMProvider,
    limit: int = 60,
    batch_size: int = 15,
    open_swarm_threshold: float = 0.6,
    commit_each_batch: bool = True,
    model: str | None = None,
    *,
    window_h: float | None = None,
    min_prescore: float = 0.0,
    swarm_min_relevance: float = 0.5,
    now: datetime | None = None,
    link_history: bool = True,
) -> TriageReport:
    report = TriageReport()
    if model is None:
        from sova.intelligence.models import resolve_model

        model = resolve_model(session, TRIAGE_AGENT_KEY)
    events, prescores, report.below_floor = select_untriaged(
        session, limit, window_h=window_h, min_prescore=min_prescore, now=now
    )
    report.prescored = len(prescores)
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
    now = now or datetime.now(UTC)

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
                _record_failed_call(report, exc)  # both attempts were answered and billed
                report.errors.append(str(exc)[:300])
                continue
            except LLMRefusal as exc:
                # A declined batch must not abort the pass, and must not be picked again
                # next pass with the same rank: mark its events triaged, unscored, with
                # the reason, and keep what the refused call cost.
                _record_failed_call(report, exc)
                report.errors.append(f"refusal: {exc}"[:300])
                for ev in chunk:
                    ev.attrs = {**ev.attrs, "triage_refused": str(exc)[:200]}
                    ev.triaged_at = now
                report.refused += len(chunk)
                if commit_each_batch:
                    session.flush()
                    session.commit()
                continue
            report.tokens_in += result.tokens_in or 0
            report.tokens_out += result.tokens_out or 0
            report.cache_read += result.cache_read_tokens
            report.cache_write += result.cache_write_tokens
            report.model = report.model or result.model
            merge_usage_by_model(report.usage_by_model, result.usage_by_model)
            report.backup_used = report.backup_used or bool(result.backup_used)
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
                if str(ev.id) in prescores:
                    attrs["triage"]["prescore"] = round(prescores[str(ev.id)], 4)
                    ev.attrs = attrs
                # Skill rule 1: a swarm needs importance AND a tradable path. An event
                # flagged for injection still opens one, marked for human review.
                relevant = item.market_relevance >= swarm_min_relevance or item.injection_flag
                if item.importance >= open_swarm_threshold and not relevant:
                    report.not_relevant += 1
                if item.importance >= open_swarm_threshold and relevant:
                    publish(
                        session,
                        agent,
                        "event.triaged",
                        {
                            "event_id": str(ev.id),
                            "importance": round(item.importance, 2),
                            "market_relevance": round(item.market_relevance, 2),
                            "priority": swarm_priority(
                                item.importance,
                                item.market_relevance,
                                int(ev.attrs.get("source_count", 1) or 1),
                            ),
                            "horizon": item.horizon,
                            "event_type": ev.event_type,
                            "needs_human_review": bool(item.injection_flag),
                        },
                    )
                    report.swarms_opened += 1
            if commit_each_batch:
                # Commit per batch (lessons/0013 said so; until 2026-11-21 only the failure
                # path did): locks on the 15 events live for one model call, not the pass.
                session.flush()
                session.commit()
    except Exception as exc:  # provider/network failure: never leave a zombie 'running' run
        _record_failed_call(report, exc)  # attempts answered before the outage
        finish_run(
            run,
            output={
                "partial": report.triaged,
                "errors": report.errors[:5],
                "_usage": report.usage,  # what the failed run still cost
                "_usage_by_model": report.usage_by_model,
                "backup_used": report.backup_used,
                "_model": report.model,
            },
            error=f"{type(exc).__name__}: {exc}"[:500],
            tokens_in=report.tokens_in,
            tokens_out=report.tokens_out,
        )
        session.flush()
        if commit_each_batch:
            # One 5-minute transaction over 150 events deadlocked against a concurrent
            # writer (embed's duplicate collapse also touches events.triaged_at). Commit
            # per batch so locks live ~30 s; the run row is committed with the batch.
            session.commit()
        raise
    if link_history and report.triaged:
        # Historical links need the importance this pass just wrote; at embed time (the
        # step before) it was NULL, so no event was ever linked there (ledger B61).
        from sova.intelligence.embeddings import link_triaged_history

        try:
            with session.begin_nested():
                report.historical_links = link_triaged_history(session, now=now)
        except Exception as exc:  # noqa: BLE001 - links are context; the pass stands
            log.warning("historical linking after triage failed: %s", exc)
            report.errors.append(f"history links: {type(exc).__name__}: {exc}"[:300])
    finish_run(
        run,
        output={k: v for k, v in report.__dict__.items() if k != "errors"}
        | {
            "errors": report.errors[:5],
            "_usage": report.usage,
            "_model": report.model,
            "_usage_by_model": report.usage_by_model,
        },
        tokens_in=report.tokens_in,
        tokens_out=report.tokens_out,
    )
    session.flush()
    return report
