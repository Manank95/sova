"""APScheduler-backed cron for the worker.

Cron strings use STANDARD CRONTAB weekday numbering: 0 or 7 = Sunday, 1 = Monday, ...,
6 = Saturday (`15 10 * * 1-5` is Mon-Fri, `0 3 * * 0` is Sunday). APScheduler 3.x numbers the
day-of-week field 0 = Monday ... 6 = Sunday, and `CronTrigger.from_crontab` does NOT
translate, so handing it a crontab string shifts every weekday-restricted job by one day
(Mon-Fri fires Tue-Sat; the Sunday screen fires on Monday). That ran unnoticed for three
weeks (lessons/0015). `add_cron_job` therefore rewrites the numeric day-of-week field before
building the trigger (`translate_crontab_dow`): named days (`mon-fri`, `sun`) are passed
through untouched because both conventions agree on names. Every other field is standard
crontab syntax, UTC. Malformed day-of-week fields raise `ValueError` at registration time
rather than silently scheduling the wrong day.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from sova.providers.base import SchedulerPort

_DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _crontab_day(token: str, field: str) -> int:
    """One crontab weekday number (0-7; 7 is Sunday again)."""
    if not token.isdigit():
        raise ValueError(f"cron day-of-week {field!r}: {token!r} is not a day number or name")
    day = int(token)
    if day > 7:
        raise ValueError(f"cron day-of-week {field!r}: {day} is outside 0-7 (0/7 = Sunday)")
    return day


def _step(token: str, field: str) -> int:
    if not token.isdigit() or int(token) < 1:
        raise ValueError(f"cron day-of-week {field!r}: step {token!r} must be a positive integer")
    return int(token)


def _compress(days: set[int]) -> str:
    """{0, 1, 2, 4, 6} -> '0-2,4,6' in APScheduler numbering (0 = Monday)."""
    out: list[str] = []
    ordered = sorted(days)
    i = 0
    while i < len(ordered):
        j = i
        while j + 1 < len(ordered) and ordered[j + 1] == ordered[j] + 1:
            j += 1
        out.append(str(ordered[i]) if i == j else f"{ordered[i]}-{ordered[j]}")
        i = j + 1
    return ",".join(out)


def translate_crontab_dow(field: str) -> str:
    """Rewrite a crontab day-of-week field (0/7 = Sunday) into APScheduler's (0 = Monday).

    Handles `*`, `*/n`, single days, lists, ranges and stepped ranges (`1-5/2`); a numeric
    item is expanded to its set of days, each mapped as (n - 1) % 7, and the set is written
    back as ranges/lists (a wrap-around such as `0-5` becomes `0-4,6`). Items that use day
    names (`mon-fri`, `sun`, `MON`) are returned unchanged. Raises `ValueError` for anything
    malformed (bad number, descending range, zero step, empty item).
    """
    text = (field or "").strip()
    if not text:
        raise ValueError("cron day-of-week field is empty")
    pieces: list[str] = []
    for item in text.split(","):
        item = item.strip()
        if not item:
            raise ValueError(f"cron day-of-week {text!r}: empty list item")
        low = item.lower()
        if item == "*":
            pieces.append("*")
            continue
        if any(name in low for name in _DAY_NAMES):
            pieces.append(item)  # names mean the same thing to crontab and APScheduler
            continue
        body, slash, step_text = item.partition("/")
        step = _step(step_text, text) if slash else 1
        if body == "*":
            first, last = 0, 6
        elif "-" in body:
            lo_text, _, hi_text = body.partition("-")
            first, last = _crontab_day(lo_text, text), _crontab_day(hi_text, text)
            if first > last:
                raise ValueError(
                    f"cron day-of-week {text!r}: range {body!r} runs backwards "
                    "(use a list, e.g. '5,6,0' for Fri-Sun)"
                )
        else:
            first = last = _crontab_day(body, text)
            if step_text:
                last = 7  # crontab/APScheduler semantics: 'a/n' means a, a+n, ... to the end
        days = {(d - 1) % 7 for d in range(first, last + 1, step)}
        pieces.append(_compress(days))
    return ",".join(pieces)


def build_trigger(cron: str) -> CronTrigger:
    """A UTC `CronTrigger` from a standard five-field crontab string (see module docstring)."""
    fields = (cron or "").split()
    if len(fields) != 5:
        raise ValueError(f"cron string {cron!r} must have five fields (minute hour dom month dow)")
    fields[4] = translate_crontab_dow(fields[4])
    return CronTrigger.from_crontab(" ".join(fields), timezone="UTC")


class LocalScheduler(SchedulerPort):
    """APScheduler-backed cron. Swappable for EventBridge in an AWS deployment."""

    def __init__(self):
        self._scheduler = BackgroundScheduler(timezone="UTC")

    def add_cron_job(self, key: str, cron: str, fn: Callable[[], None]) -> None:
        """Register `fn` on `cron` (crontab syntax, UTC, crontab weekday numbering)."""
        try:
            trigger = build_trigger(cron)
        except ValueError as exc:
            raise ValueError(f"job {key!r}: {exc}") from exc
        self._scheduler.add_job(fn, trigger, id=key, replace_existing=True)

    def start(self) -> None:
        self._scheduler.start()

    def shutdown(self) -> None:
        self._scheduler.shutdown(wait=False)

    @property
    def running(self) -> bool:
        return bool(self._scheduler.running)

    def next_runs(self) -> list[tuple[str, datetime | None]]:
        """(job id, next fire time in UTC) for every registered job, soonest first; `None`
        means paused. Valid once the scheduler has started (pending jobs have no time yet).
        Feeds the worker heartbeat file and `sova worker status`."""
        far = datetime.max.replace(tzinfo=UTC)
        rows = [(job.id, getattr(job, "next_run_time", None)) for job in self._scheduler.get_jobs()]
        return sorted(rows, key=lambda kv: (kv[1] is None, kv[1] or far, kv[0]))

    def next_fire_times(self, after: datetime) -> list[tuple[str, datetime | None]]:
        """(job id, first fire strictly after `after`) computed from each job's trigger — works
        before `start()` and independently of the wall clock (used by the schedule tests)."""
        return [
            (job.id, job.trigger.get_next_fire_time(None, after))
            for job in self._scheduler.get_jobs()
        ]
