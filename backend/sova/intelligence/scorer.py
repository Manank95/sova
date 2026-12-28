"""Retrospection scorer: matures predictions past horizon_end, measures what
actually happened from bars, scores hit/miss + Brier, and builds calibration
tables per agent/strategy. Deterministic — no LLM anywhere in scoring."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, not_, or_, select, true
from sqlalchemy.orm import Session, defer

from sova.knowledge import calendar as mcal
from sova.models import Agent, Bar, Instrument, Prediction, Strategy
from sova.services import audit

log = logging.getLogger(__name__)

NEUTRAL_BAND_PCT = 0.5  # |move| below this counts as 'neutral' unless a magnitude band is given
# Wait this long after horizon_end before declaring a prediction unscorable (daily
# bars land hours after the close; weekends/holidays add up to two days).
SCORING_GRACE = timedelta(hours=60)


@dataclass
class ScoreReport:
    matured: int = 0
    scored: int = 0
    hits: int = 0
    unscorable: int = 0
    pending: int = 0  # matured but inside SCORING_GRACE with no bar yet
    mean_brier: float | None = None
    details: list[dict] = field(default_factory=list)


def _bars_with_close(
    session: Session, instrument_id, market: str, start: datetime, end: datetime, timeframe="1d"
) -> list[tuple[datetime, Bar]]:
    """Bars whose *session close* could fall in [start, end], as (close_time, bar).
    Daily bars are stamped at session start (B11), so fetch a few days early."""
    rows = (
        session.execute(
            select(Bar)
            .where(
                Bar.instrument_id == instrument_id,
                Bar.timeframe == timeframe,
                Bar.ts >= start - timedelta(days=6),
                Bar.ts <= end,
            )
            .order_by(Bar.ts)
        )
        .scalars()
        .all()
    )
    return [(mcal.bar_close_time(market, b.ts), b) for b in rows]


def _close_on_or_before(bars: list[tuple[datetime, Bar]], ts: datetime) -> Decimal | None:
    """Last close that was KNOWN at `ts` (session close <= ts), not last bar stamped <= ts."""
    known = [b for close, b in bars if close <= ts]
    return known[-1].close if known else None


def _range_between(bars: list[tuple[datetime, Bar]], start: datetime, end: datetime):
    inside = [b for close, b in bars if start < close <= end]
    if not inside:
        return None, None
    return max(b.high for b in inside), min(b.low for b in inside)


def realized_direction(ret_pct: float, neutral_band: float) -> str:
    if ret_pct > neutral_band:
        return "up"
    if ret_pct < -neutral_band:
        return "down"
    return "neutral"


def _score_window(session: Session, pred: Prediction, window: dict, chain=None) -> dict | None:
    """A call about hours inside one session (`attrs.score_window`: {timeframe, from, to}):
    the move between the closes at its two edges. A price counts only when its bar closed at
    the edge or in the two bars before it, so a feed gap leaves the call unscored instead of
    measuring other hours. No neutral band: any move is up or down, and none is a miss."""
    from sova.execution.intraday import timeframe_span

    tf = str(window["timeframe"])
    start, end = (datetime.fromisoformat(window[k]) for k in ("from", "to"))
    span = timeframe_span(tf)

    def bars() -> list[Bar]:
        return list(
            session.execute(
                select(Bar)
                .where(
                    Bar.instrument_id == pred.instrument_id,
                    Bar.timeframe == tf,
                    Bar.ts >= start - 3 * span,
                    Bar.ts <= end - span,
                )
                .order_by(Bar.ts)
            ).scalars()
        )

    def at(rows: list[Bar], edge: datetime) -> Decimal | None:
        near = [b for b in rows if edge - 3 * span <= b.ts <= edge - span]
        return near[-1].close if near else None

    rows = bars()
    if (at(rows, start) is None or at(rows, end) is None) and chain is not None:
        try:
            from sova.ingestion.marketdata.service import upsert_bars

            inst = session.get(Instrument, pred.instrument_id)
            fetched = chain.get_bars(
                inst.symbol, tf, start - 3 * span, end, asset_class=inst.asset_class
            )
            upsert_bars(session, inst, tf, fetched, chain.last_source or "?")
            rows = bars()
        except Exception as exc:
            log.info("could not backfill %s bars: %s", tf, exc)
    p0, p1 = at(rows, start), at(rows, end)
    if not p0 or p1 is None:
        return None
    inside = [b for b in rows if b.ts >= start]
    ret_pct = float((p1 - p0) / p0 * 100)
    realized = realized_direction(ret_pct, 0.0)
    hit = realized == pred.direction
    top = float(pred.magnitude_max_pct) if pred.magnitude_max_pct is not None else None
    return {
        "p_start": float(p0),
        "p_end": float(p1),
        "return_pct": round(ret_pct, 4),
        "range_pct": round(
            float((max(b.high for b in inside) - min(b.low for b in inside)) / p0 * 100), 4
        )
        if inside
        else None,
        "realized_direction": realized,
        "hit": hit,
        "magnitude_in_band": abs(ret_pct) <= top if top is not None else None,
        "brier": round((float(pred.confidence) - (1.0 if hit else 0.0)) ** 2, 5),
        "scored_with": f"{tf} bars, {start.isoformat()} to {end.isoformat()}",
    }


def score_prediction(session: Session, pred: Prediction, chain=None) -> dict | None:
    """Compute the outcome dict for one matured prediction, or None if unscorable."""
    if pred.instrument_id is None:
        return None  # entity-level predictions are scored via linked instruments in P3
    if window := (pred.attrs or {}).get("score_window"):
        return _score_window(session, pred, window, chain)
    start_ts = pred.horizon_start or pred.as_of or pred.registered_at
    end_ts = pred.horizon_end
    inst = session.get(Instrument, pred.instrument_id)
    market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange or "")
    bars = _bars_with_close(session, pred.instrument_id, market, start_ts, end_ts)
    p0 = _close_on_or_before(bars, start_ts)
    p1 = _close_on_or_before(bars, end_ts)
    # Backfill when the baseline/end close is missing OR when no bar closes inside the
    # horizon: a stale table (last bar before horizon_start) makes p1 == p0 and would
    # otherwise skip the fetch and declare the prediction unscorable (live run 2026-10-11:
    # USO/BNO bars ended 09-18, horizons ran 09-19..09-23).
    hi0, lo0 = _range_between(bars, start_ts, end_ts)
    if (p0 is None or p1 is None or hi0 is None) and chain is not None:
        try:
            from sova.ingestion.marketdata.service import upsert_bars

            fetched = chain.get_bars(
                inst.symbol,
                "1d",
                start_ts - timedelta(days=7),
                end_ts + timedelta(days=1),
                asset_class=inst.asset_class,
            )
            upsert_bars(session, inst, "1d", fetched, chain.last_source or "?")
            bars = _bars_with_close(session, pred.instrument_id, market, start_ts, end_ts)
            p0 = _close_on_or_before(bars, start_ts)
            p1 = _close_on_or_before(bars, end_ts)
        except Exception as exc:
            log.info("could not backfill bars for %s: %s", inst.symbol, exc)
    if p0 is None or p1 is None or p0 == 0:
        return None
    hi, lo = _range_between(bars, start_ts, end_ts)
    if hi is None or lo is None:
        return None  # no bar inside the horizon: stale closes would fake a 'neutral' outcome
    ret_pct = float((p1 - p0) / p0 * 100)
    range_pct = float((hi - lo) / p0 * 100) if hi is not None and lo is not None else None

    band = float(pred.magnitude_min_pct) if pred.magnitude_min_pct is not None else NEUTRAL_BAND_PCT
    realized = realized_direction(ret_pct, band)
    if pred.direction == "volatile":
        hit = range_pct is not None and range_pct >= band
    else:
        hit = realized == pred.direction
    in_band = None
    if pred.magnitude_min_pct is not None or pred.magnitude_max_pct is not None:
        lo_b = float(pred.magnitude_min_pct) if pred.magnitude_min_pct is not None else 0.0
        hi_b = float(pred.magnitude_max_pct) if pred.magnitude_max_pct is not None else float("inf")
        in_band = lo_b <= abs(ret_pct) <= hi_b
    conf = float(pred.confidence)
    brier = (conf - (1.0 if hit else 0.0)) ** 2
    return {
        "p_start": float(p0),
        "p_end": float(p1),
        "return_pct": round(ret_pct, 4),
        "range_pct": round(range_pct, 4) if range_pct is not None else None,
        "realized_direction": realized,
        "hit": hit,
        "magnitude_in_band": in_band,
        "brier": round(brier, 5),
        "scored_with": "1d bars (session-close aware)",
    }


def score_matured(
    session: Session, chain=None, now: datetime | None = None, limit: int = 200
) -> ScoreReport:
    now = now or datetime.now(UTC)
    report = ScoreReport()
    preds = (
        session.execute(
            select(Prediction)
            .where(Prediction.status.in_(("open", "matured")), Prediction.horizon_end <= now)
            .order_by(Prediction.horizon_end)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    briers = []
    for pred in preds:
        outcome = score_prediction(session, pred, chain)
        if outcome is None and now < pred.horizon_end + SCORING_GRACE:
            # The session containing horizon_end may not have printed its daily bar yet
            # (a Saturday-morning swarm with a 48h horizon matures Monday 09:00 UTC, before
            # Monday's bar exists). Leave it open and retry on the next scoring pass.
            report.pending += 1
            continue
        report.matured += 1
        if outcome is None:
            pred.status = "matured"
            pred.outcome = {
                **pred.outcome,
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
            actor_id="intelligence.scorer",
            action="prediction.scored",
            object_type="prediction",
            object_id=str(pred.id),
            after=outcome,
        )
    if briers:
        report.mean_brier = round(sum(briers) / len(briers), 5)
    return report


def _market_labels(market: str | Iterable[str] | None) -> set[str]:
    if market is None:
        return set()
    items = [market] if isinstance(market, str) else list(market)
    return {str(m).strip().upper() for m in items if m and str(m).strip()}


def _instrument_markets(session: Session, rows: list[Prediction]) -> dict:
    """instrument_id -> calendar market key (`calendar.market_for`) for the rows' instruments."""
    ids = {p.instrument_id for p in rows if p.instrument_id is not None}
    if not ids:
        return {}
    insts = session.execute(select(Instrument).where(Instrument.id.in_(ids))).scalars().all()
    return {i.id: mcal.market_for(i.symbol, i.asset_class, i.exchange or "") for i in insts}


STEERED_KEY = "memory_ids"  # in Prediction.attrs: the owner notes the call's model was shown


def steered_clause(steered: str | None):
    """The SQL filter for `steered` (P5 M4): `only` the calls whose model call was shown
    owner notes (`attrs.memory_ids` a non-empty list), `none` the others (a missing key or
    a JSON null included); None or `all`
    filters nothing (returns None). Raises ValueError for anything else."""
    if not steered or steered == "all":
        return None
    if steered not in ("only", "none"):
        raise ValueError("steered must be all, only or none")
    # A non-empty JSON array, as `is_steered` reads it. COALESCE: a missing key (SQL NULL)
    # or a JSON null must be False, not NULL, or the row would be in neither `only` nor
    # `none`.
    ids = Prediction.attrs[STEERED_KEY]
    has = func.coalesce(and_(func.jsonb_typeof(ids) == "array", ids.astext != "[]"), False)
    return has if steered == "only" else not_(has)


def record_clause(session: Session):
    """Calls that count toward a record. An agent whose question changed names the kind of
    call its record is about (`agents.config.record_kind`, matched with `attrs.claim_kind`):
    its older calls stay stored and scored, and are not averaged with the new ones. True for
    every call when no agent has one."""
    kinds = session.execute(
        select(Agent.id, Agent.config["record_kind"].astext).where(
            Agent.config.has_key("record_kind")
        )
    ).all()
    return and_(
        true(),
        *(
            or_(
                Prediction.agent_id.is_distinct_from(ident),
                func.coalesce(Prediction.attrs["claim_kind"].astext, "") == kind,
            )
            for ident, kind in kinds
        ),
    )


def is_steered(attrs: dict | None) -> bool:
    return bool((attrs or {}).get(STEERED_KEY))


def skill_version_names(session: Session) -> dict:
    """skill_version id -> "<skill key> v<version>" (the scoreboard's by=skill_version key)."""
    from sova.models import Skill, SkillVersion

    return {
        ident: f"{key} v{version}"
        for ident, key, version in session.execute(
            select(SkillVersion.id, Skill.key, SkillVersion.version).join(
                Skill, Skill.id == SkillVersion.skill_id
            )
        )
    }


def calibration_table(
    session: Session,
    group_by: str = "agent",
    mode: str | None = "live",
    as_of: datetime | None = None,
    market: str | Iterable[str] | None = None,
    since: datetime | None = None,
    steered: str | None = None,
) -> list[dict]:
    """Per-agent (or per-strategy) calibration: n, hit rate, mean Brier, mean confidence,
    plus a 5-bucket reliability curve. Allocation uses THIS, never self-reported confidence.

    `as_of` makes the table point-in-time: only predictions whose horizon had ended AND
    whose score had been written by `as_of` (`scored_at <= as_of`) count, so a backtest at
    `ctx.now` cannot size with outcomes that were scored later. None keeps every scored row
    (the live tables and the allocator).

    `market` (a label or a list of labels, case-insensitive) restricts the table to
    predictions whose `market` label OR whose instrument's calendar market
    (`calendar.market_for`: US, CME_ENERGY, FX, CRYPTO, NSE, ...) is in the set, so a
    synthesizer well calibrated on FX is not credited on crude. None means all markets.

    `since` keeps only predictions REGISTERED at or after it (the dashboard scoreboard's
    window, and the ledger's "re-measure on calls registered from ..." judgments).

    `steered` (`all` | `only` | `none`, P5 M4): only the calls made with owner notes in
    the prompt, or only those without (`steered_clause`). None counts every call; the
    allocator passes nothing and keeps doing so."""
    key_col = {
        "agent": Prediction.agent_id,
        "strategy": Prediction.strategy_id,
        "skill_version": Prediction.skill_version_id,  # P5 M5: a skill version's trial
    }[group_by]
    # The table reads the outcome, the confidence and the Brier; the registration extras
    # (forecast quantile paths, rationales) are large and not needed, so they stay unread.
    stmt = (
        select(Prediction)
        .where(Prediction.status == "scored", record_clause(session))
        .options(defer(Prediction.attrs), defer(Prediction.rationale), defer(Prediction.claim))
    )
    if mode:
        stmt = stmt.where(Prediction.mode == mode)
    if as_of is not None:
        stmt = stmt.where(Prediction.scored_at <= as_of, Prediction.horizon_end <= as_of)
    if since is not None:
        stmt = stmt.where(Prediction.registered_at >= since)
    if (clause := steered_clause(steered)) is not None:
        stmt = stmt.where(clause)
    rows = list(session.execute(stmt).scalars().all())
    labels = _market_labels(market)
    if labels:
        by_inst = _instrument_markets(session, rows)
        rows = [
            p
            for p in rows
            if (p.market or "").strip().upper() in labels
            or (by_inst.get(p.instrument_id) or "").upper() in labels
        ]
    groups: dict = {}
    for p in rows:
        k = getattr(p, key_col.key)
        g = groups.setdefault(
            k, {"n": 0, "hits": 0, "brier_sum": 0.0, "conf_sum": 0.0, "buckets": {}}
        )
        hit = bool(p.outcome.get("hit"))
        conf = float(p.confidence)
        g["n"] += 1
        g["hits"] += 1 if hit else 0
        g["brier_sum"] += float(p.brier or 0)
        g["conf_sum"] += conf
        b = min(int(conf * 5), 4)  # 0.0-0.2, ..., 0.8-1.0
        bucket = g["buckets"].setdefault(b, {"n": 0, "hits": 0, "conf_sum": 0.0})
        bucket["n"] += 1
        bucket["hits"] += 1 if hit else 0
        bucket["conf_sum"] += conf
    names = {}
    if group_by == "agent":
        names = {a.id: a.key for a in session.execute(select(Agent)).scalars()}
    elif group_by == "skill_version":
        names = skill_version_names(session)
    else:
        names = {s.id: s.key for s in session.execute(select(Strategy)).scalars()}
    out = []
    for k, g in groups.items():
        out.append(
            {
                group_by: names.get(k, str(k) if k else None),
                "n": g["n"],
                "hit_rate": round(g["hits"] / g["n"], 4),
                "mean_brier": round(g["brier_sum"] / g["n"], 5),
                "mean_confidence": round(g["conf_sum"] / g["n"], 4),
                "reliability": [
                    {
                        "bucket": f"{b / 5:.1f}-{(b + 1) / 5:.1f}",
                        "n": v["n"],
                        "predicted": round(v["conf_sum"] / v["n"], 3),
                        "observed": round(v["hits"] / v["n"], 3),
                    }
                    for b, v in sorted(g["buckets"].items())
                ],
            }
        )
    out.sort(key=lambda r: r["mean_brier"])
    return out
