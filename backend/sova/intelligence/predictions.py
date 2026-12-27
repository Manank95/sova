"""Prediction registration: the one write path for pre-registered, scoreable claims.

Validation happens here; immutability is enforced by the DB trigger (ADR-0003).
Every registration also writes the evidence links, a `derived_from` graph edge
per evidence event (provenance INFERRED), an audit entry, and a
`prediction.registered` bus message that strategy operators subscribe to."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.intelligence.agents import ORCHESTRATOR_KEY, ensure_agent, publish
from sova.models import (
    Agent,
    Edge,
    Entity,
    Event,
    Instrument,
    Prediction,
    PredictionEvidence,
    Strategy,
)
from sova.models.markets import researchable
from sova.services import audit

DIRECTIONS = {"up", "down", "neutral", "volatile"}


class PredictionValidationError(ValueError):
    pass


@dataclass
class PredictionSpec:
    claim: str
    direction: str
    confidence: float
    horizon_end: datetime
    horizon_start: datetime | None = None
    instrument_symbol: str | None = None
    entity_id: Any | None = None
    market: str | None = None
    magnitude_min_pct: float | None = None
    magnitude_max_pct: float | None = None
    rationale: str | None = None
    falsifier: str | None = None
    evidence_event_ids: list[Any] = field(default_factory=list)
    agent_key: str | None = None
    strategy_key: str | None = None
    skill_version_id: Any | None = None
    mode: str = "live"
    as_of: datetime | None = None
    attrs: dict[str, Any] = field(default_factory=dict)


def _utc(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)


def _validate(session: Session, spec: PredictionSpec) -> tuple[Instrument | None, list[Event]]:
    spec.horizon_end = _utc(spec.horizon_end)
    spec.horizon_start = _utc(spec.horizon_start)
    spec.as_of = _utc(spec.as_of)
    if spec.direction not in DIRECTIONS:
        raise PredictionValidationError(f"direction must be one of {sorted(DIRECTIONS)}")
    if not (0.0 <= spec.confidence <= 1.0):
        raise PredictionValidationError("confidence must be within [0, 1]")
    if not spec.claim or len(spec.claim.strip()) < 10:
        raise PredictionValidationError("claim must be a specific statement (>= 10 chars)")
    if spec.mode not in ("live", "retrodiction"):
        raise PredictionValidationError("mode must be 'live' or 'retrodiction'")
    if spec.mode == "retrodiction" and spec.as_of is None:
        raise PredictionValidationError("retrodiction predictions need as_of")
    now = spec.as_of or datetime.now(UTC)
    if spec.horizon_end <= now:
        raise PredictionValidationError("horizon_end must be in the future relative to as_of/now")
    if spec.horizon_start and spec.horizon_start >= spec.horizon_end:
        raise PredictionValidationError("horizon_start must precede horizon_end")
    if (
        spec.magnitude_min_pct is not None
        and spec.magnitude_max_pct is not None
        and spec.magnitude_min_pct > spec.magnitude_max_pct
    ):
        raise PredictionValidationError("magnitude_min_pct > magnitude_max_pct")
    if not spec.instrument_symbol and spec.entity_id is None:
        raise PredictionValidationError("prediction needs an instrument or an entity")
    if spec.market and len(spec.market) > 40:
        raise PredictionValidationError("market label must be <= 40 chars")

    instrument = None
    if spec.instrument_symbol:
        instrument = (
            session.execute(
                select(Instrument).where(
                    Instrument.symbol == spec.instrument_symbol,
                    Instrument.is_active.is_(True),
                    researchable(),  # a display-only index cannot be paper-traded
                )
            )
            .scalars()
            .first()
        )
        if instrument is None:
            raise PredictionValidationError(f"unknown instrument {spec.instrument_symbol!r}")
    if spec.entity_id is not None and session.get(Entity, spec.entity_id) is None:
        raise PredictionValidationError("unknown entity id")

    events: list[Event] = []
    for eid in spec.evidence_event_ids:
        ev = session.get(Event, eid)
        if ev is None:
            raise PredictionValidationError(f"unknown evidence event {eid}")
        events.append(ev)
    if not events and spec.mode == "live":
        raise PredictionValidationError("live predictions must cite at least one evidence event")
    return instrument, events


def register_prediction(
    session: Session, spec: PredictionSpec, actor_id: str | None = None
) -> Prediction:
    instrument, events = _validate(session, spec)
    agent = None
    if spec.agent_key:
        agent = session.execute(
            select(Agent).where(Agent.key == spec.agent_key)
        ).scalar_one_or_none()
    strategy = None
    if spec.strategy_key:
        strategy = session.execute(
            select(Strategy).where(Strategy.key == spec.strategy_key)
        ).scalar_one_or_none()

    attrs = dict(spec.attrs)
    if spec.falsifier:
        attrs["falsifier"] = spec.falsifier
    pred = Prediction(
        agent_id=agent.id if agent else None,
        strategy_id=strategy.id if strategy else None,
        skill_version_id=spec.skill_version_id,
        claim=spec.claim.strip(),
        instrument_id=instrument.id if instrument else None,
        entity_id=spec.entity_id,
        market=spec.market,
        direction=spec.direction,
        magnitude_min_pct=Decimal(str(spec.magnitude_min_pct))
        if spec.magnitude_min_pct is not None
        else None,
        magnitude_max_pct=Decimal(str(spec.magnitude_max_pct))
        if spec.magnitude_max_pct is not None
        else None,
        horizon_start=spec.horizon_start,
        horizon_end=spec.horizon_end,
        confidence=Decimal(str(round(spec.confidence, 2))),
        rationale=spec.rationale,
        mode=spec.mode,
        as_of=spec.as_of,
        attrs=attrs,
    )
    session.add(pred)
    session.flush()

    actor = actor_id or spec.agent_key or "system"
    for ev in events:
        session.add(PredictionEvidence(prediction_id=pred.id, event_id=ev.id))
        session.add(
            Edge(
                src_type="prediction",
                src_id=pred.id,
                dst_type="event",
                dst_id=ev.id,
                relation="derived_from",
                weight=Decimal(str(round(spec.confidence, 3))),
                rationale=(spec.rationale or "")[:500] or None,
                evidence={"provenance": "INFERRED", "by": actor},
                created_by_kind="agent" if agent else "system",
                created_by_id=actor,
            )
        )
    audit.record(
        session,
        actor_kind="agent" if agent else "system",
        actor_id=actor,
        action="prediction.registered",
        object_type="prediction",
        object_id=str(pred.id),
        after={
            "claim": pred.claim,
            "direction": pred.direction,
            "confidence": float(pred.confidence),
            "horizon_end": pred.horizon_end.isoformat(),
            "mode": pred.mode,
        },
    )
    orchestrator = ensure_agent(session, ORCHESTRATOR_KEY, "Orchestrator", "orchestrator")
    publish(
        session,
        agent or orchestrator,
        "prediction.registered",
        {
            "prediction_id": str(pred.id),
            "instrument": instrument.symbol if instrument else None,
            "market": spec.market,
            "direction": spec.direction,
            "confidence": float(pred.confidence),
            "horizon_end": pred.horizon_end.isoformat(),
            "mode": spec.mode,
        },
    )
    return pred
