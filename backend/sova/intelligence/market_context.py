"""Price and track-record context for the research swarm's pack.

Until 2026-11-21 the swarm pack carried no prices at all: roles quoted levels from model
memory ("Brent $75.40" on a day the stored close was $98, "gold $2,035" at $4,075) and had
nothing to run `priced_in_check` against, so it called Brent up nine times while Brent fell
from 117 to 92. It also had no memory of its own calls on the same story (lessons/0021).

Two sections, both built from the database only (no network, no LLM):

- `snapshot_lines`: per in-scope instrument, the last stored daily close with its session
  date, 1/5/20-session changes, the 20-session range and daily volatility. Only bars whose
  session had closed at `as_of` (or now, live) are used.
- `recent_call_lines`: the swarm's own predictions on in-scope instruments over the last
  week, with outcomes once scored. Live mode only: under retrodiction the live ledger is
  the future.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.knowledge import calendar as mcal
from sova.models import Agent, Bar, Event, Instrument, Prediction, PredictionEvidence

SNAPSHOT_LOOKBACK_DAYS = 45
STALE_AFTER_DAYS = 5
RECENT_CALL_DAYS = 7
MAX_RECENT_CALLS = 30
SWARM_AGENT_KEY = "research.synthesizer"


def _pct(a: float, b: float) -> float:
    return (a / b - 1.0) * 100.0 if b else 0.0


def _fmt(x: float) -> str:
    return f"{x:,.2f}" if abs(x) >= 10 else f"{x:.4f}"  # FX pairs need the pips


def snapshot_lines(
    session: Session, instruments: list[Instrument], as_of: datetime | None = None
) -> list[str]:
    """One line per instrument that has stored daily bars; instruments without bars are
    listed together at the end so the model knows it has no level for them."""
    base = as_of or datetime.now(UTC)
    if not instruments:
        return []
    by_id = {i.id: i for i in instruments}
    rows = session.execute(
        select(Bar.instrument_id, Bar.ts, Bar.close)
        .where(
            Bar.instrument_id.in_(list(by_id)),
            Bar.timeframe == "1d",
            Bar.ts >= base - timedelta(days=SNAPSHOT_LOOKBACK_DAYS),
            Bar.ts <= base,
        )
        .order_by(Bar.instrument_id, Bar.ts)
    ).all()
    series: dict = defaultdict(list)
    for inst_id, ts, close in rows:
        inst = by_id[inst_id]
        market = mcal.market_for(inst.symbol, inst.asset_class, inst.exchange or "")
        closed_at = mcal.bar_close_time(market, ts)
        # Live and retrodiction alike: a bar whose session has not closed at `base` is
        # not a close. Live, the 24/7 daily bar of the current UTC day is still forming
        # (at 02:05 its "1d change" would be a two-hour move).
        if closed_at > base:
            continue
        series[inst_id].append((closed_at, float(close)))

    lines, missing = [], []
    for inst in instruments:
        bars = series.get(inst.id) or []
        if len(bars) < 2:
            missing.append(inst.symbol)
            continue
        closes = [c for _, c in bars]
        last_ts, last = bars[-1]
        # the session date, from the close time (India bars are stamped 18:30 UTC the day
        # before; a 24/7 bar closes at the next UTC midnight)
        session_day = (last_ts - timedelta(seconds=1)).date().isoformat()
        parts = [f"- {inst.symbol}: last close {_fmt(last)} ({session_day})"]
        for n, label in ((1, "1d"), (5, "5d"), (20, "20d")):
            if len(closes) > n:
                parts.append(f"{label} {_pct(last, closes[-1 - n]):+.1f}%")
        window = closes[-21:]
        if len(window) >= 6:
            rets = [_pct(b, a) for a, b in zip(window, window[1:], strict=False)]
            parts.append(f"20d range {_fmt(min(window))}-{_fmt(max(window))}")
            parts.append(f"daily vol {statistics.pstdev(rets):.1f}%")
        if (base - last_ts).days > STALE_AFTER_DAYS:
            parts.append("STALE: do not anchor on this level")
        lines.append(" | ".join(parts))
    if missing:
        lines.append(f"- no stored daily bars (quote no level): {', '.join(sorted(missing))}")
    return lines


def recent_call_lines(
    session: Session,
    instruments: list[Instrument],
    as_of: datetime | None = None,
    days: int = RECENT_CALL_DAYS,
) -> list[str]:
    """The swarm's own live predictions on in-scope instruments in the last `days`:
    a per-symbol tally first, then the individual calls, newest first."""
    if as_of is not None or not instruments:
        return []
    now = datetime.now(UTC)
    by_id = {i.id: i.symbol for i in instruments}
    rows = (
        session.execute(
            select(Prediction)
            .join(Agent, Agent.id == Prediction.agent_id)
            .where(
                Agent.key == SWARM_AGENT_KEY,
                Prediction.mode == "live",
                Prediction.instrument_id.in_(list(by_id)),
                Prediction.registered_at >= now - timedelta(days=days),
            )
            .order_by(Prediction.registered_at.desc())
        )
        .scalars()
        .all()
    )
    if not rows:
        return []
    # the trigger each call was made on, so "same storyline" is something the reader can see
    triggers: dict = {}
    for pid, title in session.execute(
        select(PredictionEvidence.prediction_id, Event.title)
        .join(Event, Event.id == PredictionEvidence.event_id)
        .where(
            PredictionEvidence.prediction_id.in_([p.id for p in rows]),
            Event.created_by_kind == "system",
        )
    ).all():
        triggers.setdefault(pid, title)
    tally: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    calls = []
    for p in rows:
        sym = by_id[p.instrument_id]
        out = p.outcome or {}
        t = tally[sym]
        t[p.direction] += 1
        if p.status == "scored":
            t["scored"] += 1
            t["hits"] += 1 if out.get("hit") else 0
            ret = out.get("return_pct")
            verdict = ("HIT" if out.get("hit") else "MISS") + (
                f" (realized {float(ret):+.2f}%)" if ret is not None else ""
            )
        else:
            verdict = p.status
        band = (
            f" {float(p.magnitude_min_pct):g}-{float(p.magnitude_max_pct):g}%"
            if p.magnitude_min_pct is not None and p.magnitude_max_pct is not None
            else ""
        )
        calls.append(
            f"- {p.registered_at.date().isoformat()} {sym} {p.direction}{band} "
            f"conf {float(p.confidence):.2f} until {p.horizon_end.date().isoformat()}: {verdict}"
            + (f" | trigger: {triggers[p.id][:90]}" if p.id in triggers else "")
        )
    lines = []
    for sym in sorted(tally, key=lambda s: -sum(tally[s][d] for d in ("up", "down", "neutral"))):
        t = tally[sym]
        n = sum(v for k, v in t.items() if k not in ("scored", "hits"))
        dirs = ", ".join(f"{t[d]} {d}" for d in ("up", "down", "neutral", "volatile") if t[d])
        score = f"{t['hits']} of {t['scored']} scored were hits" if t["scored"] else "none scored"
        lines.append(f"- {sym}: {n} call(s) in {days}d ({dirs}); {score}")
    return lines + ["Individual calls (newest first):"] + calls[:MAX_RECENT_CALLS]
