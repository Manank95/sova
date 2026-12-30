"""Worker jobs of the owner's manual account (`sova.execution.manual`), UTC:

- `manual.orders`  every minute: waiting orders whose market is open are checked against the
  live price and filled when it has come. No waiting order, or no open market: one small
  query and nothing else. A run is recorded only when an order filled, was cancelled or
  failed, so a limit that rests for weeks does not write a row a minute.
- `manual.value`   21:10, again at 21:40: one total account value a day for the chart, after
  the US close in both DST states. The second slot is for a price source that did not answer.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime

from sova.db import session_scope
from sova.providers.base import SchedulerPort
from sova.worker.jobs import JobFailed, _record_run

log = logging.getLogger("sova.jobs.manual")


_SPLITS_READ: dict[str, date] = {}  # symbol -> the day its splits were last looked up


def _splits_done(symbol: str) -> bool:
    """Whether today's splits of `symbol` are in the ledger. On the morning of a split the
    price halves: a stop set yesterday would sell the old number of shares at the new price.
    `corporate.actions` runs before the opens; this looks again, once a day per symbol, and
    holds the symbol's orders while the lookup fails."""
    from sova.config import get_settings
    from sova.execution import corporate_actions, manual
    from sova.ingestion.registry import build_market_data

    today = datetime.now(UTC).date()
    if symbol.endswith("-USD") or _SPLITS_READ.get(symbol) == today:  # coins do not split
        return True
    try:
        listed = corporate_actions.fetch_splits(symbol)
        with session_scope() as session:
            book = manual.account(session)
            inst = manual.find_instrument(session, book, symbol) if book else None
            if inst is not None and listed:
                chain = build_market_data(get_settings()) if inst.is_active else None
                corporate_actions.apply_listed(session, inst, listed, chain=chain)
    except Exception as exc:  # noqa: BLE001 - the orders wait for the next minute
        log.warning("splits of %s could not be read, its orders wait: %s", symbol, exc)
        return False
    _SPLITS_READ[symbol] = today
    return True


def check_orders() -> dict | None:
    """One look at the waiting orders; what happened, or None. The prices are fetched
    between two sessions, never inside one."""
    from sova.execution import manual
    from sova.ingestion.marketdata.quotes import quotes

    with session_scope() as session:
        symbols = manual.due_symbols(session)
    symbols = [symbol for symbol in symbols if _splits_done(symbol)]
    if not symbols:
        return None
    found = quotes().many(symbols)
    with session_scope() as session:
        done = manual.work_orders(session, found)
    return done if any(done.values()) else None


def job_manual_orders() -> None:
    try:
        done = check_orders()
    except Exception as exc:  # noqa: BLE001 - recorded as a failed run below
        log.exception("manual order check failed")
        done = {"errors": {"check": f"{type(exc).__name__}: {exc}"[:200]}}
    if done is None:
        return

    def record(_session) -> dict:
        if done["errors"]:
            raise JobFailed(f"{len(done['errors'])} order(s) could not be handled", done)
        return done

    _record_run("manual.orders", "Manual account: waiting orders", record)


def job_manual_value() -> None:
    from sova.execution import manual
    from sova.ingestion.marketdata.quotes import quotes

    with session_scope() as session:
        if manual.account(session) is None:
            return
        symbols = manual.symbols(session)
    found = quotes().many(symbols)
    _record_run(
        "manual.value",
        "Manual account: daily value",
        lambda session: manual.store_daily_value(session, found),
    )


def register_manual_jobs(scheduler: SchedulerPort) -> None:
    scheduler.add_cron_job("manual.orders", "* * * * *", job_manual_orders)
    scheduler.add_cron_job("manual.value", "10,40 21 * * *", job_manual_value)
