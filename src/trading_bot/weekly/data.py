"""Load and validate local market data files. Anything odd stops the run.

Expected layout of a data directory::

    calendar.csv              session,close_et        (scheduled sessions)
    bars/SPY.csv              date,open,close         (split-adjusted)
    distributions/SPY.csv     ex_date,amount          (split-adjusted cash
                                                       per share; header
                                                       only if none)

Rules enforced here:
  - exact headers, no blank lines, no extra columns
  - dates strictly increasing: a repeated date or an out-of-order date is an
    error, never silently sorted or de-duplicated
  - prices finite and above zero; distributions finite and above zero, one
    row per ex-date (aggregate same-day distributions upstream)
  - every bar falls on a scheduled session; every distribution inside the
    calendar's range falls on a scheduled session
  - no weekend sessions
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from . import SYMBOLS

ET = ZoneInfo("America/New_York")
EARLIEST_CLOSE = time(12, 0)
LATEST_CLOSE = time(16, 0)


class DataError(ValueError):
    """Bad, incomplete or outdated input. The run stops; nothing is produced."""


@dataclass(frozen=True)
class Session:
    day: date
    close_et: time  # scheduled close (16:00 normally, 13:00 on early-close days)

    def close_at(self) -> datetime:
        return datetime.combine(self.day, self.close_et, tzinfo=ET)


@dataclass(frozen=True)
class Bar:
    day: date
    open: Decimal  # split-adjusted official open
    close: Decimal  # split-adjusted official close


@dataclass(frozen=True)
class MarketData:
    calendar: tuple[Session, ...]
    bars: dict[str, tuple[Bar, ...]]
    distributions: dict[str, dict[date, Decimal]]


# --- parsing helpers ---------------------------------------------------------

def _rows(path: Path, header: list[str]) -> list[tuple[int, list[str]]]:
    if not path.is_file():
        raise DataError(f"missing data file: {path.name}")
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        try:
            first = next(reader)
        except StopIteration:
            raise DataError(f"{path.name}: file is empty (needs a header row)") from None
        if [c.strip() for c in first] != header:
            raise DataError(f"{path.name}: header must be exactly {','.join(header)}")
        out = []
        for lineno, row in enumerate(reader, start=2):
            if not row or all(not c.strip() for c in row):
                raise DataError(f"{path.name} line {lineno}: blank line")
            if len(row) != len(header):
                raise DataError(f"{path.name} line {lineno}: expected {len(header)} columns")
            out.append((lineno, [c.strip() for c in row]))
    return out


def _date(text: str, where: str) -> date:
    if len(text) != 10:
        raise DataError(f"{where}: date must be YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise DataError(f"{where}: date must be YYYY-MM-DD") from None


def _positive(text: str, where: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise DataError(f"{where}: not a number") from None
    if not value.is_finite() or value <= 0:
        raise DataError(f"{where}: must be a finite number above zero")
    return value


def _close_time(text: str, where: str) -> time:
    try:
        hh, mm = text.split(":")
        value = time(int(hh), int(mm))
    except ValueError:
        raise DataError(f"{where}: close time must be HH:MM") from None
    if len(text) != 5 or not (EARLIEST_CLOSE <= value <= LATEST_CLOSE):
        raise DataError(f"{where}: close time must be HH:MM between 12:00 and 16:00")
    return value


def _check_order(prev: date | None, cur: date, where: str, what: str) -> None:
    if prev is None:
        return
    if cur == prev:
        raise DataError(f"{where}: repeated {what} {cur}")
    if cur < prev:
        raise DataError(f"{where}: out-of-order {what} {cur} after {prev}")


# --- loaders -----------------------------------------------------------------

def load_calendar(path: Path) -> tuple[Session, ...]:
    sessions: list[Session] = []
    prev = None
    for lineno, (day_s, close_s) in _rows(path, ["session", "close_et"]):
        where = f"{path.name} line {lineno}"
        day = _date(day_s, where)
        if day.weekday() >= 5:
            raise DataError(f"{where}: {day} is a weekend day")
        _check_order(prev, day, where, "session")
        sessions.append(Session(day, _close_time(close_s, where)))
        prev = day
    if not sessions:
        raise DataError(f"{path.name}: no sessions")
    return tuple(sessions)


def load_bars(path: Path, session_days: frozenset[date]) -> tuple[Bar, ...]:
    bars: list[Bar] = []
    prev = None
    for lineno, (day_s, open_s, close_s) in _rows(path, ["date", "open", "close"]):
        where = f"{path.name} line {lineno}"
        day = _date(day_s, where)
        _check_order(prev, day, where, "session")
        if day not in session_days:
            raise DataError(f"{where}: {day} is not a scheduled session in the calendar")
        bars.append(Bar(day, _positive(open_s, where + " open"), _positive(close_s, where + " close")))
        prev = day
    if not bars:
        raise DataError(f"{path.name}: no bars")
    return tuple(bars)


def load_distributions(
    path: Path, session_days: frozenset[date], first: date, last: date
) -> dict[date, Decimal]:
    out: dict[date, Decimal] = {}
    prev = None
    for lineno, (day_s, amount_s) in _rows(path, ["ex_date", "amount"]):
        where = f"{path.name} line {lineno}"
        day = _date(day_s, where)
        _check_order(prev, day, where, "ex-date (aggregate same-day distributions upstream)")
        amount = _positive(amount_s, where + " amount")
        if first <= day <= last and day not in session_days:
            raise DataError(f"{where}: ex-date {day} is not a scheduled session")
        out[day] = amount
        prev = day
    return out


def load_market_data(data_dir: str | Path, symbols: tuple[str, ...] = SYMBOLS) -> MarketData:
    root = Path(data_dir)
    calendar = load_calendar(root / "calendar.csv")
    days = frozenset(s.day for s in calendar)
    first, last = calendar[0].day, calendar[-1].day
    bars = {sym: load_bars(root / "bars" / f"{sym}.csv", days) for sym in symbols}
    dists = {
        sym: load_distributions(root / "distributions" / f"{sym}.csv", days, first, last)
        for sym in symbols
    }
    return MarketData(calendar=calendar, bars=bars, distributions=dists)


# --- completeness and freshness ------------------------------------------------

def common_start(md: MarketData) -> date:
    """First session on which every symbol has a bar."""
    return max(bars[0].day for bars in md.bars.values())


def check_complete(md: MarketData, through: date) -> date:
    """Every symbol must have a bar on every session from the common start
    through ``through``, and nothing after it. Returns the common start."""
    start = common_start(md)
    if start > through:
        raise DataError(f"data starts {start}, after the evaluation end {through}")
    expected = [s.day for s in md.calendar if start <= s.day <= through]
    for sym, bars in md.bars.items():
        last_bar = bars[-1].day
        if last_bar > through:
            raise DataError(
                f"{sym}: has a bar for {last_bar}, a session that had not closed "
                f"by the run time (incomplete data)"
            )
        if last_bar < through:
            raise DataError(f"{sym}: data is outdated; last bar {last_bar}, expected {through}")
        got = [b.day for b in bars if b.day >= start]
        if got != expected:
            missing = sorted(set(expected) - set(got))
            raise DataError(f"{sym}: missing session {missing[0]} ({len(missing)} missing)")
    return start
