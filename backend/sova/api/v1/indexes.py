"""Last close of the exchanges' headline indexes, for the strip on the Desk and the market
hours menu. Stored daily bars only (the bars jobs run after each close): these are closes
with their date, never live prices."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.api.v1.schemas import MarketIndex
from sova.knowledge import calendar
from sova.models import Bar, Instrument

# In the order shown. The first two follow the US session, the others India's.
INDEXES = (
    ("^IXIC", "Nasdaq"),
    ("^NYA", "NYSE"),
    ("^NSEI", "Nifty 50"),
    ("^BSESN", "Sensex"),
)


def closes(session: Session) -> list[MarketIndex]:
    """One row per index with a stored close; one without bars is left out."""
    held = {
        inst.symbol: inst
        for inst in session.execute(
            select(Instrument).where(Instrument.symbol.in_([symbol for symbol, _ in INDEXES]))
        ).scalars()
    }
    out = []
    for symbol, name in INDEXES:
        inst = held.get(symbol)
        if inst is None:
            continue
        bars = session.execute(
            select(Bar.ts, Bar.close)
            .where(Bar.instrument_id == inst.id, Bar.timeframe == "1d")
            .order_by(Bar.ts.desc())
            .limit(2)
        ).all()
        if not bars:
            continue
        market = calendar.market_for(symbol, inst.asset_class, inst.exchange)
        last, before = float(bars[0].close), float(bars[1].close) if len(bars) > 1 else None
        out.append(
            MarketIndex(
                symbol=symbol,
                name=name,
                market=market,
                close=round(last, 2),
                change_pct=round((last / before - 1) * 100, 2) if before else None,
                session=bars[0].ts.astimezone(calendar.zone_of(market)).date(),
            )
        )
    return out
