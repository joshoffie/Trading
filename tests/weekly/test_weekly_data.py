from datetime import date, datetime
from decimal import Decimal as D

import pytest

from trading_bot.weekly.data import ET, DataError, check_complete, load_market_data
from trading_bot.weekly.sessions import last_completed_session
from wk_fixtures import SYMS, START, ramp, standard, weekdays, write_dataset


def _edit(path, fn):
    lines = path.read_text().splitlines()
    path.write_text("\n".join(fn(lines)) + "\n")


def test_valid_dataset_loads_and_is_complete(tmp_path):
    root, sessions = standard(tmp_path)
    md = load_market_data(root)
    assert set(md.bars) == set(SYMS)
    assert check_complete(md, sessions[-1]) == sessions[0]


def test_repeated_bar_session_is_rejected(tmp_path):
    root, _ = standard(tmp_path)
    _edit(root / "bars" / "SPY.csv", lambda l: l[:3] + [l[2]] + l[3:])
    with pytest.raises(DataError, match="repeated session"):
        load_market_data(root)


def test_out_of_order_bar_is_rejected(tmp_path):
    root, _ = standard(tmp_path)
    _edit(root / "bars" / "EFA.csv", lambda l: [l[0], l[2], l[1]] + l[3:])
    with pytest.raises(DataError, match="out-of-order session"):
        load_market_data(root)


def test_repeated_and_out_of_order_calendar_sessions(tmp_path):
    root, _ = standard(tmp_path)
    _edit(root / "calendar.csv", lambda l: l[:2] + [l[1]] + l[2:])
    with pytest.raises(DataError, match="repeated session"):
        load_market_data(root)
    root2, _ = standard(tmp_path / "b")
    _edit(root2 / "calendar.csv", lambda l: [l[0], l[2], l[1]] + l[3:])
    with pytest.raises(DataError, match="out-of-order session"):
        load_market_data(root2)


def test_bar_on_a_non_session_day_is_rejected(tmp_path):
    holiday = date(2024, 3, 29)  # a Friday removed from the calendar
    root, _ = standard(tmp_path, holidays={holiday})
    def insert(lines):
        at = next(i for i, row in enumerate(lines[1:], 1) if row[:10] > holiday.isoformat())
        return lines[:at] + [f"{holiday.isoformat()},100,100"] + lines[at:]

    _edit(root / "bars" / "GLD.csv", insert)
    with pytest.raises(DataError, match="not a scheduled session"):
        load_market_data(root)


def test_weekend_calendar_day_is_rejected(tmp_path):
    root, _ = standard(tmp_path)
    _edit(root / "calendar.csv", lambda l: l[:6] + ["2024-01-06,16:00"] + l[6:])
    with pytest.raises(DataError, match="weekend"):
        load_market_data(root)


def test_missing_session_is_rejected(tmp_path):
    root, sessions = standard(tmp_path)
    _edit(root / "bars" / "IEF.csv", lambda l: l[:10] + l[11:])
    md = load_market_data(root)
    with pytest.raises(DataError, match="missing session"):
        check_complete(md, sessions[-1])


def test_outdated_data_is_rejected(tmp_path):
    root, sessions = standard(tmp_path)
    md = load_market_data(root)
    later = [s.day for s in md.calendar if s.day > sessions[-1]][0]
    with pytest.raises(DataError, match="outdated"):
        check_complete(md, later)


def test_bar_for_an_unclosed_session_is_incomplete(tmp_path):
    root, sessions = standard(tmp_path)
    md = load_market_data(root)
    with pytest.raises(DataError, match="had not closed"):
        check_complete(md, sessions[-2])


def test_symbols_may_start_late_but_then_need_every_session(tmp_path):
    sessions = weekdays(45)
    closes = {s: ramp(len(sessions)) for s in SYMS}
    root = write_dataset(tmp_path, sessions, closes, future_sessions=weekdays(1, start=date(2024, 11, 11)))
    _edit(root / "bars" / "GLD.csv", lambda l: [l[0]] + l[6:])  # GLD starts a week later
    md = load_market_data(root)
    assert check_complete(md, sessions[-1]) == sessions[5]


@pytest.mark.parametrize("bad", ["0", "-1", "NaN", "Infinity", "abc", ""])
def test_bad_prices_are_rejected(tmp_path, bad):
    root, _ = standard(tmp_path)
    _edit(root / "bars" / "SPY.csv", lambda l: l[:5] + [l[5].rsplit(",", 1)[0] + "," + bad] + l[6:])
    with pytest.raises(DataError):
        load_market_data(root)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda l: ["date,close,open"] + l[1:],  # wrong header
        lambda l: l[:4] + [""] + l[4:],  # blank line
        lambda l: l[:4] + [l[4] + ",9"] + l[5:],  # extra column
        lambda l: l[:4] + ["2024/01/05,1,1"] + l[5:],  # bad date format
    ],
)
def test_malformed_files_are_rejected(tmp_path, mutate):
    root, _ = standard(tmp_path)
    _edit(root / "bars" / "SPY.csv", mutate)
    with pytest.raises(DataError):
        load_market_data(root)


def test_missing_file_is_rejected(tmp_path):
    root, _ = standard(tmp_path)
    (root / "distributions" / "GLD.csv").unlink()
    with pytest.raises(DataError, match="missing data file"):
        load_market_data(root)


def test_distribution_rules(tmp_path):
    holiday = date(2024, 3, 29)
    root, _ = standard(tmp_path, holidays={holiday}, distributions={"IEF": {holiday: "0.5"}})
    with pytest.raises(DataError, match="not a scheduled session"):
        load_market_data(root)

    root2, s = standard(tmp_path / "b", distributions={"IEF": {date(2024, 2, 1): "0.5"}})
    _edit(root2 / "distributions" / "IEF.csv", lambda l: l + [l[1]])
    with pytest.raises(DataError, match="repeated ex-date"):
        load_market_data(root2)

    root3, _ = standard(tmp_path / "c", distributions={"IEF": {date(2024, 2, 1): "-0.5"}})
    with pytest.raises(DataError):
        load_market_data(root3)


@pytest.mark.parametrize("bad", ["16:30", "9:30", "1600", "11:59"])
def test_bad_close_times_are_rejected(tmp_path, bad):
    root, _ = standard(tmp_path)
    _edit(root / "calendar.csv", lambda l: l[:3] + [l[3].split(",")[0] + "," + bad] + l[3:][1:])
    with pytest.raises(DataError):
        load_market_data(root)


def test_run_time_needs_an_offset_and_a_calendar_that_goes_on(tmp_path):
    root, sessions = standard(tmp_path)
    md = load_market_data(root)
    with pytest.raises(DataError, match="UTC offset"):
        last_completed_session(md.calendar, datetime(2024, 11, 8, 18, 0))
    far = datetime(2024, 12, 31, 18, 0, tzinfo=ET)
    with pytest.raises(DataError, match="calendar outdated"):
        last_completed_session(md.calendar, far)
