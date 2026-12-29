"""The Desk's watchlist: groups of instruments from `knowledge/seed/watchlists.yaml`, each
with its stored daily closes, who holds it and how many calls on it are open."""

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sova.api.v1.access import Principal, visible_before
from sova.api.v1.schemas import WatchGroup, WatchRow
from sova.knowledge import calendar
from sova.models import Bar, Instrument, Portfolio, Position, Prediction, Strategy

PATH = Path(__file__).resolve().parents[2] / "knowledge" / "seed" / "watchlists.yaml"
MONTH = 21  # sessions


def groups() -> list[dict]:
    return yaml.safe_load(PATH.read_text()) or []


def watchlist(session: Session, p: Principal, portfolio: Portfolio) -> list[WatchGroup]:
    from sova.api.v1.calls import listed, visible
    from sova.api.v1.wording import title_of

    lists = groups()
    symbols = {s for g in lists for s in g["symbols"]}
    known: dict[str, Instrument] = {}
    for inst in session.execute(
        select(Instrument)
        .where(Instrument.symbol.in_(symbols), Instrument.is_active)
        .order_by(Instrument.exchange)
    ).scalars():
        known.setdefault(inst.symbol, inst)
    ids = [inst.id for inst in known.values()]
    held: dict | None = None
    if p.can_see("positions"):
        held = {}
        for ident, name, key in session.execute(
            select(Position.instrument_id, Strategy.name, Strategy.key)
            .outerjoin(Strategy, Strategy.id == Position.strategy_id)
            .where(
                Position.portfolio_id == portfolio.id,
                Position.instrument_id.in_(ids),
                Position.quantity > 0,
            )
            .order_by(Strategy.key)
        ):
            held.setdefault(ident, []).append(title_of(name, key))
    calls: dict | None = None
    if p.can_see("calls"):
        calls = dict(
            session.execute(
                select(Prediction.instrument_id, func.count())
                .where(
                    *visible(visible_before(p)),
                    listed(),
                    Prediction.status == "open",
                    Prediction.instrument_id.in_(ids),
                )
                .group_by(Prediction.instrument_id)
            ).all()
        )

    def row(inst: Instrument) -> WatchRow:
        bars = session.execute(
            select(Bar.ts, Bar.close)
            .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d")
            .order_by(Bar.ts.desc())
            .limit(MONTH + 1)
        ).all()[::-1]
        closes = [float(b.close) for b in bars]
        market = calendar.market_for(inst.symbol, inst.asset_class, inst.exchange)

        def change(back: int) -> float | None:
            if len(closes) <= back or not closes[-1 - back]:
                return None
            return round((closes[-1] / closes[-1 - back] - 1) * 100, 2)

        return WatchRow(
            symbol=inst.symbol,
            exchange=inst.exchange,
            name=inst.name,
            currency=inst.currency,
            close=closes[-1] if closes else None,
            session=bars[-1].ts.astimezone(calendar.zone_of(market)).date() if bars else None,
            change_pct=change(1),
            month_pct=change(MONTH),
            closes=closes,
            held_by=None if held is None else held.get(inst.id, []),
            open_calls=None if calls is None else calls.get(inst.id, 0),
        )

    return [
        WatchGroup(name=g["name"], rows=[row(known[s]) for s in g["symbols"] if s in known])
        for g in lists
    ]
