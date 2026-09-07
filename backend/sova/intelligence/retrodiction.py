"""Retrodiction harness: replay a historical moment through the research swarm
with a strict time cutoff, register the predictions it would have made, then
score them against what actually happened.

This is the fast validation loop. Instead of waiting months for live
predictions to mature, pick an `as_of` in the past, let the swarm see only what
was knowable then (`time_cutoff=as_of`), and score the resulting
`mode="retrodiction"` predictions from the bars that followed. Scoring is
restricted to the predictions *this run* registered, so it never touches live
predictions or other episodes. Every episode is recorded as an AgentRun under
the `retrodiction.harness` agent (kind "risk": deterministic code, no LLM in the
scoring path).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.ingestion.marketdata.service import upsert_bars
from sova.intelligence.agents import ensure_agent, finish_run, start_run
from sova.intelligence.scorer import ScoreReport, score_prediction
from sova.models import Entity, Event, EventEntity, Instrument, Prediction
from sova.providers.base import BarData
from sova.services import audit

log = logging.getLogger(__name__)

HARNESS_AGENT_KEY = "retrodiction.harness"
HARNESS_AGENT_NAME = "Retrodiction harness"
COIN_FLIP_P = 0.5
ALWAYS_UP_P = 0.55
# Upper bound on candidate events pulled per episode before ranking; a window is
# hours-to-days wide, so this only matters on a very busy news day.
_MAX_CANDIDATES = 500
_MAX_NOTES_STORED = 60
_MAX_ROWS_STORED = 100

SwarmFn = Callable[..., Any]


@dataclass
class EpisodeSpec:
    """One historical moment to replay.

    Events with `occurred_at` in `(as_of - window_hours, as_of]` are candidates;
    the top `max_events` by importance (then attrs.source_count) each get a
    swarm. Predictions whose horizon_end lies beyond `as_of + horizon_cap_days`
    are registered by the swarm as usual but left out of this episode's scoring.
    """

    as_of: datetime
    window_hours: int = 48
    min_importance: float | None = None
    max_events: int = 5
    horizon_cap_days: int = 30
    label: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "as_of": _utc(self.as_of).isoformat(),
            "window_hours": self.window_hours,
            "min_importance": self.min_importance,
            "max_events": self.max_events,
            "horizon_cap_days": self.horizon_cap_days,
            "label": self.label,
        }


@dataclass
class RetrodictionReport:
    label: str | None
    as_of: datetime
    events_considered: int = 0
    swarms_run: int = 0
    predictions_registered: int = 0
    predictions_scored: int = 0
    hits: int = 0
    mean_brier: float | None = None
    per_prediction: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    # Extras beyond the core contract (additive; the CLI only reads the fields above).
    run_id: UUID | None = None
    swarms_failed: int = 0
    predictions_pending: int = 0
    null_models: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        """JSON-safe digest stored as the AgentRun output."""
        return {
            "label": self.label,
            "as_of": self.as_of.isoformat(),
            "events_considered": self.events_considered,
            "swarms_run": self.swarms_run,
            "swarms_failed": self.swarms_failed,
            "predictions_registered": self.predictions_registered,
            "predictions_scored": self.predictions_scored,
            "predictions_pending": self.predictions_pending,
            "hits": self.hits,
            "mean_brier": self.mean_brier,
            "null_models": self.null_models,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "prediction_ids": [r["prediction_id"] for r in self.per_prediction],
            "per_prediction": self.per_prediction[:_MAX_ROWS_STORED],
            "notes": self.notes[:_MAX_NOTES_STORED],
        }


# --------------------------------------------------------------------------- helpers


def _utc(dt: datetime) -> datetime:
    """Normalize to an aware UTC datetime (naive input is taken as UTC)."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_ts(value: str) -> datetime:
    """ISO-8601 (with 'Z' or offset) or a bare date -> aware UTC datetime."""
    return _utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _source_count(event: Event) -> int:
    try:
        return int((event.attrs or {}).get("source_count", 1) or 1)
    except (TypeError, ValueError):
        return 1


# --------------------------------------------------------------------------- selection


def select_episode_events(session: Session, spec: EpisodeSpec) -> list[Event]:
    """Events that were knowable at `as_of`: occurred_at in (as_of - window, as_of].

    Ranked by importance desc (NULL importance last), then attrs.source_count
    desc, then most recent first. Duplicates (attrs.duplicate_of set) are
    excluded; `min_importance` also drops events triage has not scored yet
    (NULL importance never satisfies the comparison).
    """
    as_of = _utc(spec.as_of)
    window_start = as_of - timedelta(hours=spec.window_hours)
    stmt = (
        select(Event)
        .where(
            Event.occurred_at > window_start,
            Event.occurred_at <= as_of,
            Event.attrs["duplicate_of"].astext.is_(None),
        )
        .order_by(Event.importance.desc().nulls_last(), Event.occurred_at.desc())
        .limit(_MAX_CANDIDATES)
    )
    if spec.min_importance is not None:
        stmt = stmt.where(Event.importance >= Decimal(str(spec.min_importance)))
    rows = session.execute(stmt).scalars().all()
    candidates = [e for e in rows if not (e.attrs or {}).get("duplicate_of")]
    candidates.sort(
        key=lambda e: (
            -(float(e.importance) if e.importance is not None else -1.0),
            -_source_count(e),
            -e.occurred_at.timestamp(),
        )
    )
    return candidates[: max(spec.max_events, 0)]


# --------------------------------------------------------------------------- scoring


def score_prediction_ids(
    session: Session,
    prediction_ids: Iterable[UUID],
    *,
    chain=None,
    now: datetime | None = None,
    actor_id: str = HARNESS_AGENT_KEY,
    context: dict[str, Any] | None = None,
) -> ScoreReport:
    """Score exactly these predictions, mirroring `scorer.score_matured`'s state
    transitions (status/outcome/brier/scored_at + a `prediction.scored` audit row)
    without touching anything else in the ledger. Predictions that are not yet
    matured (`horizon_end > now`) or not open/matured are skipped silently; the
    caller decides how to report them.
    """
    now = _utc(now) if now else datetime.now(UTC)
    report = ScoreReport()
    briers: list[float] = []
    for pid in prediction_ids:
        pred = session.get(Prediction, pid)
        if pred is None or pred.status not in ("open", "matured") or pred.horizon_end > now:
            continue
        report.matured += 1
        outcome = score_prediction(session, pred, chain)
        if outcome is None:
            pred.status = "matured"
            pred.outcome = {
                **(pred.outcome or {}),
                "error": "no bars available to score",
                "checked_at": now.isoformat(),
            }
            report.unscorable += 1
            continue
        pred.status = "scored"
        pred.outcome = outcome
        pred.brier = Decimal(str(outcome["brier"]))
        pred.scored_at = now
        report.scored += 1
        report.hits += 1 if outcome["hit"] else 0
        briers.append(outcome["brier"])
        report.details.append({"prediction_id": str(pred.id), **outcome})
        audit.record(
            session,
            actor_kind="system",
            actor_id=actor_id,
            action="prediction.scored",
            object_type="prediction",
            object_id=str(pred.id),
            after=outcome,
            context=context,
        )
    if briers:
        report.mean_brier = round(sum(briers) / len(briers), 5)
    return report


def compare_to_null(report: RetrodictionReport) -> dict[str, Any]:
    """Null-model Brier scores over the episode's *scored* predictions.

    - coin flip: p=0.5 on the stated direction -> Brier 0.25 whatever happens.
    - always-up: predict "up" with p=0.55 for every prediction, scored against the
      realized direction recorded in per_prediction.
    Deltas are model minus baseline, so negative means the harness beat it.
    """
    scored = [
        r
        for r in report.per_prediction
        if r.get("status") == "scored" and r.get("brier") is not None
    ]
    n = len(scored)
    out: dict[str, Any] = {
        "n": n,
        "coin_flip_p": COIN_FLIP_P,
        "always_up_p": ALWAYS_UP_P,
        "model_brier": None,
        "coin_flip_brier": None,
        "always_up_brier": None,
        "hit_rate": None,
        "up_rate": None,
        "model_minus_coin_flip": None,
        "model_minus_always_up": None,
        "beats_coin_flip": None,
        "beats_always_up": None,
    }
    if n == 0:
        return out
    hits = sum(1 for r in scored if r.get("hit"))
    hit_rate = hits / n
    ups = sum(1 for r in scored if r.get("realized_direction") == "up")
    model = sum(float(r["brier"]) for r in scored) / n
    coin = (COIN_FLIP_P - 1.0) ** 2 * hit_rate + COIN_FLIP_P**2 * (1.0 - hit_rate)
    always_up = (
        sum(
            (ALWAYS_UP_P - (1.0 if r.get("realized_direction") == "up" else 0.0)) ** 2
            for r in scored
        )
        / n
    )
    out.update(
        {
            "model_brier": round(model, 5),
            "coin_flip_brier": round(coin, 5),
            "always_up_brier": round(always_up, 5),
            "hit_rate": round(hit_rate, 4),
            "up_rate": round(ups / n, 4),
            "model_minus_coin_flip": round(model - coin, 5),
            "model_minus_always_up": round(model - always_up, 5),
            "beats_coin_flip": model < coin,
            "beats_always_up": model < always_up,
        }
    )
    return out


# --------------------------------------------------------------------------- the harness


def run_retrodiction(
    session: Session,
    llm,
    spec: EpisodeSpec,
    *,
    chain=None,
    swarm_fn: SwarmFn | None = None,
    now: datetime | None = None,
) -> RetrodictionReport:
    """Replay one episode: select events, run a swarm per event with the time
    cutoff, then immediately score whatever matured.

    Each swarm runs inside a SAVEPOINT: if it raises (including
    `PredictionValidationError` from `register_prediction`), its partial writes
    are rolled back, the failure is recorded in `report.notes`, and the episode
    continues with the next event. The AgentRun is marked failed only when every
    swarm failed. `swarm_fn` defaults to `sova.intelligence.swarm.run_swarm`
    (imported lazily) and must accept
    `(session, llm, event_id, *, as_of, mode, time_cutoff)`.
    """
    as_of = _utc(spec.as_of)
    now = _utc(now) if now else datetime.now(UTC)
    if as_of >= now:
        raise ValueError("retrodiction as_of must be in the past relative to now")
    spec = replace(spec, as_of=as_of)
    if swarm_fn is None:
        from sova.intelligence.swarm import run_swarm  # written concurrently; keep lazy

        swarm_fn = run_swarm

    agent = ensure_agent(session, HARNESS_AGENT_KEY, HARNESS_AGENT_NAME, "risk")
    run = start_run(
        session, agent, "manual", input={"spec": spec.as_dict(), "now": now.isoformat()}
    )
    label = spec.label or f"episode@{as_of.isoformat()}"
    report = RetrodictionReport(label=label, as_of=as_of, run_id=run.id)

    events = select_episode_events(session, spec)
    report.events_considered = len(events)
    if not events:
        report.notes.append(
            f"no candidate events in ({(as_of - timedelta(hours=spec.window_hours)).isoformat()}, "
            f"{as_of.isoformat()}]"
        )

    registered: list[tuple[UUID, Event]] = []
    swarm_run_ids: list[str] = []
    for ev in events:
        try:
            with session.begin_nested():
                result = swarm_fn(
                    session,
                    llm,
                    ev.id,
                    as_of=as_of,
                    mode="retrodiction",
                    time_cutoff=as_of,
                )
        except Exception as exc:  # one broken swarm must not sink the episode
            report.swarms_failed += 1
            report.notes.append(
                f"swarm failed for event {ev.id} ({ev.title[:60]!r}): "
                f"{type(exc).__name__}: {str(exc)[:300]}"
            )
            log.warning("retrodiction swarm failed for event %s: %s", ev.id, exc)
            continue
        report.swarms_run += 1
        ids = [UUID(str(p)) for p in (getattr(result, "registered_prediction_ids", None) or [])]
        registered.extend((pid, ev) for pid in ids)
        report.tokens_in += int(getattr(result, "tokens_in", 0) or 0)
        report.tokens_out += int(getattr(result, "tokens_out", 0) or 0)
        rejected = getattr(result, "rejected", None) or []
        if rejected:
            report.notes.append(
                f"swarm for event {ev.id} rejected {len(rejected)} candidate prediction(s)"
            )
        for note in (getattr(result, "notes", None) or [])[:5]:
            report.notes.append(f"swarm[{ev.id}]: {note}")
        parent = getattr(result, "parent_run_id", None)
        if parent:
            swarm_run_ids.append(str(parent))

    report.predictions_registered = len(registered)
    cap_end = as_of + timedelta(days=spec.horizon_cap_days)
    rows: dict[UUID, dict[str, Any]] = {}
    to_score: list[UUID] = []
    for pid, ev in registered:
        pred = session.get(Prediction, pid)
        if pred is None:
            report.notes.append(f"swarm reported prediction {pid} that is not in the ledger")
            continue
        inst = session.get(Instrument, pred.instrument_id) if pred.instrument_id else None
        row: dict[str, Any] = {
            "prediction_id": str(pid),
            "event_id": str(ev.id),
            "event_title": ev.title[:120],
            "instrument": inst.symbol if inst else None,
            "claim": pred.claim[:200],
            "direction": pred.direction,
            "confidence": float(pred.confidence),
            "horizon_end": pred.horizon_end.isoformat(),
            "status": None,
            "hit": None,
            "brier": None,
            "realized_direction": None,
            "return_pct": None,
        }
        if pred.mode != "retrodiction" or pred.as_of is None:
            row["status"] = "contract_violation"
            report.notes.append(
                f"prediction {pid} registered with mode={pred.mode!r} as_of={pred.as_of}; "
                "expected mode='retrodiction' with as_of set - excluded from scoring"
            )
        elif pred.horizon_end > cap_end:
            row["status"] = "horizon_capped"
        elif pred.horizon_end > now:
            row["status"] = "pending"
        else:
            to_score.append(pid)
        rows[pid] = row
        report.per_prediction.append(row)

    score = score_prediction_ids(
        session,
        to_score,
        chain=chain,
        now=now,
        context={"run_id": str(run.id), "episode": label, "mode": "retrodiction"},
    )
    details = {UUID(d["prediction_id"]): d for d in score.details}
    for pid in to_score:
        row = rows[pid]
        d = details.get(pid)
        if d is None:
            row["status"] = "unscorable"
            continue
        row.update(
            status="scored",
            hit=d["hit"],
            brier=d["brier"],
            realized_direction=d["realized_direction"],
            return_pct=d["return_pct"],
            p_start=d["p_start"],
            p_end=d["p_end"],
        )
    report.predictions_scored = score.scored
    report.hits = score.hits
    report.mean_brier = score.mean_brier

    statuses = [r["status"] for r in report.per_prediction]
    report.predictions_pending = statuses.count("pending")
    if report.predictions_pending:
        report.notes.append(
            f"{report.predictions_pending} prediction(s) pending: horizon_end is after "
            f"now={now.isoformat()}; they stay open for the regular scorer"
        )
    if statuses.count("horizon_capped"):
        report.notes.append(
            f"{statuses.count('horizon_capped')} prediction(s) beyond the horizon cap "
            f"({spec.horizon_cap_days}d after as_of) left open and unscored by this episode"
        )
    if score.unscorable:
        report.notes.append(
            f"{score.unscorable} matured prediction(s) unscorable: no 1d bars on/before "
            "horizon_start and horizon_end (pass a market-data chain to backfill)"
        )

    report.null_models = compare_to_null(report)
    nm = report.null_models
    if nm["n"]:
        report.notes.append(
            f"null models over n={nm['n']} scored: coin-flip (p={COIN_FLIP_P}) "
            f"Brier={nm['coin_flip_brier']:.4f}; always-up (p={ALWAYS_UP_P}) "
            f"Brier={nm['always_up_brier']:.4f}; harness Brier={nm['model_brier']:.4f} "
            f"(beats coin-flip={nm['beats_coin_flip']}, beats always-up={nm['beats_always_up']})"
        )
    else:
        report.notes.append(
            f"null models: coin-flip (p={COIN_FLIP_P}) Brier=0.2500; always-up "
            f"(p={ALWAYS_UP_P}) not computable - nothing scored yet"
        )

    error = None
    if events and report.swarms_run == 0:
        error = f"all {report.swarms_failed} swarm(s) failed; see output.notes"
    finish_run(
        run,
        output={**report.summary(), "swarm_run_ids": swarm_run_ids},
        error=error,
        tokens_in=report.tokens_in,
        tokens_out=report.tokens_out,
    )
    audit.record(
        session,
        actor_kind="system",
        actor_id=HARNESS_AGENT_KEY,
        action="retrodiction.completed",
        object_type="agent_run",
        object_id=str(run.id),
        after={
            "label": label,
            "as_of": as_of.isoformat(),
            "events": report.events_considered,
            "swarms_run": report.swarms_run,
            "swarms_failed": report.swarms_failed,
            "registered": report.predictions_registered,
            "scored": report.predictions_scored,
            "hits": report.hits,
            "mean_brier": report.mean_brier,
        },
    )
    session.flush()
    return report


# --------------------------------------------------------------------------- fixtures


def load_episode_fixture(session: Session, path: str | Path) -> dict[str, Any]:
    """Load a synthetic episode (entities, instruments, events, 1d bars) from JSON.

    Idempotent: entities match on (kind, name), instruments on (symbol,
    exchange), events on dedup_key, bars upsert on (instrument, timeframe, ts).
    Returns the ids created/found so tests can address them by fixture key.
    """
    data = json.loads(Path(path).read_text())
    label = data.get("label") or Path(path).stem
    out: dict[str, Any] = {
        "label": label,
        "as_of": _parse_ts(data["as_of"]) if data.get("as_of") else None,
        "entities": {},
        "instruments": {},
        "events": {},
        "bars": 0,
    }

    for e in data.get("entities", []):
        ent = session.execute(
            select(Entity).where(Entity.kind == e["kind"], Entity.name == e["name"])
        ).scalar_one_or_none()
        if ent is None:
            ent = Entity(
                kind=e["kind"],
                name=e["name"],
                canonical=e.get("canonical", {}),
                tags=e.get("tags", []),
            )
            session.add(ent)
            session.flush()
        out["entities"][e["name"]] = ent.id

    for i in data.get("instruments", []):
        exchange = i.get("exchange", "")
        inst = session.execute(
            select(Instrument).where(
                Instrument.symbol == i["symbol"], Instrument.exchange == exchange
            )
        ).scalar_one_or_none()
        if inst is None:
            inst = Instrument(
                symbol=i["symbol"],
                exchange=exchange,
                asset_class=i["asset_class"],
                currency=i.get("currency", "USD"),
                name=i.get("name"),
                entity_id=out["entities"].get(i.get("entity")),
                meta={"fixture": label},
            )
            session.add(inst)
            session.flush()
        out["instruments"][i["symbol"]] = inst.id

    for ev in data.get("events", []):
        dedup_key = ev.get("dedup_key") or f"retro-fixture:{label}:{ev['key']}"
        row = session.execute(
            select(Event).where(Event.dedup_key == dedup_key)
        ).scalar_one_or_none()
        if row is None:
            row = Event(
                title=ev["title"],
                summary=ev.get("summary"),
                event_type=ev.get("event_type", "general.news"),
                occurred_at=_parse_ts(ev["occurred_at"]),
                geo=ev.get("geo", {}),
                importance=Decimal(str(ev["importance"]))
                if ev.get("importance") is not None
                else None,
                tags=ev.get("tags", []),
                dedup_key=dedup_key,
                triaged_at=_parse_ts(ev["triaged_at"]) if ev.get("triaged_at") else None,
                created_by_kind="system",
                created_by_id=f"fixture:{label}",
                attrs=ev.get("attrs", {}),
            )
            session.add(row)
            session.flush()
            for name in ev.get("entities", []):
                eid = out["entities"].get(name)
                if eid is not None:
                    session.add(EventEntity(event_id=row.id, entity_id=eid, role="subject"))
        out["events"][ev["key"]] = row.id

    for b in data.get("bars", []):
        inst = session.get(Instrument, out["instruments"][b["symbol"]])
        bars = [
            BarData(
                ts=_parse_ts(r[0]),
                open=Decimal(str(r[1])),
                high=Decimal(str(r[2])),
                low=Decimal(str(r[3])),
                close=Decimal(str(r[4])),
                volume=Decimal(str(r[5])) if len(r) > 5 and r[5] is not None else None,
            )
            for r in b["rows"]
        ]
        out["bars"] += upsert_bars(
            session, inst, b.get("timeframe", "1d"), bars, b.get("source", "fixture")
        )
    session.flush()
    return out
