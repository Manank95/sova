"""Stock splits: keep the stored bars and the paper ledger on one share basis.

What went wrong (B65, lessons/0025): TECHM.NS split 2-for-1 on 2026-11-30. The vendor then
served every bar split-adjusted, the 7-day refresh rewrote the last week at the new scale, and
the older bars stayed at the old one. The held lot (31 shares at 1801.20) was never doubled,
so it was valued at half its worth and the strategy queued a second, unwanted buy.

`sync` finds splits for the instruments that matter (held, on order, or showing a split-sized
jump in the stored bars) and applies each one once:
- bars: re-pull the stored range (the vendor's history is consistent), then scale whatever
  is still on the old basis (intraday bars older than the vendor serves);
- lots opened before the ex-date: quantity x ratio, cost per unit / ratio (total cost kept);
- positions: quantity and average cost rebuilt the same way;
- orders awaiting the open: placed before the ex-date -> quantity x ratio, limit and stop
  / ratio; placed after it while the position was still unadjusted -> cancelled, because
  they were sized against a half-valued holding (the strategy decides again on its next run).
Fills are history and are never rewritten. Each application is one `corporate_actions` row
and one audit entry.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from sova.ingestion.marketdata.service import split_like_gaps, upsert_bars
from sova.models import Bar, CorporateAction, Instrument, Lot, Order, Position
from sova.services import audit

log = logging.getLogger(__name__)

SPLIT_CLASSES = ("equity", "etf")
LOOKBACK_DAYS = 45  # a split older than this is not applied automatically
MIN_SEAM_RATIO = 1.25  # smaller splits look like an ordinary daily move: never scaled by seam
SEAM_BAND = 0.4  # the seam's close-to-close ratio lies within 40 % of the way from ratio to 1
SEAM_WINDOW_DAYS = 30
SplitFetch = Callable[[str], list[tuple[date, Decimal]]]


def fetch_splits(symbol: str) -> list[tuple[date, Decimal]]:
    """(ex-date, new shares per old share) for every split the vendor lists for `symbol`."""
    import yfinance as yf

    series = yf.Ticker(symbol).splits
    return [
        (ts.date(), Decimal(str(round(float(value), 8))))
        for ts, value in series.items()
        if float(value) > 0
    ]


def candidates(session: Session, gap_days: int = 10) -> list[Instrument]:
    """Equities and ETFs that are held, on order, or show a split-sized jump in recent bars.
    A held name counts whether or not Sova tracks it: the manual account's own picks have no
    bars (`is_active = False`), but a split changes their share count all the same."""
    held = select(Position.instrument_id).where(Position.quantity > 0)
    pending = select(Order.instrument_id).where(Order.status == "new")
    gap_symbols = {g["symbol"] for g in split_like_gaps(session, days=gap_days)}
    stmt = select(Instrument).where(
        Instrument.asset_class.in_(SPLIT_CLASSES),
        Instrument.id.in_(held)
        | Instrument.id.in_(pending)
        | (Instrument.is_active.is_(True) & Instrument.symbol.in_(gap_symbols)),
    )
    return list(session.execute(stmt.order_by(Instrument.symbol)).scalars().all())


def _cutoff(ex_date: date) -> datetime:
    """Start of the ex-date in UTC: every session of the day before has closed by then (US
    21:00 UTC, NSE 10:00 UTC) and no session of the ex-date has opened."""
    return datetime.combine(ex_date, time.min, tzinfo=UTC)


def _scale_ledger(
    session: Session, inst: Instrument, ratio: Decimal, cutoff: datetime, now: datetime
) -> dict[str, Any]:
    lots = (
        session.execute(
            select(Lot).where(
                Lot.instrument_id == inst.id, Lot.quantity_remaining > 0, Lot.opened_at < cutoff
            )
        )
        .scalars()
        .all()
    )
    old_basis: dict[tuple, Decimal] = {}  # (portfolio, strategy) -> shares on the old basis
    for lot in lots:
        key = (lot.portfolio_id, lot.strategy_id)
        old_basis[key] = old_basis.get(key, Decimal(0)) + Decimal(lot.quantity_remaining)
        lot.quantity = Decimal(lot.quantity) * ratio
        lot.quantity_remaining = Decimal(lot.quantity_remaining) * ratio
        lot.cost_basis_per_unit = Decimal(lot.cost_basis_per_unit) / ratio
    positions = []
    for pos in session.execute(select(Position).where(Position.instrument_id == inst.id)).scalars():
        old = old_basis.get((pos.portfolio_id, pos.strategy_id))
        if not old:
            continue
        before = {"quantity": str(pos.quantity), "avg_cost": str(pos.avg_cost)}
        cost = Decimal(pos.quantity) * Decimal(pos.avg_cost)
        pos.quantity = Decimal(pos.quantity) + old * (ratio - 1)
        pos.avg_cost = cost / Decimal(pos.quantity)
        pos.updated_at = now
        after = {"quantity": str(pos.quantity), "avg_cost": str(pos.avg_cost)}
        positions.append({"before": before, "after": after})
    scaled = cancelled = 0
    orders = session.execute(
        select(Order).where(Order.instrument_id == inst.id, Order.status == "new")
    ).scalars()
    for order in orders:
        if order.placed_at < cutoff:
            order.quantity = Decimal(order.quantity) * ratio
            if order.limit_price is not None:
                order.limit_price = Decimal(order.limit_price) / ratio
            if order.stop_price is not None:
                order.stop_price = Decimal(order.stop_price) / ratio
            scaled += 1
        elif (order.portfolio_id, order.strategy_id) in old_basis:
            order.status = "cancelled"
            cancelled += 1
        else:
            continue
        order.updated_at = now
    return {
        "lots": len(lots),
        "positions": positions,
        "orders_scaled": scaled,
        "orders_cancelled": cancelled,
    }


def _heal_seam(
    session: Session, inst: Instrument, timeframe: str, ratio: Decimal, cutoff: datetime
) -> int:
    """Scale the bars still on the old basis: find the old/new seam (a close-to-close jump
    of about the ratio near the ex-date) and divide every earlier bar's prices by the ratio."""
    rows = session.execute(
        select(Bar.ts, Bar.close)
        .where(
            Bar.instrument_id == inst.id,
            Bar.timeframe == timeframe,
            Bar.ts >= cutoff - timedelta(days=SEAM_WINDOW_DAYS),
        )
        .order_by(Bar.ts)
    ).all()
    r = float(ratio)
    if max(r, 1 / r) < MIN_SEAM_RATIO:
        return 0
    seam = None
    for prev, cur in zip(rows, rows[1:], strict=False):
        if cur.close and abs(float(prev.close / cur.close) - r) <= SEAM_BAND * abs(r - 1):
            seam = prev.ts
    if seam is None:
        return 0
    result = session.execute(
        update(Bar)
        .where(Bar.instrument_id == inst.id, Bar.timeframe == timeframe, Bar.ts <= seam)
        .values(
            open=Bar.open / ratio,
            high=Bar.high / ratio,
            low=Bar.low / ratio,
            close=Bar.close / ratio,
            volume=Bar.volume * ratio,
        )
    )
    return result.rowcount or 0


def _fix_bars(
    session: Session, inst: Instrument, ratio: Decimal, cutoff: datetime, chain, now: datetime
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    stored = session.execute(
        select(Bar.timeframe, func.min(Bar.ts))
        .where(Bar.instrument_id == inst.id)
        .group_by(Bar.timeframe)
    ).all()
    for timeframe, first_ts in stored:
        entry: dict[str, Any] = {}
        if chain is not None:
            try:
                bars = chain.get_bars(
                    inst.symbol, timeframe, first_ts, now, asset_class=inst.asset_class
                )
                entry["repulled"] = upsert_bars(
                    session, inst, timeframe, bars, chain.last_source or "?"
                )
            except Exception as exc:  # the seam scaling below still makes the bars consistent
                entry["repull_error"] = f"{type(exc).__name__}: {exc}"[:200]
        session.flush()
        entry["scaled"] = _heal_seam(session, inst, timeframe, ratio, cutoff)
        out[timeframe] = entry
    return out


def apply_split(
    session: Session,
    inst: Instrument,
    ex_date: date,
    ratio: Decimal,
    source: str = "yfinance",
    chain=None,
    now: datetime | None = None,
) -> CorporateAction | None:
    """Apply one split once. Returns the new row, or None when it was applied before."""
    now = now or datetime.now(UTC)
    seen = session.execute(
        select(CorporateAction.id).where(
            CorporateAction.instrument_id == inst.id,
            CorporateAction.kind == "split",
            CorporateAction.ex_date == ex_date,
        )
    ).first()
    if seen is not None:
        return None
    cutoff = _cutoff(ex_date)
    detail = _scale_ledger(session, inst, ratio, cutoff, now)
    detail["bars"] = _fix_bars(session, inst, ratio, cutoff, chain, now)
    action = CorporateAction(
        instrument_id=inst.id,
        kind="split",
        ex_date=ex_date,
        ratio=ratio,
        source=source,
        detail=detail,
        applied_at=now,
    )
    session.add(action)
    session.flush()
    audit.record(
        session,
        actor_kind="system",
        actor_id="corporate_actions",
        action="corporate_action.split",
        object_type="instrument",
        object_id=str(inst.id),
        after={"symbol": inst.symbol, "ex_date": ex_date.isoformat(), "ratio": str(ratio)},
        context=detail,
    )
    log.warning("split applied: %s %s ratio %s %s", inst.symbol, ex_date, ratio, detail)
    return action


def apply_listed(
    session: Session,
    inst: Instrument,
    splits: list[tuple[date, Decimal]],
    chain=None,
    now: datetime | None = None,
    days: int = LOOKBACK_DAYS,
) -> list[dict[str, Any]]:
    """Apply those of the vendor's listed splits that are due and new; what was applied."""
    now = now or datetime.now(UTC)
    today = now.date()
    out = []
    for ex_date, ratio in sorted(splits):
        if not today - timedelta(days=days) <= ex_date <= today:
            continue
        action = apply_split(session, inst, ex_date, ratio, chain=chain, now=now)
        if action is not None:
            out.append(
                {"symbol": inst.symbol, "ex_date": ex_date.isoformat(), "ratio": str(ratio)}
                | action.detail
            )
    return out


def sync(
    session: Session,
    fetch: SplitFetch = fetch_splits,
    chain=None,
    now: datetime | None = None,
    lookback_days: int = LOOKBACK_DAYS,
) -> dict[str, Any]:
    """Look up splits for the candidate instruments and apply the new ones."""
    now = now or datetime.now(UTC)
    applied: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    insts = candidates(session)
    for inst in insts:
        try:
            splits = fetch(inst.symbol)
        except Exception as exc:
            errors[inst.symbol] = f"{type(exc).__name__}: {exc}"[:200]
            continue
        applied += apply_listed(session, inst, splits, chain=chain, now=now, days=lookback_days)
    return {"checked": len(insts), "applied": applied, "errors": errors}
