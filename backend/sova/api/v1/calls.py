"""Calls: the scoreboard, calibration and the predictions ledger (P5 plan §6.4).

Read-only, and no number is derived here that the engine already derives:

- scored n, hit rate, mean Brier, mean confidence and the reliability bins are
  `scorer.calibration_table` (the table `sova score --by agent` prints and the allocator
  sizes with), with its own `market`, `since` and `as_of` filters;
- the paired difference against a baseline is `forecast_eval.paired_summary` over the
  Brier the scorer stored for each call;
- paper P&L of followed calls is `call_follower.follow_report` (`sova calls report`).

Predictions are rows of the shared engine, not of a portfolio: the `calls` section
decides. What depends on the caller's book (`followed`, `follower_position`) needs the
`positions` section and is limited to their portfolios (lessons/0027).

Under a plan delay (`access.visible_before`) the ledger is read as it stood at the
cutoff: calls registered later are absent, and a call scored later still reads `open`.
Claims and rationales are model-written text that quotes headlines: plain strings.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.orm import Session, defer

from sova.api.v1.access import Principal, money, visible_before
from sova.api.v1.rows import BadCursor, clamp, decode_cursor, encode_cursor
from sova.api.v1.schemas import (
    BaselineStat,
    CalibrationBin,
    CalibrationOut,
    CallEvidence,
    CallFacets,
    EventRef,
    Facet,
    FollowedPnl,
    LedgerPage,
    LedgerRow,
    PairedDiff,
    PredictionDetail,
    ScoreboardOut,
    ScoreboardRow,
    SkillVersionRef,
    ThemeRef,
)
from sova.execution import manifest
from sova.intelligence.scorer import SCORING_GRACE, STEERED_KEY, is_steered, steered_clause
from sova.models import (
    Agent,
    AgentRun,
    Decision,
    Event,
    Fill,
    Instrument,
    Lot,
    Order,
    Portfolio,
    Prediction,
    PredictionEvidence,
    Signal,
    Skill,
    SkillVersion,
    Strategy,
    Theme,
)

REFERENCE_BRIER = 0.25
REFERENCE_NOTE = (
    "Brier is the squared gap between the stated confidence and what happened (0 is "
    "perfect). Always answering 0.5 scores 0.25, so a Brier at or above 0.25 shows no skill."
)
STATUSES = ("open", "matured", "scored", "invalidated", "withdrawn")
DIRECTIONS = ("up", "down", "neutral", "volatile")
ORDERS = ("registered_desc", "horizon_asc")
HORIZON_CURSOR = "h."  # marks a cursor issued under order=horizon_asc

# The rules without a model that belong beside an agent: they answer the same question on the
# same instrument and horizon (`yardsticks:` in a strategy's strategy.yaml).
BASELINES: dict[str, tuple[str, ...]] = {
    m.key: tuple(y.agent for y in m.yardsticks)
    for m in manifest.manifests().values()
    if m.yardsticks
}
BASELINE_LABELS = {y.agent: y.label for m in manifest.manifests().values() for y in m.yardsticks}


@dataclass(frozen=True)
class EvidenceRule:
    """A "judge after N" threshold, written down before the calls it judges."""

    ledger: str
    needed: int
    unit: str  # "scored calls" | "scored sessions"
    since: datetime | None = None  # count calls registered from here only


# The core's own thresholds; each row quotes the ledger entry.
EVIDENCE: dict[str, EvidenceRule] = {
    # B50: "re-measure on predictions registered from 2026-11-22 ... after >= 60 scored"
    "research.synthesizer": EvidenceRule(
        "B50", 60, "scored calls", datetime(2026, 11, 22, tzinfo=UTC)
    ),
    # A strategy's own threshold is in its folder (`evidence:` in strategy.yaml).
    **{
        m.key: EvidenceRule(e.ledger, e.needed, e.unit, e.since)
        for m in manifest.manifests().values()
        if (e := m.evidence) is not None
    },
}


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


# ------------------------------------------------------------ what a caller may see
def visible(cutoff: datetime | None) -> tuple:
    """Live calls this caller may read at all."""
    clauses = [Prediction.mode == "live"]
    if cutoff is not None:
        clauses.append(Prediction.registered_at <= cutoff)
    return tuple(clauses)


def listed() -> Any:
    """Calls the lists and counts show unasked: not those of a retired agent
    (`Agent.is_active` false, e.g. `forecast.timesfm`) and not those of a simple rule
    (BASELINES), which only exists to be compared with. Both stay stored (ADR-0003), and
    naming the agent or opening a call still reads them."""
    rules = [key for group in BASELINES.values() for key in group]
    left_out = select(Agent.id).where(or_(Agent.is_active.is_(False), Agent.key.in_(rules)))
    return or_(Prediction.agent_id.is_(None), Prediction.agent_id.not_in(left_out))


def seen_status(pred: Prediction, cutoff: datetime | None) -> str:
    """The status as it stood at the caller's cutoff. A score written later is not
    visible, so the call reads `open`; so does a call declared unscorable later (that
    happens SCORING_GRACE after the horizon)."""
    if cutoff is None:
        return pred.status
    if pred.status == "scored" and (pred.scored_at is None or pred.scored_at > cutoff):
        return "open"
    if pred.status == "matured" and pred.horizon_end + SCORING_GRACE > cutoff:
        return "open"
    return pred.status


def _status_clause(status: str, cutoff: datetime | None):
    """`seen_status(pred) == status`, in SQL."""
    if cutoff is None:
        return Prediction.status == status
    late_score = and_(Prediction.status == "scored", Prediction.scored_at > cutoff)
    late_matured = and_(
        Prediction.status == "matured", Prediction.horizon_end > cutoff - SCORING_GRACE
    )
    if status == "open":
        return or_(Prediction.status == "open", late_score, late_matured)
    if status == "scored":
        return and_(Prediction.status == "scored", Prediction.scored_at <= cutoff)
    if status == "matured":
        return and_(
            Prediction.status == "matured", Prediction.horizon_end <= cutoff - SCORING_GRACE
        )
    return Prediction.status == status


def open_calls_clause(cutoff: datetime | None) -> tuple:
    """Live calls that read `open` to this caller: the filter behind every "open calls"
    count (Desk, strategy page, instrument page), so the counts agree with the ledger's
    own list, on a delayed plan too."""
    return (*visible(cutoff), listed(), _status_clause("open", cutoff))


# ---------------------------------------------------------------------- ledger rows
def _followed_positions(session: Session, p: Principal, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Predictions for which a lot bought on their signal still holds units, in the
    caller's portfolios."""
    if not ids or not p.portfolio_ids:
        return set()
    return set(
        session.execute(
            select(Signal.prediction_id)
            .join(Decision, Decision.signal_id == Signal.id)
            .join(Order, Order.decision_id == Decision.id)
            .join(Fill, Fill.order_id == Order.id)
            .join(Lot, Lot.open_fill_id == Fill.id)
            .where(
                Signal.prediction_id.in_(ids),
                Lot.portfolio_id.in_(p.portfolio_ids),
                Order.portfolio_id.in_(p.portfolio_ids),
                Lot.quantity_remaining > 0,
            )
        ).scalars()
    )


def theme_titles(session: Session, themes, cutoff: datetime | None) -> dict[Any, str]:
    """theme id -> the title this caller may read, for `(id, title, last_analysed_at)`
    rows. A theme's title is rewritten by every analysis, so under a plan delay a theme
    analysed after the cutoff shows the title of its newest analysis the caller may see
    (the analyst's run record), or its bare ref when there is none. Every place that
    names a theme goes through this, so a withheld analysis is not given away by its
    headline."""
    from sova.intelligence.themes import THEME_AGENT_KEY

    rows = list(themes)
    out = {tid: title for tid, title, _ in rows}
    if cutoff is None:
        return out
    late = [tid for tid, _, analysed in rows if analysed is not None and analysed > cutoff]
    if not late:
        return out
    steps = {f"analysis T-{str(tid)[:8]}": tid for tid in late}
    step = AgentRun.input["step"].astext
    seen: dict[Any, str] = {}
    for name, output in session.execute(
        select(step, AgentRun.output)
        .join(Agent, Agent.id == AgentRun.agent_id)
        .where(
            Agent.key == THEME_AGENT_KEY,
            AgentRun.status == "succeeded",
            step.in_(list(steps)),
            AgentRun.finished_at <= cutoff,
        )
        .order_by(AgentRun.started_at.desc())
    ):
        title = str((output or {}).get("title") or "")[:200]
        if title and steps[name] not in seen:
            seen[steps[name]] = title
    for tid in late:
        out[tid] = seen.get(tid, f"Theme T-{str(tid)[:8]}")
    return out


def theme_refs(session: Session, ids, cutoff: datetime | None) -> dict[str, ThemeRef]:
    """id -> ThemeRef for the themes this caller may see."""
    wanted = set()
    for value in ids:
        try:
            wanted.add(value if isinstance(value, uuid.UUID) else uuid.UUID(str(value)))
        except (ValueError, TypeError):
            continue
    if not wanted:
        return {}
    stmt = select(Theme.id, Theme.title, Theme.last_analysed_at).where(Theme.id.in_(wanted))
    if cutoff is not None:
        stmt = stmt.where(Theme.created_at <= cutoff)
    titles = theme_titles(session, session.execute(stmt).all(), cutoff)
    return {
        str(tid): ThemeRef(id=str(tid), ref=f"T-{str(tid)[:8]}", title=title)
        for tid, title in titles.items()
    }


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def ledger_rows(
    session: Session,
    p: Principal,
    rows: list[Prediction],
    cutoff: datetime | None = None,
    now: datetime | None = None,
) -> list[LedgerRow]:
    """Predictions as ledger rows for this caller, in the order given."""
    now = now or datetime.now(UTC)
    agents = dict(session.execute(select(Agent.id, Agent.key)).all())
    strategies = dict(session.execute(select(Strategy.id, Strategy.key)).all())
    inst_ids = [r.instrument_id for r in rows if r.instrument_id]
    symbols: dict[Any, str] = {}
    if inst_ids:
        symbols = dict(
            session.execute(
                select(Instrument.id, Instrument.symbol).where(Instrument.id.in_(inst_ids))
            ).all()
        )
    held: set[uuid.UUID] | None = None
    if p.can_see("positions"):
        held = _followed_positions(session, p, [r.id for r in rows])
    themes: dict[str, ThemeRef] = {}
    if p.can_see("themes"):
        themes = theme_refs(session, [(r.attrs or {}).get("theme_id") for r in rows], cutoff)
    out = []
    for r in rows:
        status = seen_status(r, cutoff)
        scored = status == "scored"
        outcome = (r.outcome or {}) if scored else {}
        out.append(
            LedgerRow(
                id=str(r.id),
                registered_at=r.registered_at,
                agent=agents.get(r.agent_id),
                strategy=strategies.get(r.strategy_id),
                symbol=symbols.get(r.instrument_id),
                market=r.market,
                direction=r.direction,
                confidence=float(r.confidence),
                horizon_end=r.horizon_end,
                status=status,
                mode=r.mode,
                claim=r.claim,
                hit=bool(outcome.get("hit")) if scored else None,
                brier=float(r.brier) if scored and r.brier is not None else None,
                skill_version_id=str(r.skill_version_id) if r.skill_version_id else None,
                magnitude_min_pct=_f(r.magnitude_min_pct),
                magnitude_max_pct=_f(r.magnitude_max_pct),
                seconds_to_horizon=(r.horizon_end - now).total_seconds()
                if status == "open"
                else None,
                scored_at=r.scored_at if scored else None,
                realized_move_pct=_f(outcome.get("return_pct")),
                realized_direction=outcome.get("realized_direction"),
                follower_position=(r.id in held) if held is not None else None,
                theme=themes.get(str((r.attrs or {}).get("theme_id"))),
                steered=is_steered(r.attrs),
                # The notes are the owner's: only an admin is given their ids.
                memory_ids=[str(i) for i in (r.attrs or {}).get(STEERED_KEY) or []]
                if p.is_admin
                else [],
            )
        )
    return out


def _steered(value: str | None):
    """The `steered` filter as SQL (None for `all`), or 422 for a value it is not."""
    try:
        return steered_clause(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _agent_id(session: Session, key: str) -> uuid.UUID:
    found = None
    if key and len(key) <= 100 and "\x00" not in key:
        found = session.execute(select(Agent.id).where(Agent.key == key)).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="no such agent")
    return found


def _strategy_id(session: Session, key: str) -> uuid.UUID:
    found = None
    if key and len(key) <= 100 and "\x00" not in key:
        found = session.execute(select(Strategy.id).where(Strategy.key == key)).scalar_one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="no such strategy")
    return found


def predictions_page(
    session: Session,
    p: Principal,
    *,
    status: str | None = None,
    agent: str | None = None,
    strategy: str | None = None,
    symbol: str | None = None,
    market: str | None = None,
    direction: str | None = None,
    theme: str | None = None,
    order: str = "registered_desc",
    cursor: str | None = None,
    limit: int | None = None,
    now: datetime | None = None,
    steered: str | None = None,
) -> LedgerPage:
    """The ledger. `registered_desc` (default): newest first, keyset paging on
    (registered_at, id) - one swarm registers several calls in one transaction, so they
    share a timestamp and the id breaks the tie. `horizon_asc`: soonest horizon first,
    paging on (horizon_end, id) the same way (a session's calls all end at its close);
    without a `status` it lists open calls, which is what "maturing" means. A cursor is
    tied to the order that issued it. Raises rows.BadCursor."""
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    n = clamp(limit)
    if order not in ORDERS:
        raise HTTPException(status_code=422, detail=f"order must be one of {', '.join(ORDERS)}")
    by_horizon = order == "horizon_asc"
    if by_horizon and not status:
        status = "open"
    stmt = select(Prediction).where(*visible(cutoff))
    if status:
        if status not in STATUSES:
            raise HTTPException(
                status_code=422, detail=f"status must be one of {', '.join(STATUSES)}"
            )
        stmt = stmt.where(_status_clause(status, cutoff))
    if direction:
        if direction not in DIRECTIONS:
            raise HTTPException(
                status_code=422, detail=f"direction must be one of {', '.join(DIRECTIONS)}"
            )
        stmt = stmt.where(Prediction.direction == direction)
    if agent:
        stmt = stmt.where(Prediction.agent_id == _agent_id(session, agent))
    else:
        stmt = stmt.where(listed())
    if strategy:
        stmt = stmt.where(Prediction.strategy_id == _strategy_id(session, strategy))
    if symbol:
        stmt = stmt.where(
            Prediction.instrument_id.in_(
                select(Instrument.id).where(Instrument.symbol == symbol.strip().upper()[:64])
            )
        )
    if market:
        stmt = stmt.where(func.upper(Prediction.market) == market.strip().upper()[:40])
    if theme:
        try:
            theme_id = str(uuid.UUID(theme))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="theme must be a theme id") from exc
        stmt = stmt.where(Prediction.attrs["theme_id"].astext == theme_id)
    if (clause := _steered(steered)) is not None:
        stmt = stmt.where(clause)
    # A cursor of the other order would silently page the wrong way: each order's
    # cursors carry its mark and the other's are refused.
    if cursor and cursor.startswith(HORIZON_CURSOR) != by_horizon:
        raise BadCursor("this cursor belongs to the other order")
    at = decode_cursor(cursor[len(HORIZON_CURSOR) :] if cursor and by_horizon else cursor)
    if by_horizon:
        if at is not None:
            stmt = stmt.where(tuple_(Prediction.horizon_end, Prediction.id) > tuple_(*at))
        stmt = stmt.order_by(Prediction.horizon_end, Prediction.id)
    else:
        if at is not None:
            stmt = stmt.where(tuple_(Prediction.registered_at, Prediction.id) < tuple_(*at))
        stmt = stmt.order_by(Prediction.registered_at.desc(), Prediction.id.desc())
    rows = list(session.execute(stmt.limit(n + 1)).scalars())
    nxt = None
    if len(rows) > n:
        rows = rows[:n]
        nxt = (
            HORIZON_CURSOR + encode_cursor(rows[-1].horizon_end, rows[-1].id)
            if by_horizon
            else encode_cursor(rows[-1].registered_at, rows[-1].id)
        )
    return LedgerPage(
        items=ledger_rows(session, p, rows, cutoff, now), next_cursor=nxt, delayed_until=cutoff
    )


def facets(session: Session, p: Principal, now: datetime | None = None) -> CallFacets:
    """The values the ledger's filters can take, each with its number of calls: one
    GROUP BY over the live predictions the caller may read (about a thousand rows, a few
    milliseconds) and one count per status, so that statuses are the ones this caller
    reads under their plan's delay."""
    cutoff = visible_before(p, now)
    agents, strategies, markets, directions = {}, {}, {}, {}
    for agent_id, strategy_id, market, direction, n in session.execute(
        select(
            Prediction.agent_id,
            Prediction.strategy_id,
            func.upper(Prediction.market),
            Prediction.direction,
            func.count(),
        )
        .where(*visible(cutoff), listed())
        .group_by(
            Prediction.agent_id,
            Prediction.strategy_id,
            func.upper(Prediction.market),
            Prediction.direction,
        )
    ):
        for bucket, key in (
            (agents, agent_id),
            (strategies, strategy_id),
            (markets, market),
            (directions, direction),
        ):
            if key is not None and key != "":
                bucket[key] = bucket.get(key, 0) + int(n)
    agent_rows = {}
    if agents:
        agent_rows = {
            ident: (key, name)
            for ident, key, name in session.execute(
                select(Agent.id, Agent.key, Agent.name).where(Agent.id.in_(list(agents)))
            )
        }
    strategy_rows = {}
    if strategies:
        strategy_rows = {
            ident: (key, name)
            for ident, key, name in session.execute(
                select(Strategy.id, Strategy.key, Strategy.name).where(
                    Strategy.id.in_(list(strategies))
                )
            )
        }
    statuses = []
    for status in STATUSES:
        n = session.execute(
            select(func.count())
            .select_from(Prediction)
            .where(*visible(cutoff), listed(), _status_clause(status, cutoff))
        ).scalar_one()
        if n:
            statuses.append(Facet(key=status, label=status, n=int(n)))

    def named(counts: dict, names: dict) -> list[Facet]:
        out = [
            Facet(key=names[ident][0], label=names[ident][1] or names[ident][0], n=n)
            for ident, n in counts.items()
            if ident in names
        ]
        return sorted(out, key=lambda f: f.key)

    def plain(counts: dict, order: tuple = ()) -> list[Facet]:
        keys = [k for k in order if k in counts] or sorted(counts)
        return [Facet(key=k, label=k, n=counts[k]) for k in keys]

    return CallFacets(
        markets=plain(markets),
        agents=named(agents, agent_rows),
        strategies=named(strategies, strategy_rows),
        statuses=statuses,
        directions=plain(directions, DIRECTIONS),
        delayed_until=cutoff,
    )


def prediction_detail(
    session: Session, p: Principal, raw_id: str, now: datetime | None = None
) -> PredictionDetail:
    now = now or datetime.now(UTC)
    cutoff = visible_before(p, now)
    try:
        ident = uuid.UUID(raw_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="id must be a UUID") from exc
    pred = session.execute(
        select(Prediction).where(Prediction.id == ident, *visible(cutoff))
    ).scalar_one_or_none()
    if pred is None:
        raise HTTPException(status_code=404, detail="no such prediction")
    row = ledger_rows(session, p, [pred], cutoff, now)[0]
    attrs = pred.attrs or {}
    withheld: list[str] = []
    evidence: list[EventRef] = []
    if p.can_see("news"):
        stmt = (
            select(
                Event.id,
                Event.title,
                Event.occurred_at,
                Event.discovered_at,
                Event.importance,
                Event.triaged_at,
                Event.attrs["injection_flag"].astext.label("flag"),
            )
            .join(PredictionEvidence, PredictionEvidence.event_id == Event.id)
            .where(PredictionEvidence.prediction_id == pred.id)
            .order_by(Event.discovered_at.desc())
            .limit(50)
        )
        if cutoff is not None:
            stmt = stmt.where(Event.discovered_at <= cutoff)
        evidence = [
            EventRef(
                id=str(e.id),
                title=e.title,
                occurred_at=e.occurred_at,
                discovered_at=e.discovered_at,
                # Importance is triage's: not shown if the triage is newer than the delay.
                importance=_f(e.importance)
                if cutoff is None or (e.triaged_at is not None and e.triaged_at <= cutoff)
                else None,
                needs_human_review=e.flag == "true",  # a safety flag follows no delay
            )
            for e in session.execute(stmt)
        ]
    else:
        withheld.append("evidence events (section 'news')")
    outcome: dict[str, Any] = {}
    if row.status == "scored":
        keep = (
            "p_start",
            "p_end",
            "return_pct",
            "range_pct",
            "realized_direction",
            "hit",
            "magnitude_in_band",
            "scored_with",
        )
        outcome = {k: (pred.outcome or {}).get(k) for k in keep if k in (pred.outcome or {})}
    elif row.status == "matured":
        outcome = {"error": str((pred.outcome or {}).get("error") or "not scored")}
    return PredictionDetail(
        **row.model_dump(),
        horizon_start=pred.horizon_start,
        rationale=pred.rationale or "",
        falsifier=str(attrs.get("falsifier") or ""),
        base_rate_note=str(attrs.get("base_rate_note") or ""),
        evidence=evidence,
        outcome=outcome,
        withheld=withheld,
    )


# ---------------------------------------------------------------------- scoreboard
# Counting rows needs neither the registration extras nor the prose.
_LEAN = defer(Prediction.attrs), defer(Prediction.rationale), defer(Prediction.claim)


def _key_col(by: str):
    return {
        "agent": Prediction.agent_id,
        "strategy": Prediction.strategy_id,
        "skill_version": Prediction.skill_version_id,
    }[by]


def _names(session: Session, by: str) -> dict[Any, str]:
    if by == "skill_version":
        from sova.intelligence.scorer import skill_version_names

        return skill_version_names(session)
    model = Agent if by == "agent" else Strategy
    return dict(session.execute(select(model.id, model.key)).all())


def _skill_version_refs(session: Session) -> dict[str, tuple[SkillVersionRef, str | None]]:
    """ "<skill> v<n>" -> (the version, the agent whose calls record it) for by=skill_version."""
    from sova.api.v1.skill_review import ref
    from sova.intelligence.review_policy import SKILL_AGENTS

    out = {}
    for v, key in session.execute(
        select(SkillVersion, Skill.key).join(Skill, Skill.id == SkillVersion.skill_id)
    ):
        out[f"{key} v{v.version}"] = (ref(v, key), SKILL_AGENTS.get(key))
    return out


def _in_market(session: Session, rows: list[Prediction], market: str | None) -> list[Prediction]:
    """The scorer's market filter (`calibration_table`): the call's own label OR its
    instrument's calendar market."""
    from sova.intelligence.scorer import _instrument_markets, _market_labels

    labels = _market_labels(market)
    if not labels:
        return rows
    by_inst = _instrument_markets(session, rows)
    return [
        r
        for r in rows
        if (r.market or "").strip().upper() in labels
        or (by_inst.get(r.instrument_id) or "").upper() in labels
    ]


def _unscored_counts(
    session: Session,
    by: str,
    since: datetime | None,
    market: str | None,
    cutoff: datetime | None,
    steered: str | None = None,
) -> dict[str, dict[str, int]]:
    """key -> {open, unscorable, other} for the live calls that have no visible score,
    with the scoreboard's own filters."""
    stmt = select(Prediction).where(*visible(cutoff)).options(*_LEAN)
    if (clause := _steered(steered)) is not None:
        stmt = stmt.where(clause)
    if cutoff is None:
        stmt = stmt.where(Prediction.status != "scored")
    if since is not None:
        stmt = stmt.where(Prediction.registered_at >= since)
    rows = _in_market(session, list(session.execute(stmt).scalars()), market)
    names = _names(session, by)
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        status = seen_status(r, cutoff)
        if status == "scored":
            continue
        ident = getattr(r, _key_col(by).key)
        if ident is None:
            continue
        key = names.get(ident, str(ident))
        row = out.setdefault(key, {"open": 0, "unscorable": 0, "other": 0})
        row["open" if status == "open" else "unscorable" if status == "matured" else "other"] += 1
    return out


def _paired(
    session: Session,
    subject: uuid.UUID,
    baseline: uuid.UUID,
    since: datetime | None,
    market: str | None,
    cutoff: datetime | None,
    steered: str | None = None,
) -> PairedDiff | None:
    """Subject Brier minus baseline Brier on the calls both scored (same instrument,
    same horizon end), summarised by `forecast_eval.paired_summary`. The rows are the
    ones `calibration_table` counts under the same filters; `steered` narrows the
    subject's calls only (a code baseline is never shown notes)."""
    from sova.intelligence.scorer import record_clause

    clause = _steered(steered)
    who = Prediction.agent_id.in_((subject, baseline))
    if clause is not None:
        who = or_(Prediction.agent_id == baseline, and_(Prediction.agent_id == subject, clause))
    stmt = (
        select(Prediction)
        .where(
            *visible(cutoff),
            Prediction.status == "scored",
            Prediction.brier.is_not(None),
            Prediction.instrument_id.is_not(None),
            record_clause(session),
            who,
        )
        .options(*_LEAN)
    )
    if cutoff is not None:
        stmt = stmt.where(Prediction.scored_at <= cutoff, Prediction.horizon_end <= cutoff)
    if since is not None:
        stmt = stmt.where(Prediction.registered_at >= since)
    seen: dict[tuple, dict[uuid.UUID, float]] = {}
    for r in _in_market(session, list(session.execute(stmt).scalars()), market):
        seen.setdefault((r.instrument_id, r.horizon_end), {})[r.agent_id] = float(r.brier)
    diffs = [
        pair[subject] - pair[baseline]
        for _, pair in sorted(seen.items(), key=lambda kv: (kv[0][1], str(kv[0][0])))
        if subject in pair and baseline in pair
    ]
    if not diffs:
        return None
    return PairedDiff(**_summary(tuple(diffs)))


# Below this many pairs a bootstrap interval says nothing (one pair gives an "interval"
# of a single point): the mean is shown, the interval is not.
MIN_PAIRS = 10


@lru_cache(maxsize=64)
def _summary(diffs: tuple[float, ...]) -> dict[str, Any]:
    """`paired_summary` of these differences; no interval below MIN_PAIRS pairs. Its
    bootstrap draws 2,000 resamples (a fixed seed, so the answer for the same
    differences never changes): about 0.1 s for 150 pairs, paid once per new score
    instead of on every read."""
    from sova.intelligence.forecast_eval import paired_summary

    return paired_summary(list(diffs), with_ci=len(diffs) >= MIN_PAIRS)


def comparison_of(paired: PairedDiff | None) -> str:
    if paired is None:
        return "unpaired"
    return "paired" if paired.n >= MIN_PAIRS else "too_few"


def _scored_sessions(
    session: Session,
    agent_id: uuid.UUID,
    cutoff: datetime | None,
    since: datetime | None = None,
) -> int:
    """Distinct sessions (`attrs.session_date`) on which the agent has a scored call,
    counting calls registered from `since` only."""
    from sova.intelligence.scorer import record_clause

    stmt = select(func.count(func.distinct(Prediction.attrs["session_date"].astext))).where(
        *visible(cutoff),
        Prediction.agent_id == agent_id,
        Prediction.status == "scored",
        record_clause(session),
    )
    if since is not None:
        stmt = stmt.where(Prediction.registered_at >= since)
    if cutoff is not None:
        stmt = stmt.where(Prediction.scored_at <= cutoff)
    return int(session.execute(stmt).scalar_one() or 0)


def _evidence(
    session: Session,
    key: str,
    by: str,
    scored: int,
    agent_ids: dict[str, uuid.UUID],
    since_tables: dict[datetime, dict[str, int]],
    cutoff: datetime | None,
) -> CallEvidence:
    rule = EVIDENCE.get(key) if by == "agent" else None
    if rule is None:
        return CallEvidence(
            ledger=None,
            scored=scored,
            needed=None,
            unit="scored calls",
            ready=None,
            text=f"{scored} scored; no threshold set",
        )
    if rule.unit == "scored sessions":
        have = (
            _scored_sessions(session, agent_ids[key], cutoff, rule.since) if key in agent_ids else 0
        )
    else:
        have = since_tables.get(rule.since, {}).get(key, 0) if rule.since else scored
    tail = f"; calls registered from {rule.since:%Y-%m-%d}" if rule.since else ""
    return CallEvidence(
        ledger=rule.ledger,
        scored=have,
        needed=rule.needed,
        unit=rule.unit,  # type: ignore[arg-type]
        since=rule.since,
        ready=have >= rule.needed,
        text=(
            f"{have} of {rule.needed} {rule.unit} needed"
            if have < rule.needed
            else f"{have} {rule.unit}: the {rule.needed} needed are in"
        )
        + f" (ledger {rule.ledger}{tail})",
    )


def _followed(
    session: Session, p: Principal, since: datetime | None, now: datetime, notes: list[str]
) -> dict[str, FollowedPnl]:
    """agent -> paper P&L of its followed calls, from `call_follower.follow_report` on the
    caller's portfolio. Empty (with a note) when the caller has no `positions` section or
    no portfolio, or the report cannot be built."""
    from sova.strategies import call_follower as cf

    if not p.can_see("positions"):
        notes.append("paper P&L of followed calls needs the 'positions' section")
        return {}
    if not p.portfolio_ids:
        return {}
    portfolio = (
        session.execute(
            select(Portfolio)
            .where(Portfolio.id.in_(p.portfolio_ids))
            .order_by(Portfolio.created_at)
        )
        .scalars()
        .first()
    )
    if portfolio is None:
        return {}
    try:
        # In a savepoint: a statement that fails inside the report would otherwise leave
        # the request's transaction aborted and take the scores down with it.
        with session.begin_nested():
            report = cf.report_for(session, portfolio, since=since, now=now)
    except Exception as exc:  # noqa: BLE001 - a missing FX or bar must not hide the scores
        notes.append(f"paper P&L of followed calls is unavailable ({type(exc).__name__})")
        return {}
    base = report["base_currency"]
    out = {}
    for a in report["agents"]:
        if not a["calls"]:
            continue
        out[a["agent"]] = FollowedPnl(
            calls=int(a["calls"]),
            followed=int(a["followed"]),
            open=int(a["open"]),
            closed=int(a["closed"]),
            wins=int(a["wins"]),
            invested=money(p, a["invested"], base),
            net=money(p, a["net"], base),
            net_ref=money(p, a["net_ref"], base),
            return_pct=_round(a["return_pct"]),
            return_pct_ref=_round(a["return_pct_ref"]),
        )
    notes.append(
        "net = at the simulator's fills, net of fees; net_ref = the same trades with each "
        "entry re-priced at the first session open after the call (`sova calls report`)"
    )
    return out


def _round(value: Decimal | float | None) -> float | None:
    return round(float(value), 2) if value is not None else None


def scoreboard(
    session: Session,
    p: Principal,
    by: str = "agent",
    since: datetime | None = None,
    market: str | None = None,
    now: datetime | None = None,
    steered: str | None = None,
) -> ScoreboardOut:
    """`steered` (`all` | `only` | `none`, P5 M4): the calls made with owner notes in the
    prompt, or without them. `steered_n` per row counts the steered scored calls whatever
    the filter, so a score that rests on notes is never mistaken for the agent's own."""
    from sova.intelligence.scorer import calibration_table

    now = now or datetime.now(UTC)
    since = _aware(since)
    market = (market or "").strip().upper()[:40] or None
    cutoff = visible_before(p, now)
    _steered(steered)
    table = {
        r[by]: r
        for r in calibration_table(
            session, group_by=by, as_of=cutoff, market=market, since=since, steered=steered
        )
        if r[by]
    }
    steered_n = {
        r[by]: int(r["n"])
        for r in calibration_table(
            session, group_by=by, as_of=cutoff, market=market, since=since, steered="only"
        )
        if r[by]
    }
    unscored = _unscored_counts(session, by, since, market, cutoff, steered)
    notes: list[str] = []
    agent_ids: dict[str, uuid.UUID] = {}
    followed: dict[str, FollowedPnl] = {}
    since_tables: dict[datetime, dict[str, int]] = {}
    if by == "agent":
        agent_ids = {key: ident for ident, key in _names(session, "agent").items()}
        if cutoff is None:
            followed = _followed(session, p, since, now, notes)
        else:
            # The follower's trades are live rows: its P&L by agent would show how calls
            # the caller may not read yet are doing.
            notes.append("paper P&L of followed calls is not shown under this plan's delay")
        for rule in EVIDENCE.values():
            if rule.since is not None and rule.since not in since_tables:
                since_tables[rule.since] = {
                    r["agent"]: r["n"]
                    for r in calibration_table(
                        session, group_by="agent", as_of=cutoff, since=rule.since
                    )
                    if r["agent"]
                }
    elif by == "skill_version":
        notes.append(
            "one row per skill version the calls record (the role skill of the agent that "
            "made them); compare a version on trial with the one it replaced. Calls made "
            "before versions were recorded are not in any row"
        )
    else:
        notes.append(
            "code baselines and the paper P&L of followed calls are per agent: see by=agent. "
            "null_buy_hold and null_random are return baselines of the backtests, not "
            "callers; they are on each strategy's Backtests tab"
        )
    versions = _skill_version_refs(session) if by == "skill_version" else {}
    baseline_of = {b: subject for subject, group in BASELINES.items() for b in group}
    retired = (
        set(session.execute(select(Agent.key).where(Agent.is_active.is_(False))).scalars())
        if by == "agent"
        else set()
    )
    rows = []
    for key in sorted((set(table) | set(unscored)) - retired):
        stats = table.get(key)
        counts = unscored.get(key, {})
        scored = int(stats["n"]) if stats else 0
        beside = []
        for other in BASELINES.get(key, ()) if by == "agent" else ():
            theirs = table.get(other)
            paired = None
            if key in agent_ids and other in agent_ids:
                paired = _paired(
                    session, agent_ids[key], agent_ids[other], since, market, cutoff, steered
                )
            beside.append(
                BaselineStat(
                    key=other,
                    label=BASELINE_LABELS.get(other, other),
                    scored=int(theirs["n"]) if theirs else 0,
                    hit_rate=theirs["hit_rate"] if theirs else None,
                    brier=theirs["mean_brier"] if theirs else None,
                    mean_confidence=theirs["mean_confidence"] if theirs else None,
                    comparison=comparison_of(paired),  # type: ignore[arg-type]
                    paired=paired,
                )
            )
        rows.append(
            ScoreboardRow(
                key=key,
                is_baseline=by == "agent" and key in baseline_of,
                baseline_of=baseline_of.get(key) if by == "agent" else None,
                scored=scored,
                hit_rate=stats["hit_rate"] if stats else None,
                brier=stats["mean_brier"] if stats else None,
                mean_confidence=stats["mean_confidence"] if stats else None,
                open=counts.get("open", 0),
                unscorable=counts.get("unscorable", 0),
                other=counts.get("other", 0),
                baselines=beside,
                followed=followed.get(key),
                evidence=_evidence(session, key, by, scored, agent_ids, since_tables, cutoff),
                steered_n=steered_n.get(key, 0),
                skill_version=versions[key][0] if key in versions else None,
                agent=versions[key][1] if key in versions else None,
            )
        )
    rows.sort(key=lambda r: (r.brier is None, r.brier if r.brier is not None else 0.0, r.key))
    if cutoff is not None:
        notes.append("this plan reads calls with a delay: later calls and scores are not counted")
    if steered in ("only", "none"):
        notes.append(
            "evidence thresholds and the paper P&L of followed calls count every call, "
            "whatever the owner-notes filter"
        )
    return ScoreboardOut(
        by=by,  # type: ignore[arg-type]
        as_of=now,
        since=since,
        market=market,
        reference_brier=REFERENCE_BRIER,
        reference_note=REFERENCE_NOTE,
        rows=rows,
        delayed_until=cutoff,
        notes=notes,
        steered=steered or "all",  # type: ignore[arg-type]
    )


def calibration(
    session: Session,
    p: Principal,
    agent: str | None = None,
    strategy: str | None = None,
    since: datetime | None = None,
    market: str | None = None,
    now: datetime | None = None,
    steered: str | None = None,
) -> CalibrationOut:
    """One row of `calibration_table`: the reliability bins of an agent or a strategy,
    of every call or (`steered`) of those made with or without owner notes."""
    from sova.intelligence.scorer import calibration_table

    if bool(agent) == bool(strategy):
        raise HTTPException(status_code=422, detail="give exactly one of agent or strategy")
    by = "agent" if agent else "strategy"
    key = agent or strategy or ""
    # 404 for a key that names nothing, before any number is computed.
    _agent_id(session, key) if agent else _strategy_id(session, key)
    since = _aware(since)
    market = (market or "").strip().upper()[:40] or None
    cutoff = visible_before(p, now)
    _steered(steered)
    stats = next(
        (
            r
            for r in calibration_table(
                session, group_by=by, as_of=cutoff, market=market, since=since, steered=steered
            )
            if r[by] == key
        ),
        None,
    )
    return CalibrationOut(
        by=by,  # type: ignore[arg-type]
        key=key,
        since=since,
        market=market,
        scored=int(stats["n"]) if stats else 0,
        hit_rate=stats["hit_rate"] if stats else None,
        brier=stats["mean_brier"] if stats else None,
        mean_confidence=stats["mean_confidence"] if stats else None,
        bins=[CalibrationBin(**b) for b in stats["reliability"]] if stats else [],
        reference_brier=REFERENCE_BRIER,
        delayed_until=cutoff,
        steered=steered or "all",  # type: ignore[arg-type]
    )
