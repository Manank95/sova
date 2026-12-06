"""The XBOM calendar (NSE / BSE) in exchange-calendars is a precomputed list that ends on a
fixed date. Past it the library raises; the wrapper must keep answering (lessons/0024)."""

from datetime import UTC, date, datetime, timedelta

from sova.execution import intraday
from sova.intelligence.forecast_agent import horizon_end_after
from sova.knowledge import calendar


def _u(*a):
    return datetime(*a, tzinfo=UTC)


def test_calendar_answers_past_the_end_of_its_coverage():
    cov = calendar.coverage_end(calendar.MARKETS["NSE"].calendar_code)
    assert cov is not None
    monday = cov + timedelta(days=(7 - cov.weekday()) % 7 or 7)  # first Monday after coverage
    saturday = monday - timedelta(days=2)
    days = calendar.sessions_between("NSE", cov - timedelta(days=3), monday + timedelta(days=1))
    assert cov in days and monday in days and saturday not in days
    noon = datetime.combine(saturday, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    open_ = calendar.next_open("NSE", noon)
    close = calendar.next_close("NSE", noon)
    assert open_.date() == monday and close.date() == monday and open_ < close
    assert (open_.hour, open_.minute) == (3, 45) and (close.hour, close.minute) == (10, 0)
    assert calendar.is_open("NSE", open_ + timedelta(hours=1))
    assert not calendar.is_open("NSE", noon)
    assert not calendar.is_open("NSE", close + timedelta(hours=2))
    window = intraday.session_for_day("NSE", monday)
    assert window is not None and window.open == open_ and window.close == close
    assert intraday.session_for_day("NSE", saturday) is None
    # the call that failed live on 2026-12-03: a horizon window reaching past the coverage
    end = horizon_end_after("NSE", _u(cov.year, cov.month, cov.day, 10) - timedelta(days=27), 5)
    assert end.tzinfo is not None
    assert horizon_end_after("NSE", _u(cov.year, cov.month, cov.day, 10), 5) > _u(
        cov.year, cov.month, cov.day
    )


def test_covered_dates_are_unchanged_by_the_fallback():
    assert calendar.next_open("NSE", _u(2026, 12, 5, 7)) == _u(2026, 12, 7, 3, 45)
    assert calendar.next_close("NSE", _u(2026, 12, 7, 5)) == _u(2026, 12, 7, 10, 0)
    assert calendar.sessions_between("US", date(2026, 12, 24), date(2026, 12, 28)) == [
        date(2026, 12, 24),
        date(2026, 12, 28),
    ]


def test_listed_holidays_are_not_sessions_past_the_coverage():
    """seed/holidays.yaml: 2027-01-26 (Republic Day, a Tuesday) is listed for XBOM."""
    republic = date(2027, 1, 26)
    days = calendar.sessions_between("NSE", date(2027, 1, 25), date(2027, 1, 27))
    assert days == [date(2027, 1, 25), date(2027, 1, 27)]
    assert not calendar.is_open("NSE", _u(2027, 1, 26, 5))
    assert calendar.next_open("NSE", _u(2027, 1, 25, 12)) == _u(2027, 1, 27, 3, 45)
    assert republic in calendar.holidays("NSE", 2027)
    assert calendar.listed_holidays("XBOM", 2027)["complete"] is False
