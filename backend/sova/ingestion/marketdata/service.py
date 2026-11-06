"""Persist bars and resolve instruments."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from sova.models import Bar, Instrument
from sova.providers.base import BarData


def resolve_instrument(
    session: Session,
    symbol: str,
    exchange: str = "",
    asset_class: str = "equity",
    currency: str = "USD",
    create: bool = True,
) -> Instrument | None:
    """Find an instrument by symbol (+exchange when given). With no exchange, any
    active row for the symbol matches, so CLI/agents never spawn duplicates of
    seeded instruments that carry an exchange."""
    stmt = select(Instrument).where(Instrument.symbol == symbol, Instrument.is_active.is_(True))
    if exchange:
        stmt = stmt.where(Instrument.exchange == exchange)
    inst = session.execute(stmt.order_by(Instrument.exchange.desc()).limit(1)).scalar_one_or_none()
    if inst is None and create:
        inst = Instrument(
            symbol=symbol, exchange=exchange, asset_class=asset_class, currency=currency
        )
        session.add(inst)
        session.flush()
    return inst


def upsert_bars(
    session: Session, instrument: Instrument, timeframe: str, bars: list[BarData], source: str
) -> int:
    """Insert bars, updating on conflict (instrument, timeframe, ts). Returns rows written."""
    if not bars:
        return 0
    rows = [
        {
            "instrument_id": instrument.id,
            "ts": b.ts,
            "timeframe": timeframe,
            "open": b.open,
            "high": b.high,
            "low": b.low,
            "close": b.close,
            "volume": b.volume,
            "source": source,
        }
        for b in bars
    ]
    stmt = insert(Bar).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["instrument_id", "timeframe", "ts"],
        set_={
            c: getattr(stmt.excluded, c)
            for c in ("open", "high", "low", "close", "volume", "source")
        },
    )
    session.execute(stmt)
    return len(rows)


def latest_bar_ts(session: Session, instrument: Instrument, timeframe: str) -> datetime | None:
    return session.execute(
        select(Bar.ts)
        .where(Bar.instrument_id == instrument.id, Bar.timeframe == timeframe)
        .order_by(Bar.ts.desc())
        .limit(1)
    ).scalar_one_or_none()


def split_like_gaps(
    session: Session, days: int = 150, threshold: float = 0.35, timeframe: str = "1d"
) -> list[dict]:
    """...
..."""
    from sqlalchemy import text

    rows = session.execute(
        text(
            """
            WITH x AS (
                SELECT i.symbol, b.ts, b.close,
                       lag(b.close) OVER (PARTITION BY b.instrument_id ORDER BY b.ts) AS prev
                FROM bars b JOIN instruments i ON i.id = b.instrument_id
                WHERE b.timeframe = :tf AND b.ts >= now() - make_interval(days => :days)
            )
            SELECT symbol, ts, prev, close
            FROM x
            WHERE prev > 0 AND abs(close / prev - 1) > :thr
            ORDER BY ts, symbol
            """
        ),
        {"tf": timeframe, "days": int(days), "thr": float(threshold)},
    ).all()
    return [
        {
            "symbol": r.symbol,
            "ts": r.ts,
            "prev_close": float(r.prev),
            "close": float(r.close),
            "change_pct": round((float(r.close) / float(r.prev) - 1) * 100, 1),
        }
        for r in rows
    ]
