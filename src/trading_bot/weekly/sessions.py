"""Calendar helpers: weeks, week-end sessions, eligibility, run-time cutoff."""

from __future__ import annotations

from datetime import date, datetime

from .data import DataError, Session


def week_key(day: date) -> tuple[int, int]:
    """ISO year and week (Monday to Sunday). A holiday-shortened week is
    still one week."""
    iso = day.isocalendar()
    return (iso[0], iso[1])


def week_end_days(calendar: tuple[Session, ...]) -> frozenset[date]:
    """Days that are the last SCHEDULED session of their week.

    A session counts only if the calendar shows a later session in a later
    week, so a calendar that stops mid-week never marks a false week end.
    """
    out = set()
    for cur, nxt in zip(calendar, calendar[1:]):
        if week_key(cur.day) != week_key(nxt.day):
            out.add(cur.day)
    return frozenset(out)


def next_session(calendar: tuple[Session, ...], day: date) -> date | None:
    """The next regular session after ``day``: the eligibility date for a
    decision made after ``day``'s close. None if the calendar ends first."""
    for s in calendar:
        if s.day > day:
            return s.day
    return None


def last_completed_session(calendar: tuple[Session, ...], as_of: datetime) -> Session:
    """Latest session whose scheduled close is strictly before ``as_of``.

    The calendar must also list the following session, otherwise it is
    treated as outdated and the run stops.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise DataError("run time must include a UTC offset, e.g. 2026-12-18T18:00:00-05:00")
    done = [i for i, s in enumerate(calendar) if s.close_at() < as_of]
    if not done:
        raise DataError("no calendar session had closed by the run time")
    idx = done[-1]
    if idx + 1 >= len(calendar):
        raise DataError(
            f"calendar ends at {calendar[idx].day}; it must list the next regular "
            "session (calendar outdated)"
        )
    return calendar[idx]
