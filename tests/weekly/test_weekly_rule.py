from datetime import date, timedelta
from decimal import Decimal as D

from trading_bot.weekly.rule import SLEEVE_WEIGHT, exit_diagnostic, weekly_signal

D0 = date(2024, 1, 5)


def weeks(values):
    return [(D0 + timedelta(weeks=i), D(str(v))) for i, v in enumerate(values)]


def test_warm_up_targets_zero():
    sig = weekly_signal("SPY", weeks([100 + i for i in range(39)]))
    assert sig.mean_40w is None and not sig.above and sig.target == 0


def test_mean_includes_the_just_completed_week():
    sig = weekly_signal("SPY", weeks([100] * 39 + [101]))
    assert sig.mean_40w == (D(100) * 39 + D(101)) / 40
    assert sig.above and sig.target == SLEEVE_WEIGHT


def test_equal_to_mean_is_not_above():
    sig = weekly_signal("SPY", weeks([100] * 40))
    assert sig.mean_40w == D(100) and not sig.above and sig.target == 0


def test_only_the_last_40_weeks_count():
    sig = weekly_signal("SPY", weeks([10_000] + [100] * 39 + [101]))
    assert sig.mean_40w == (D(100) * 39 + D(101)) / 40


def test_below_mean_is_out():
    assert not weekly_signal("SPY", weeks([100] * 39 + [99])).above


def test_diagnostic_uses_39_previous_weeks():
    diag = exit_diagnostic("GLD", D0, D("99"), [D(100)] * 50)
    assert diag.mean_prev_39w == D(100) and diag.at_or_below is True
    assert exit_diagnostic("GLD", D0, D("100.01"), [D(100)] * 39).at_or_below is False
    assert exit_diagnostic("GLD", D0, D("1"), [D(100)] * 38).at_or_below is None


def test_diagnostic_matches_what_the_weekly_rule_would_say_today():
    prev = [D(100 + (i * 7) % 13) for i in range(39)]
    for c in ["95", "100", "105.6923076923", "106", "110"]:
        close = D(c)
        diag = exit_diagnostic("SPY", D0, close, prev)
        sig = weekly_signal("SPY", weeks(prev + [close]))
        assert diag.at_or_below == (not sig.above)
