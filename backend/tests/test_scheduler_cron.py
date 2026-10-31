"""Cron weekday numbering (lessons/0015): the worker's cron strings are standard crontab
(0/7 = Sunday, 1 = Monday) but APScheduler counts 0 = Monday, so every weekday-restricted
job fired one day late until `LocalScheduler.add_cron_job` started translating the field.
Pure tests: the translation table, next-fire times computed from a fixed Saturday
(2026-10-31) and the real registered job set. No database, no network, no clock."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from sova.execution import manifest
from sova.providers.scheduler import local as sched_local
from sova.providers.scheduler.local import LocalScheduler, build_trigger, translate_crontab_dow
from sova.worker import main as worker_main

SAT_0900 = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)  # a Saturday
assert SAT_0900.weekday() == 5


def _next(cron: str, after: datetime = SAT_0900) -> datetime:
    return build_trigger(cron).get_next_fire_time(None, after)


def _fires(cron: str, start: datetime, days: int) -> list[datetime]:
    """Every fire in (start, start + days]. `get_next_fire_time(None, now)` is inclusive of
    `now`, so the cursor steps one microsecond past each fire."""
    trigger = build_trigger(cron)
    out: list[datetime] = []
    cursor = start
    end = start + timedelta(days=days)
    for _ in range(10_000):
        cursor = trigger.get_next_fire_time(None, cursor + timedelta(microseconds=1))
        if cursor is None or cursor > end:
            return out
        out.append(cursor)
    raise AssertionError("fire iteration did not terminate")


# ------------------------------------------------------------------ the translation
@pytest.mark.parametrize(
    ("crontab", "apscheduler"),
    [
        ("*", "*"),
        ("1-5", "0-4"),  # Mon-Fri
        ("0", "6"),  # Sunday
        ("7", "6"),  # Sunday, the other spelling
        ("6", "5"),  # Saturday
        ("1", "0"),  # Monday
        ("1-5/2", "0,2,4"),  # Mon, Wed, Fri
        ("0,6", "6,5"),  # weekend as a list (order is irrelevant to APScheduler)
        ("0-5", "0-4,6"),  # Sun-Fri wraps: Mon-Fri plus Sunday
        ("5,6,0", "4,5,6"),  # Fri-Sun as a list
        ("*/2", "1,3,5-6"),  # Sun, Tue, Thu, Sat
        ("1-7/2", "0,2,4,6"),  # Mon, Wed, Fri, Sun
        ("mon-fri", "mon-fri"),  # names pass through untouched
        ("sun", "sun"),
        ("MON", "MON"),
        ("Mon,Wed", "Mon,Wed"),
        ("mon,3", "mon,2"),  # mixed: only the number is translated
    ],
)
def test_translate_crontab_dow(crontab, apscheduler):
    assert translate_crontab_dow(crontab) == apscheduler


@pytest.mark.parametrize("bad", ["8", "1-", "a", "1-5/0", "1-5/x", "5-1", "", "  ", "1,,2", "1-9"])
def test_translate_rejects_malformed_fields_loudly(bad):
    with pytest.raises(ValueError, match="day-of-week"):
        translate_crontab_dow(bad)


def test_build_trigger_requires_five_fields_and_add_cron_job_names_the_job():
    with pytest.raises(ValueError, match="five fields"):
        build_trigger("* * * *")
    sched = LocalScheduler()
    with pytest.raises(ValueError, match="job 'bad.job'.*day-of-week"):
        sched.add_cron_job("bad.job", "0 3 * * 9", lambda: None)
    assert sched._scheduler.get_jobs() == []


# ------------------------------------------------------------------ next fire times
def test_mon_fri_job_after_saturday_fires_monday_not_saturday():
    """`15 10 * * 1-5` (the shape of bars.in) after Sat 09:00 is Mon 2026-11-02 10:15."""
    assert _next("15 10 * * 1-5") == datetime(2026, 11, 2, 10, 15, tzinfo=UTC)
    # the raw APScheduler reading would have been Saturday 10:15 - the bug
    from apscheduler.triggers.cron import CronTrigger

    raw = CronTrigger.from_crontab("15 10 * * 1-5", timezone="UTC")
    assert raw.get_next_fire_time(None, SAT_0900) == datetime(2026, 10, 31, 10, 15, tzinfo=UTC)


def test_sunday_job_after_saturday_fires_sunday_not_monday():
    assert _next("0 3 * * 0") == datetime(2026, 11, 1, 3, 0, tzinfo=UTC)
    assert _next("0 3 * * 7") == datetime(2026, 11, 1, 3, 0, tzinfo=UTC)


def test_intraday_mon_fri_job_never_fires_on_a_weekend():
    fires = _fires("*/5 13-20 * * 1-5", SAT_0900, days=9)
    assert fires, "a week of fires expected"
    assert fires[0] == datetime(2026, 11, 2, 13, 0, tzinfo=UTC)
    assert all(f.weekday() < 5 for f in fires)
    assert {f.weekday() for f in fires} == {0, 1, 2, 3, 4}
    assert all(13 <= f.hour <= 20 for f in fires)


def test_named_days_are_unchanged_and_agree_with_numbers():
    assert _next("15 10 * * mon-fri") == _next("15 10 * * 1-5")
    assert _next("0 3 * * sun") == _next("0 3 * * 0")
    assert _next("0 3 * * SAT") == datetime(2026, 11, 7, 3, 0, tzinfo=UTC)


def test_every_day_and_wrap_around_ranges():
    assert _next("0 23 * * *") == datetime(2026, 10, 31, 23, 0, tzinfo=UTC)  # Saturday itself
    fri_sun = _fires("0 12 * * 5,6,0", SAT_0900, days=9)  # through Mon 2026-11-09 09:00
    assert [f.weekday() for f in fri_sun] == [5, 6, 4, 5, 6]  # Sat, Sun, Fri, Sat, Sun
    sun_fri = _fires("0 12 * * 0-5", SAT_0900, days=7)
    assert [f.weekday() for f in sun_fri] == [6, 0, 1, 2, 3, 4]


# ------------------------------------------------------------------ the real job set
WEEKDAY_ONLY = {
    "bars.us",
    "bars.in",
    "paper.fill",
    "paper.fill.nse",
    "paper.fill.us",
    "paper.run",
    "etf.brief",
    "etf.intraday",
    "etf.flatten",
    *(
        job.job
        for m in manifest.manifests().values()
        for job in m.schedule
        if job.cron.endswith("1-5")
    ),
}


def test_register_jobs_on_a_real_scheduler_has_no_weekday_job_firing_on_the_weekend():
    """End to end: the worker's own `register_jobs` on a real LocalScheduler, every trigger
    asked for its first fire after Saturday 2026-10-31 00:00 UTC. Weekday-only jobs land on
    Monday 2026-11-02, the weekly review on the Saturday, and nothing weekday-only fires on
    Saturday or Sunday."""
    sched = LocalScheduler()
    worker_main.register_jobs(sched)
    saturday = datetime(2026, 10, 31, 0, 0, tzinfo=UTC)
    fires = dict(sched.next_fire_times(saturday))
    assert WEEKDAY_ONLY <= set(fires), sorted(set(fires))
    for key in WEEKDAY_ONLY:
        at = fires[key]
        assert at is not None and at.date() == datetime(2026, 11, 2).date(), (key, at)
    assert fires["review.weekly"] == datetime(2026, 10, 31, 6, 0, tzinfo=UTC)  # Saturdays
    # daily / sub-daily jobs do fire on the Saturday
    assert fires["heartbeat"].date() == saturday.date()
    assert fires["score"] == datetime(2026, 10, 31, 23, 0, tzinfo=UTC)
    assert fires["ingest.news"].date() == saturday.date()


def test_registered_cron_strings_use_crontab_numbering_in_settings():
    """Guard against someone 'fixing' the numbers in config.py or a strategy.yaml instead of
    the adapter."""
    from sova.config import Settings

    s = Settings(_env_file=None)
    weekday_fields = {
        name: getattr(s, name).split()[4]
        for name in (
            "cron_bars_us",
            "cron_bars_in",
        )
    }
    for m in manifest.manifests().values():
        weekday_fields.update({job.job: job.cron.split()[4] for job in m.schedule})
    assert set(weekday_fields.values()) <= {"1-5", "*", "0"}, weekday_fields  # 0: Sundays


def test_module_docstring_states_the_convention():
    assert "0 or 7 = Sunday" in sched_local.__doc__
