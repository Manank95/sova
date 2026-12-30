"""Shared by the strategies that trade registered calls (call_follower, event_crude)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

LIVE_CLOCK_TOLERANCE = timedelta(hours=1)


def horizon_label(now: datetime, horizon_end: datetime) -> str:
    span = horizon_end - now
    if span <= timedelta(hours=36):
        return "hours"
    if span <= timedelta(days=7):
        return "days"
    if span <= timedelta(days=45):
        return "weeks"
    return "months"


def _wall_clock() -> datetime:
    return datetime.now(UTC)


def clock_is_live(now: datetime, tolerance: timedelta = LIVE_CLOCK_TOLERANCE) -> bool:
    """True when `now` is the wall clock (a paper tick), False under a sim clock
    (backtest or pinned test clock). Under a sim clock only facts timestamped at or
    before `now` may drive a decision; a prediction's *current* status is not one."""
    return abs(_wall_clock() - now) <= tolerance
