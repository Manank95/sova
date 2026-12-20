"""The audit drawer: "why do we hold this" as one read (P5 plan §6.6, docs/architecture.md
"The audit chain").

    document -> claim -> event -(evidence)-> prediction -> signal -> decision
             -> order -> fill -> lot (-> position)

Given any link, the chain is everything upstream of it (what led to it) and everything
downstream (what it led to). Siblings are not pulled in: starting from one fill shows that
fill's order, not the order's other fills' lots.

Scoping (lessons/0027): decisions, orders, fills, lots and positions are read only inside
the caller's portfolios, and a start row outside them is a 404, not a 403, so its
existence is not confirmed. Predictions need the `calls` section and events, claims and
documents the `news` section; a hop the caller may not see is left empty and named in
`withheld`. Titles, claims and document text come from fetched content: they are returned
as plain strings for a text renderer and are never interpreted here (lessons/0002).
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1 import rows
from sova.api.v1.access import Principal, free_text, price, qty
from sova.api.v1.schemas import (
    AuditChain,
    ChainClaim,
    ChainDocument,
    ChainEvent,
    ChainPosition,
    ChainRef,
    ChainSignal,
    ChainSkill,
)
from sova.api.v1.strategies import prediction_rows
from sova.models import (
    Claim,
    Decision,
    Document,
    Event,
    Fill,
    Instrument,
    Lot,
    Order,
    Position,
    Prediction,
    PredictionEvidence,
    Signal,
    Skill,
    SkillVersion,
    Source,
)

KINDS = ("position", "lot", "fill", "order", "decision", "signal", "prediction", "event")
LEVELS = ("event", "prediction", "signal", "decision", "order", "fill", "lot")
CAP = 50  # rows per hop; an event can sit behind hundreds of predictions


def _ids(values) -> set[uuid.UUID]:
    out = set()
    for value in values:
        try:
            out.add(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except (ValueError, TypeError):
            continue
    return out


def _lot_fills(lot: Lot) -> set[uuid.UUID]:
    return _ids([lot.open_fill_id, *(lot.close_detail or {}).get("close_fill_ids", [])])


class _Walk:
    """One hop up or down, always inside the caller's portfolios for trading rows."""

    def __init__(self, session: Session, p: Principal):
        self.s, self.pids = session, list(p.portfolio_ids)
        self.capped: list[str] = []

    def _scalars(self, stmt, what: str) -> set[uuid.UUID]:
        found = _ids(self.s.execute(stmt.limit(CAP + 1)).scalars())
        if len(found) > CAP:
            self.capped.append(what)
            found = set(list(found)[:CAP])
        return found

    def up(self, level: str, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        if level == "lot":
            lots = self.s.execute(
                select(Lot).where(Lot.id.in_(ids), Lot.portfolio_id.in_(self.pids))
            ).scalars()
            return set().union(*[_lot_fills(lot) for lot in lots])
        stmt = {
            "fill": select(Fill.order_id)
            .join(Order, Order.id == Fill.order_id)
            .where(Fill.id.in_(ids), Order.portfolio_id.in_(self.pids)),
            "order": select(Order.decision_id).where(
                Order.id.in_(ids), Order.portfolio_id.in_(self.pids)
            ),
            "decision": select(Decision.signal_id).where(
                Decision.id.in_(ids),
                Decision.portfolio_id.in_(self.pids),
                Decision.signal_id.is_not(None),
            ),
            "signal": select(Signal.prediction_id).where(
                Signal.id.in_(ids), Signal.prediction_id.is_not(None)
            ),
            "prediction": select(PredictionEvidence.event_id).where(
                PredictionEvidence.prediction_id.in_(ids)
            ),
        }[level]
        return self._scalars(stmt, f"{level} -> upstream")

    def down(self, level: str, ids: set[uuid.UUID]) -> set[uuid.UUID]:
        if not ids:
            return set()
        if level == "fill":
            pairs = self.s.execute(
                select(Order.portfolio_id, Order.instrument_id)
                .join(Fill, Fill.order_id == Order.id)
                .where(Fill.id.in_(ids), Order.portfolio_id.in_(self.pids))
                .distinct()
            ).all()
            out: set[uuid.UUID] = set()
            for portfolio_id, instrument_id in pairs:
                for lot in self.s.execute(
                    select(Lot).where(
                        Lot.portfolio_id == portfolio_id, Lot.instrument_id == instrument_id
                    )
                ).scalars():
                    if _lot_fills(lot) & ids:
                        out.add(lot.id)
            return out
        stmt = {
            "event": select(PredictionEvidence.prediction_id)
            .join(Prediction, Prediction.id == PredictionEvidence.prediction_id)
            .where(PredictionEvidence.event_id.in_(ids))
            .order_by(Prediction.registered_at.desc()),
            "prediction": select(Signal.id)
            .where(Signal.prediction_id.in_(ids))
            .order_by(Signal.created_at.desc()),
            "signal": select(Decision.id)
            .where(Decision.signal_id.in_(ids), Decision.portfolio_id.in_(self.pids))
            .order_by(Decision.created_at.desc()),
            "decision": select(Order.id)
            .where(Order.decision_id.in_(ids), Order.portfolio_id.in_(self.pids))
            .order_by(Order.placed_at.desc()),
            "order": select(Fill.id)
            .join(Order, Order.id == Fill.order_id)
            .where(Fill.order_id.in_(ids), Order.portfolio_id.in_(self.pids))
            .order_by(Fill.filled_at.desc()),
        }[level]
        return self._scalars(stmt, f"{level} -> downstream")


def _start(session: Session, p: Principal, kind: str, ident: uuid.UUID) -> tuple[str, set]:
    """(level, ids) the walk starts from; 404 when the row is not the caller's to see."""
    pids = list(p.portfolio_ids)
    missing = HTTPException(status_code=404, detail=f"no such {kind}")
    if kind == "prediction":
        if not p.can_see("calls"):
            raise HTTPException(status_code=403, detail="section 'calls' is not granted")
        if session.get(Prediction, ident) is None:
            raise missing
        return "prediction", {ident}
    if kind == "event":
        if not p.can_see("news"):
            raise HTTPException(status_code=403, detail="section 'news' is not granted")
        if session.get(Event, ident) is None:
            raise missing
        return "event", {ident}
    if not pids:
        raise missing
    if kind == "position":
        pos = session.get(Position, ident)
        if pos is None or pos.portfolio_id not in pids:
            raise missing
        clause = (
            Lot.strategy_id.is_(None)
            if pos.strategy_id is None
            else Lot.strategy_id == pos.strategy_id
        )
        lots = session.execute(
            select(Lot.id).where(
                Lot.portfolio_id == pos.portfolio_id,
                Lot.instrument_id == pos.instrument_id,
                Lot.quantity_remaining > 0,
                clause,
            )
        ).scalars()
        return "lot", _ids(lots)
    if kind == "signal":
        # A signal has no portfolio of its own; it is the caller's to see only through a
        # decision made on it in one of their portfolios.
        mine = session.execute(
            select(Decision.id)
            .where(Decision.signal_id == ident, Decision.portfolio_id.in_(pids))
            .limit(1)
        ).first()
        if mine is None:
            raise missing
        return "signal", {ident}
    stmt = {
        "lot": select(Lot.id).where(Lot.id == ident, Lot.portfolio_id.in_(pids)),
        "fill": select(Fill.id)
        .join(Order, Order.id == Fill.order_id)
        .where(Fill.id == ident, Order.portfolio_id.in_(pids)),
        "order": select(Order.id).where(Order.id == ident, Order.portfolio_id.in_(pids)),
        "decision": select(Decision.id).where(
            Decision.id == ident, Decision.portfolio_id.in_(pids)
        ),
    }[kind]
    if session.execute(stmt).first() is None:
        raise missing
    return kind, {ident}


def chain(session: Session, p: Principal, kind: str, raw_id: str) -> AuditChain:
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {', '.join(KINDS)}")
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="id must be a UUID") from exc
    level, start = _start(session, p, kind, ident)
    walk = _Walk(session, p)
    found: dict[str, set[uuid.UUID]] = {name: set() for name in LEVELS}
    found[level] = set(start)
    at = LEVELS.index(level)
    for i in range(at, 0, -1):
        found[LEVELS[i - 1]] = walk.up(LEVELS[i], found[LEVELS[i]])
    for i in range(at, len(LEVELS) - 1):
        found[LEVELS[i + 1]] = walk.down(LEVELS[i], found[LEVELS[i]])

    out = AuditChain(start=ChainRef(kind=kind, id=str(ident)))
    see_calls, see_news = p.can_see("calls"), p.can_see("news")
    skills: set[uuid.UUID] = set()
    keys = rows.strategy_keys(session)

    if found["event"]:
        if see_news:
            _events(session, out, found["event"])
        else:
            out.withheld.append("events, claims and documents (section 'news')")
    if found["prediction"]:
        if see_calls:
            predictions = list(
                session.execute(
                    select(Prediction)
                    .where(Prediction.id.in_(found["prediction"]))
                    .order_by(Prediction.registered_at)
                ).scalars()
            )
            out.predictions = prediction_rows(session, predictions)
            skills |= {r.skill_version_id for r in predictions if r.skill_version_id}
        else:
            out.withheld.append("predictions (section 'calls')")
    if found["signal"]:
        for sig, inst in session.execute(
            select(Signal, Instrument)
            .join(Instrument, Instrument.id == Signal.instrument_id)
            .where(Signal.id.in_(found["signal"]))
            .order_by(Signal.created_at)
        ).all():
            if sig.skill_version_id:
                skills.add(sig.skill_version_id)
            out.signals.append(
                ChainSignal(
                    id=str(sig.id),
                    created_at=sig.created_at,
                    strategy=keys.get(sig.strategy_id),
                    symbol=inst.symbol,
                    action=sig.action,
                    strength=float(sig.strength) if sig.strength is not None else None,
                    horizon=sig.horizon,
                    rationale=free_text(p, sig.rationale),
                    prediction_id=str(sig.prediction_id)
                    if sig.prediction_id and see_calls
                    else None,
                    skill_version_id=str(sig.skill_version_id) if sig.skill_version_id else None,
                )
            )
    out.decisions = rows.decisions_by_ids(session, p, found["decision"])
    out.orders = rows.orders_by_ids(session, p, found["order"])
    out.fills = rows.fills_by_ids(session, p, found["fill"])
    out.lots = rows.lots_by_ids(session, p, found["lot"])
    out.positions = _positions(session, p, found["lot"], keys)
    if skills:
        for version, skill_key in session.execute(
            select(SkillVersion, Skill.key)
            .join(Skill, Skill.id == SkillVersion.skill_id)
            .where(SkillVersion.id.in_(skills))
        ).all():
            out.skill_versions.append(
                ChainSkill(
                    id=str(version.id),
                    skill=skill_key,
                    version=version.version,
                    status=version.status,
                )
            )
    if walk.capped:
        out.notes.append(
            f"more than {CAP} rows on: " + ", ".join(walk.capped) + f"; the first {CAP} are shown"
        )
    return out


def _events(session: Session, out: AuditChain, ids: set[uuid.UUID]) -> None:
    for e in session.execute(
        select(Event).where(Event.id.in_(ids)).order_by(Event.occurred_at.nulls_last())
    ).scalars():
        out.events.append(
            ChainEvent(
                id=str(e.id),
                title=e.title,
                event_type=e.event_type,
                occurred_at=e.occurred_at,
                importance=float(e.importance) if e.importance is not None else None,
            )
        )
    claims = list(
        session.execute(
            select(Claim).where(Claim.event_id.in_(ids)).order_by(Claim.id).limit(CAP)
        ).scalars()
    )
    out.claims = [
        ChainClaim(
            id=str(c.id),
            event_id=str(c.event_id),
            document_id=str(c.document_id) if c.document_id else None,
            text=c.text,
            confidence=float(c.confidence) if c.confidence is not None else None,
        )
        for c in claims
    ]
    documents: set[Any] = {c.document_id for c in claims if c.document_id}
    if documents:
        for doc, source in session.execute(
            select(Document, Source.name)
            .join(Source, Source.id == Document.source_id)
            .where(Document.id.in_(documents))
            .order_by(Document.published_at.nulls_last())
        ).all():
            out.documents.append(
                ChainDocument(
                    id=str(doc.id),
                    title=doc.title,
                    url=doc.url,
                    source=source,
                    published_at=doc.published_at,
                )
            )


def _positions(session: Session, p: Principal, lot_ids: set, keys: dict) -> list[ChainPosition]:
    """The holdings the chain's lots still belong to (a closed lot has none)."""
    if not lot_ids or not p.portfolio_ids:
        return []
    owners = session.execute(
        select(Lot.portfolio_id, Lot.strategy_id, Lot.instrument_id)
        .where(Lot.id.in_(lot_ids), Lot.portfolio_id.in_(p.portfolio_ids))
        .distinct()
    ).all()
    out = []
    for portfolio_id, strategy_id, instrument_id in owners:
        clause = (
            Position.strategy_id.is_(None)
            if strategy_id is None
            else Position.strategy_id == strategy_id
        )
        hit = session.execute(
            select(Position, Instrument)
            .join(Instrument, Instrument.id == Position.instrument_id)
            .where(
                Position.portfolio_id == portfolio_id,
                Position.instrument_id == instrument_id,
                Position.quantity != 0,
                clause,
            )
        ).first()
        if hit is not None:
            pos, inst = hit
            out.append(
                ChainPosition(
                    id=str(pos.id),
                    strategy=keys.get(pos.strategy_id),
                    symbol=inst.symbol,
                    exchange=inst.exchange,
                    currency=inst.currency,
                    quantity=qty(p, pos.quantity),
                    avg_cost=price(pos.avg_cost, inst.currency),
                )
            )
    return out
