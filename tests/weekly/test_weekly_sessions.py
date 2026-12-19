from datetime import date, datetime, time

from trading_bot.weekly.data import ET, Session
from trading_bot.weekly.sessions import last_completed_session, next_session, week_end_days
from wk_fixtures import weekdays


def cal(days, early=frozenset()):
    return tuple(Session(d, time(13, 0) if d in early else time(16, 0)) for d in days)


def test_friday_is_the_normal_week_end():
    c = cal(weekdays(3))
    ends = week_end_days(c)
    assert date(2024, 1, 5) in ends and date(2024, 1, 12) in ends


def test_shortened_week_ends_on_its_last_scheduled_session():
    c = cal(weekdays(3, holidays={date(2024, 1, 12)}))  # Friday holiday
    ends = week_end_days(c)
    assert date(2024, 1, 11) in ends  # Thursday closes the shortened week
    assert date(2024, 1, 12) not in ends


def test_last_calendar_week_is_not_assumed_complete():
    c = cal(weekdays(2) + [date(2024, 1, 15), date(2024, 1, 16)])  # calendar stops on a Tuesday
    ends = week_end_days(c)
    assert date(2024, 1, 16) not in ends
    assert date(2024, 1, 12) in ends


def test_eligibility_is_the_next_regular_session():
    c = cal(weekdays(3, holidays={date(2024, 1, 15)}))  # Monday holiday
    assert next_session(c, date(2024, 1, 12)) == date(2024, 1, 16)
    assert next_session(c, c[-1].day) is None


def test_run_time_cutoff_is_strictly_after_the_close():
    c = cal(weekdays(3), early={date(2024, 1, 12)})
    at = lambda d, h, m: datetime(d.year, d.month, d.day, h, m, tzinfo=ET)
    thu, fri = date(2024, 1, 11), date(2024, 1, 12)
    assert last_completed_session(c, at(fri, 12, 59)).day == thu
    assert last_completed_session(c, at(fri, 13, 0)).day == thu  # exactly at the close: not yet
    assert last_completed_session(c, at(fri, 13, 1)).day == fri  # early close counts
    assert last_completed_session(c, at(thu, 16, 1)).day == thu
