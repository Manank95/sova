"""FX conversion for the ledger (design §5: "INR positions are converted to the base
currency at the latest FX bar").

One convention, shared by portfolio accounting, the allocator and the risk engine:
an amount quoted in `ccy` is turned into the portfolio's base currency with the
latest daily FX bar **as of `now`** (`<CCY>USD=X` = USD per unit, or `USD<CCY>=X`
= units per USD, inverted). The ledger is therefore a *constant-currency* ledger:
every foreign flow and mark is restated at the same as-of rate, so cash + positions
always reconcile and no FX P&L is invented between two bars. When the rate is
missing the conversion FAILS CLOSED with `FxRateMissing` - a foreign notional is
never silently treated as base-currency money.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Bar, Instrument

ONE = Decimal("1")


class FxRateMissing(ValueError):
    """No usable FX bar for a currency pair: the caller must fail closed."""

    def __init__(self, ccy: str, base: str, note: str):
        self.ccy, self.base, self.note = ccy, base, note
        super().__init__(f"cannot convert {ccy} to {base}: {note}")


def fx_instrument(session: Session, symbol: str) -> Instrument | None:
    return session.execute(
        select(Instrument)
        .where(Instrument.symbol == symbol, Instrument.is_active.is_(True))
        .order_by(Instrument.exchange.desc())
        .limit(1)
    ).scalar_one_or_none()


def latest_fx_bar(session: Session, instrument_id: Any, now: datetime | None = None) -> Bar | None:
    """Latest daily bar stamped at or before `now` (all bars when `now` is None)."""
    stmt = select(Bar).where(Bar.instrument_id == instrument_id, Bar.timeframe == "1d")
    if now is not None:
        stmt = stmt.where(Bar.ts <= now)
    return session.execute(stmt.order_by(Bar.ts.desc()).limit(1)).scalar_one_or_none()


def usd_per_unit(
    session: Session, ccy: str, now: datetime | None = None
) -> tuple[Decimal, str] | None:
    """USD value of one unit of `ccy` from the latest FX bar as of `now`. Accepts either
    quoting convention (`EURUSD=X` = USD per EUR; `USDINR=X` = INR per USD). None when
    there is no bar."""
    if ccy == "USD":
        return ONE, "USD"
    for symbol, invert in ((f"{ccy}USD=X", False), (f"USD{ccy}=X", True)):
        inst = fx_instrument(session, symbol)
        if inst is None:
            continue
        bar = latest_fx_bar(session, inst.id, now)
        if bar is None or bar.close <= 0:
            continue
        rate = (ONE / Decimal(bar.close)) if invert else Decimal(bar.close)
        return rate, f"{symbol}@{bar.ts.date().isoformat()}"
    return None


def fx_rate(
    session: Session, ccy: str, base: str, now: datetime | None = None
) -> tuple[Decimal | None, str]:
    """Multiplier turning an amount in `ccy` into `base`, as of `now`. (None, reason)
    when a required FX bar is missing - callers must fail closed, never assume parity."""
    if ccy == base:
        return ONE, "same currency"
    num = usd_per_unit(session, ccy, now)
    if num is None:
        return None, f"no FX bar for {ccy} (need {ccy}USD=X or USD{ccy}=X)"
    den = usd_per_unit(session, base, now)
    if den is None:
        return None, f"no FX bar for base currency {base} (need {base}USD=X or USD{base}=X)"
    note = num[1] if base == "USD" else f"{num[1]} via {den[1]}"
    return num[0] / den[0], note


class FxCache:
    """Per-evaluation memo so one valuation does not re-query the same FX pair. Carries
    the as-of time so every conversion in one pass uses the same bars."""

    def __init__(self, session: Session, base: str, now: datetime | None = None):
        self._session, self.base, self.now = session, base, now
        self._memo: dict[str, tuple[Decimal | None, str]] = {}

    def rate(self, ccy: str) -> tuple[Decimal | None, str]:
        """(multiplier, note); multiplier is None when the rate is missing."""
        if ccy not in self._memo:
            self._memo[ccy] = fx_rate(self._session, ccy, self.base, self.now)
        return self._memo[ccy]

    def require(self, ccy: str) -> tuple[Decimal, str]:
        """Like `rate` but raises FxRateMissing instead of returning None."""
        rate, note = self.rate(ccy)
        if rate is None:
            raise FxRateMissing(ccy, self.base, note)
        return rate, note

    def convert(self, amount: Decimal, ccy: str) -> Decimal:
        rate, _ = self.require(ccy)
        return Decimal(amount) * rate

    def notes(self) -> dict[str, str]:
        """Rates used so far, for snapshots/audit: {ccy: "rate (note)"}."""
        return {
            ccy: (f"{rate} ({note})" if rate is not None else f"MISSING ({note})")
            for ccy, (rate, note) in sorted(self._memo.items())
        }
