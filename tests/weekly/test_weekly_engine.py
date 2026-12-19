from datetime import date, timedelta
from decimal import Decimal as D

from trading_bot.weekly.backtest import run, trim
from trading_bot.weekly.data import load_market_data
from trading_bot.weekly.engine import replay
from trading_bot.weekly.report import dumps
from trading_bot.weekly.rule import ExitDiagnostic, MAX_GROSS, SLEEVE_WEIGHT
from wk_fixtures import START, SYMS, ramp, scenario, standard, weekdays, write_dataset

TINY = D("1e-30")


def entries(rep):
    return [r for r in rep.rebalances if any(w > 0 for w in r.weights_after.values())]


def test_target_applies_at_next_session_open_not_the_deciding_close(tmp_path):
    sessions = weekdays(45)
    closes = {s: ramp(len(sessions)) for s in SYMS}
    opens = {s: [c + D("0.05") for c in closes[s]] for s in SYMS}  # opens differ from prior close
    write_dataset(tmp_path, sessions, closes, opens=opens,
                  future_sessions=weekdays(1, start=START + timedelta(weeks=45)))
    rep = replay(load_market_data(tmp_path), sessions[-1])

    first = entries(rep)[0]
    decided = first.decided_after_close_of
    assert decided == date(2024, 10, 4)  # Friday of week 40: first non-warm-up decision
    assert first.session == sessions[sessions.index(decided) + 1]  # the following Monday
    assert rep.equity_close[decided] == D(1)  # nothing was bought at the deciding close
    i = sessions.index(first.session)
    for s in SYMS:
        expected_units = SLEEVE_WEIGHT * first.equity_open / opens[s][i]
        assert abs(first.units_after[s] - expected_units) < TINY  # filled at that session's open


def test_equal_ten_percent_sleeves_and_forty_percent_gross(tmp_path):
    root, sessions = standard(tmp_path)
    rep = replay(load_market_data(root), sessions[-1])
    for r in entries(rep):
        assert all(abs(w - SLEEVE_WEIGHT) < TINY for w in r.weights_after.values())
        assert sum(r.weights_after.values()) <= MAX_GROSS + TINY
    for intent in rep.intents:
        assert sum(intent.targets.values()) <= MAX_GROSS


def test_shortened_weeks_count_and_holidays_move_eligibility(tmp_path):
    fri, mon = date(2024, 10, 4), date(2024, 10, 7)
    root, sessions = standard(tmp_path, holidays={fri, mon})
    rep = replay(load_market_data(root), sessions[-1])
    first = entries(rep)[0]
    assert first.decided_after_close_of == date(2024, 10, 3)  # Thursday ends the short week
    assert first.session == date(2024, 10, 8)  # Tuesday: next regular session
    week40 = [s for s in rep.signals if s.week_close_session == date(2024, 10, 3)]
    week39 = [s for s in rep.signals if s.week_close_session == date(2024, 9, 27)]
    assert all(s.mean_40w is not None for s in week40)  # the short week is week 40
    assert all(s.mean_40w is None for s in week39)


def test_symbol_below_its_mean_is_sold_at_the_next_weekly_eligibility(tmp_path):
    crash_day = date(2024, 11, 6)  # Wednesday of week 45

    def price(sym, i, day):
        base = D(100) + D("0.1") * i
        return D(100) if (sym == "SPY" and day >= crash_day) else base

    root, sessions, _ = scenario(tmp_path, 46, price)
    rep = replay(load_market_data(root), sessions[-1])
    after = [r for r in rep.rebalances if r.session > crash_day]
    assert after[0].session == date(2024, 11, 11)  # Monday after the Friday decision
    assert after[0].weights_after["SPY"] == 0
    assert all(abs(after[0].weights_after[s] - SLEEVE_WEIGHT) < TINY for s in ("EFA", "IEF", "GLD"))
    assert not [r for r in rep.rebalances if crash_day <= r.session < date(2024, 11, 11)]


def test_daily_diagnostic_is_log_only(tmp_path):
    crash_day = date(2024, 11, 6)

    def price(sym, i, day):
        return D(100) if (sym == "SPY" and day >= crash_day) else D(100) + D("0.1") * i

    root, sessions, _ = scenario(tmp_path, 46, price)
    md = load_market_data(root)
    base = replay(md, sessions[-1])

    # the diagnostic flags SPY on the crash day itself...
    flagged = [d for d in base.diagnostics if d.symbol == "SPY" and d.session == crash_day]
    assert flagged and flagged[0].at_or_below is True
    # ...but nothing changes until the weekly decision's eligibility session
    assert not [r for r in base.rebalances if crash_day <= r.session < date(2024, 11, 11)]

    def boom(*args):
        raise ZeroDivisionError

    def always_exit(sym, day, tr, prev):
        return ExitDiagnostic(sym, day, tr, D(0), True)

    def tamper(sym, day, tr, prev):
        prev.clear()  # tries to corrupt the weekly history it was shown
        return ExitDiagnostic(sym, day, tr, None, None)

    for diag in (boom, always_exit, tamper):
        other = replay(md, sessions[-1], diagnostic=diag)
        assert other.intents == base.intents
        assert other.rebalances == base.rebalances
        assert other.signals == base.signals
    assert replay(md, sessions[-1], diagnostic=boom).diagnostic_errors


def test_weekly_rule_uses_total_return_not_price(tmp_path):
    def price(sym, i, day):
        return D(100) if sym == "GLD" else D(100) + D("0.1") * i

    wednesdays = {d: "0.05" for d in weekdays(45) if d.weekday() == 2}
    root, sessions, _ = scenario(tmp_path / "tr", 45, price, distributions={"GLD": wednesdays})
    rep = replay(load_market_data(root), sessions[-1])
    gld = [s for s in rep.signals if s.symbol == "GLD" and s.mean_40w is not None]
    assert gld and all(s.above for s in gld)  # flat price, rising total return

    root2, sessions2, _ = scenario(tmp_path / "px", 45, price)
    rep2 = replay(load_market_data(root2), sessions2[-1])
    gld2 = [s for s in rep2.signals if s.symbol == "GLD" and s.mean_40w is not None]
    assert gld2 and not any(s.above for s in gld2)  # flat price alone is never strictly above


def test_ex_date_cash_goes_to_units_held_at_the_prior_close(tmp_path):
    ex_day = date(2024, 10, 16)  # a Wednesday while invested
    root, sessions = standard(tmp_path, distributions={"IEF": {ex_day: "0.25"}})
    md = load_market_data(root)
    before = replay(trim(md, ex_day - timedelta(days=1)), ex_day - timedelta(days=1))
    on = replay(trim(md, ex_day), ex_day)
    assert before.units["IEF"] > 0
    assert on.cash - before.cash == before.units["IEF"] * D("0.25")


def test_units_bought_at_the_ex_date_open_get_no_distribution(tmp_path):
    entry_day = date(2024, 10, 7)  # first eligibility session
    root, sessions = standard(tmp_path, distributions={"SPY": {entry_day: "0.25"}})
    md = load_market_data(root)
    rep = replay(trim(md, entry_day), entry_day)
    first = entries(rep)[0]
    assert first.session == entry_day
    spent = sum(first.units_after[s] * md.bars[s][sessions.index(entry_day)].open for s in SYMS)
    assert abs(rep.cash - (D(1) - spent)) < TINY  # no distribution credited


def test_replay_is_deterministic(tmp_path):
    root, _ = standard(tmp_path)
    assert dumps(run(root)) == dumps(run(root))
