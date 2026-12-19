from datetime import date
from decimal import Decimal as D

from trading_bot.weekly.data import load_market_data
from trading_bot.weekly.engine import replay
from trading_bot.weekly.risk import RiskState
from trading_bot.weekly.rule import SLEEVE_WEIGHT
from wk_fixtures import growth, scenario

TINY = D("1e-30")
D1 = date(2024, 1, 2)


# --- the state machine on its own ------------------------------------------

def test_freeze_starts_at_eight_percent():
    r = RiskState()
    r.on_close(D1, D(100))
    r.on_close(D1, D("92.01"))
    assert not r.frozen
    r.on_close(D1, D(92))
    assert r.frozen and not r.halted and not r.increases_allowed


def test_freeze_releases_only_back_at_the_prior_peak():
    r = RiskState()
    for eq in ("100", "91", "99.99"):
        r.on_close(D1, D(eq))
    assert r.frozen
    r.on_close(D1, D(100))
    assert not r.frozen and r.increases_allowed


def test_halt_at_twelve_percent_is_persistent():
    r = RiskState()
    r.on_close(D1, D(100))
    r.on_close(date(2024, 1, 3), D(88))
    assert r.halted and r.halted_on == date(2024, 1, 3)
    for eq in ("100", "150", "1000"):
        r.on_close(date(2024, 2, 1), D(eq))
    assert r.halted and r.halted_on == date(2024, 1, 3) and not r.increases_allowed


# --- inside the replay -----------------------------------------------------

def _freeze_then_recover(tmp_path):
    crash, recover = date(2024, 10, 15), date(2024, 11, 18)  # Tue wk 42, Mon wk 47

    def price(sym, i, day):
        if day < crash:
            return growth(i)
        top = growth(205)  # last pre-crash close (session index of 2024-10-14)
        if day < recover:
            return (top * (D("1.15") if sym == "GLD" else D("0.65"))).quantize(D("0.000001"))
        k = i - 230  # strong rally to new highs
        return (top * D("1.6") * D("1.02") ** k).quantize(D("0.000001"))

    root, sessions, closes = scenario(tmp_path, 50, price)
    return replay(load_market_data(root), sessions[-1])


def test_freeze_blocks_increases_but_allows_trims(tmp_path):
    rep = _freeze_then_recover(tmp_path)
    events = [(e.event, e.session) for e in rep.risk.events]
    assert ("freeze", date(2024, 10, 15)) in events
    assert rep.risk.halted_on is None  # 8% path only

    frozen_intent = next(i for i in rep.intents if i.decided_after_close_of == date(2024, 10, 18))
    assert not frozen_intent.increases_allowed
    assert all(w == SLEEVE_WEIGHT for w in frozen_intent.targets.values())  # all still above their means

    r = next(r for r in rep.rebalances if r.session == date(2024, 10, 21))
    for s in ("SPY", "EFA", "IEF"):  # below 10% after the drop: not topped up
        assert r.weights_before[s] < SLEEVE_WEIGHT
        assert r.units_after[s] == r.units_before[s]
    assert r.weights_before["GLD"] > SLEEVE_WEIGHT  # above 10%: trimmed back
    assert r.units_after["GLD"] < r.units_before["GLD"]
    assert abs(r.weights_after["GLD"] - SLEEVE_WEIGHT) < TINY


def test_freeze_release_allows_increases_again(tmp_path):
    rep = _freeze_then_recover(tmp_path)
    released = [e.session for e in rep.risk.events if e.event == "freeze_released"]
    assert released
    later = [i for i in rep.intents if i.decided_after_close_of >= released[0] and i.kind == "weekly"]
    assert later and all(i.increases_allowed for i in later)


def _halt(tmp_path, crash):
    def price(sym, i, day):
        return growth(i) if day < crash else (growth(i) * D("0.5")).quantize(D("0.000001"))

    root, sessions, _ = scenario(tmp_path, 50, price)
    return replay(load_market_data(root), sessions[-1]), sessions


def test_halt_zero_target_is_eligible_next_session_and_persists(tmp_path):
    crash = date(2024, 10, 16)  # Wednesday, while invested
    rep, sessions = _halt(tmp_path, crash)
    assert rep.risk.halted_on == crash
    halt = next(i for i in rep.intents if i.kind == "halt")
    assert halt.decided_after_close_of == crash
    assert halt.eligible_session == date(2024, 10, 17)  # next session, not the same close
    assert all(w == 0 for w in halt.targets.values()) and not halt.increases_allowed

    flat = next(r for r in rep.rebalances if r.session == date(2024, 10, 17))
    assert all(u == 0 for u in flat.units_after.values())
    # prices keep compounding to far above the old peak, yet nothing re-enters
    later = [i for i in rep.intents if i.decided_after_close_of > crash]
    assert later and all(i.kind == "halt" and not any(i.targets.values()) for i in later)
    assert all(not any(r.units_after.values()) for r in rep.rebalances if r.session > crash)


def test_halt_on_a_week_end_close_makes_one_intent(tmp_path):
    crash = date(2024, 10, 18)  # Friday
    rep, _ = _halt(tmp_path, crash)
    same_day = [i for i in rep.intents if i.decided_after_close_of == crash]
    assert len(same_day) == 1 and same_day[0].kind == "halt"
    assert same_day[0].eligible_session == date(2024, 10, 21)
