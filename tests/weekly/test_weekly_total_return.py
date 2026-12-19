from datetime import date
from decimal import Decimal as D

import pytest

from trading_bot.weekly.data import Bar, DataError
from trading_bot.weekly.total_return import total_return_closes

d1, d2, d3, d4 = date(2024, 1, 2), date(2024, 1, 3), date(2024, 1, 4), date(2024, 1, 5)


def bars(*closes):
    return tuple(Bar(d, c, c) for d, c in zip((d1, d2, d3, d4), map(D, closes)))


def test_without_distributions_tr_equals_close():
    tr = total_return_closes(bars("100", "101", "99"), {}, d1)
    assert tr == {d1: D("100"), d2: D("101"), d3: D("99")}


def test_distribution_on_ex_date_compounds_forward():
    # day 2 goes ex a 2.00 distribution: TR2 = 100 * (99 + 2) / 100 = 101
    tr = total_return_closes(bars("100", "99", "99", "108.9"), {d2: D("2")}, d1)
    assert tr[d2] == D("101")
    assert tr[d3] == D("101")
    assert tr[d4] == D("101") * D("108.9") / D("99")  # carries forward


def test_distribution_on_or_before_the_first_session_is_ignored():
    tr = total_return_closes(bars("100", "100"), {d1: D("5")}, d1)
    assert tr[d1] == D("100") and tr[d2] == D("100")


def test_bars_before_the_start_are_ignored():
    tr = total_return_closes(bars("50", "100", "110"), {}, d2)
    assert list(tr) == [d2, d3] and tr[d2] == D("100")


def test_distribution_not_below_prior_close_is_rejected():
    with pytest.raises(DataError, match="split adjustment"):
        total_return_closes(bars("10", "1"), {d2: D("10")}, d1)
