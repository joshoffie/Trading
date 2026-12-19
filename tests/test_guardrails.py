from dataclasses import replace
from decimal import Decimal as D

import pytest

from trading_bot.config import limits_from_dict
from trading_bot.guardrails import check
from trading_bot.models import AccountSnapshot, OrderIntent, Position, Side

# Test numbers only. They say nothing about what limits you should use.
BASE_LIMITS = {
    "allowed_symbols": ["AAA", "BBB", "CCC", "DDD"],
    "share_mode": "fractional",
    "max_position_usd": 150,
    "max_position_pct": 0.30,
    "max_open_positions": 3,
    "max_orders_per_day": 4,
    "max_intents_per_run": 5,
    "min_order_usd": 5,
    "cash_reserve_usd": 20,
    "equity_floor_usd": 350,
    "max_daily_loss_pct": 0.05,
    "max_stop_distance_pct": 0.15,
    "price_buffer_pct": 0.01,
}


def limits(**overrides):
    return limits_from_dict({**BASE_LIMITS, **overrides})


def snapshot(**overrides):
    base = AccountSnapshot(
        equity=D("500"),
        settled_cash=D("500"),
        day_start_equity=D("500"),
        positions={},
        pending_order_symbols=frozenset(),
        orders_placed_today=0,
        last_prices={"AAA": D("50"), "BBB": D("20"), "CCC": D("10"), "DDD": D("400"), "ZZZ": D("5")},
        market_open=True,
    )
    return replace(base, **overrides)


def buy(sym="AAA", notional="100", stop="45", reason="test"):
    return OrderIntent(
        symbol=sym, side=Side.BUY, reason=reason,
        notional_usd=D(notional), stop_price=D(stop) if stop is not None else None,
    )


def sell(sym="AAA", qty=None, sell_all=False):
    return OrderIntent(
        symbol=sym, side=Side.SELL, reason="test",
        qty=D(qty) if qty is not None else None, sell_all=sell_all,
    )


def run(intents, snap=None, lim=None, kill=False):
    return check(intents, snap or snapshot(), lim or limits(), kill_switch_active=kill)


def reasons_of(result):
    return [r for rej in result.rejected for r in rej.reasons]


# --- happy path ------------------------------------------------------------

def test_valid_fractional_buy_is_approved():
    result = run([buy()])
    assert len(result.approved) == 1
    order = result.approved[0]
    assert order.notional_usd == D("100") and order.qty is None
    assert order.stop_price == D("45")
    assert not result.rejected


def test_empty_reply_places_nothing():
    result = run([])
    assert result.approved == [] and result.rejected == []


# --- whole-run stops -------------------------------------------------------

def test_kill_switch_rejects_everything():
    result = run([buy(), sell()], kill=True)
    assert result.halted_all
    assert result.approved == []
    assert len(result.rejected) == 2


def test_market_closed_rejects_everything():
    result = run([buy()], snap=snapshot(market_open=False))
    assert result.halted_all and result.approved == []


def test_too_many_intents_rejects_whole_batch():
    intents = [buy(s, "10", stop=None) for s in ["AAA", "BBB", "CCC", "DDD", "ZZZ", "AAA"]]
    result = run(intents)
    assert result.halted_all and result.approved == []
    assert "whole batch rejected" in result.notes[0]


# --- buy blocks, sells still allowed ---------------------------------------

def held(sym="AAA", qty="2", value="100"):
    return {sym: Position(sym, D(qty), D(value))}


def test_equity_floor_blocks_buys_but_allows_sells():
    snap = snapshot(equity=D("340"), day_start_equity=D("340"), positions=held())
    result = run([buy("BBB", "50", "18"), sell("AAA", sell_all=True)], snap=snap)
    assert result.buys_blocked
    assert [o.side for o in result.approved] == [Side.SELL]
    assert any("below your floor" in r for r in reasons_of(result))


def test_daily_loss_limit_blocks_buys():
    snap = snapshot(equity=D("470"), day_start_equity=D("500"))  # down 6%
    result = run([buy()], snap=snap)
    assert result.buys_blocked and result.approved == []


def test_small_daily_dip_does_not_block():
    snap = snapshot(equity=D("480"), day_start_equity=D("500"))  # down 4%
    assert run([buy()], snap=snap).approved


# --- buy rules -------------------------------------------------------------

def test_symbol_not_on_allowlist_is_rejected():
    result = run([buy("ZZZ", "20", "4.5")])
    assert result.approved == []
    assert "not on your allowlist" in reasons_of(result)


def test_empty_allowlist_allows_nothing():
    result = run([buy()], lim=limits(allowed_symbols=[]))
    assert result.approved == []


def test_buy_without_stop_is_rejected():
    result = run([buy(stop=None)])
    assert "every buy needs a stop price" in reasons_of(result)


def test_stop_above_price_is_rejected():
    result = run([buy(stop="51")])
    assert result.approved == []


def test_stop_too_far_below_is_rejected():
    result = run([buy(stop="40")])  # 20% below 50, limit is 15%
    assert result.approved == []
    assert any("15%" in r for r in reasons_of(result))


def test_missing_price_is_rejected():
    snap = snapshot(last_prices={})
    assert run([buy()], snap=snap).approved == []


def test_under_minimum_order_is_rejected():
    assert run([buy(notional="3")]).approved == []


def test_position_cap_in_dollars():
    assert run([buy(notional="160")]).approved == []  # cap is $150


def test_position_cap_as_share_of_equity():
    snap = snapshot(equity=D("400"), settled_cash=D("400"), day_start_equity=D("400"))
    # 30% of 400 is 120, lower than the $150 cap
    assert run([buy(notional="130")], snap=snap).approved == []
    assert run([buy(notional="110")], snap=snap).approved


def test_adding_to_a_held_position_counts_existing_value():
    snap = snapshot(positions=held("AAA", "2", "100"))
    assert run([buy(notional="60")], snap=snap).approved == []  # 160 > 150
    assert run([buy(notional="40")], snap=snap).approved


def test_max_open_positions():
    positions = {
        "BBB": Position("BBB", D("1"), D("20")),
        "CCC": Position("CCC", D("1"), D("10")),
        "DDD": Position("DDD", D("0.1"), D("40")),
    }
    result = run([buy()], snap=snapshot(positions=positions))
    assert any("open positions" in r for r in reasons_of(result))


def test_selling_a_whole_position_frees_a_slot_the_same_run():
    positions = {
        "BBB": Position("BBB", D("1"), D("20")),
        "CCC": Position("CCC", D("1"), D("10")),
        "DDD": Position("DDD", D("0.1"), D("40")),
    }
    result = run([buy(), sell("BBB", sell_all=True)], snap=snapshot(positions=positions))
    assert len(result.approved) == 2


def test_only_settled_cash_minus_reserve_is_spendable():
    snap = snapshot(settled_cash=D("100"))  # 100 - 20 reserve = 80 free
    assert run([buy(notional="90")], snap=snap).approved == []
    assert run([buy(notional="80")], snap=snap).approved


def test_cash_is_tracked_across_buys_in_one_run():
    snap = snapshot(settled_cash=D("150"))  # 130 free
    result = run([buy("AAA", "100", "45"), buy("BBB", "40", "18")], snap=snap)
    assert [o.symbol for o in result.approved] == ["AAA"]
    assert any("settled cash" in r for r in reasons_of(result))


def test_sell_proceeds_do_not_add_to_settled_cash():
    snap = snapshot(settled_cash=D("50"), positions=held("BBB", "5", "100"))
    result = run([sell("BBB", sell_all=True), buy("AAA", "40", "45")], snap=snap)
    assert [o.side for o in result.approved] == [Side.SELL]


# --- whole-share mode ------------------------------------------------------

def test_whole_share_mode_rounds_down_and_pads_price():
    lim = limits(share_mode="whole")
    result = run([buy("BBB", "100", "18")], lim=lim)  # $20 * 1.01 = 20.20
    order = result.approved[0]
    assert order.qty == D("4")  # 100 / 20.20 = 4.95 -> 4
    assert order.notional_usd is None
    assert order.est_cost_usd == D("80.80")


def test_whole_share_mode_rejects_when_one_share_is_unaffordable():
    lim = limits(share_mode="whole")
    result = run([buy("DDD", "100", "380")], lim=lim)  # one share is $400
    assert result.approved == []
    assert any("whole share" in r for r in reasons_of(result))


# --- sell rules ------------------------------------------------------------

def test_cannot_sell_what_you_do_not_hold():
    result = run([sell("AAA", qty="1")])
    assert any("short sale" in r for r in reasons_of(result))


def test_cannot_sell_more_than_held():
    result = run([sell("AAA", qty="3")], snap=snapshot(positions=held("AAA", "2")))
    assert result.approved == []


def test_sell_all_uses_held_quantity():
    result = run([sell("AAA", sell_all=True)], snap=snapshot(positions=held("AAA", "2.5")))
    assert result.approved[0].qty == D("2.5")


def test_sells_allowed_even_if_ticker_left_the_allowlist():
    snap = snapshot(positions=held("ZZZ", "3", "15"))
    assert run([sell("ZZZ", sell_all=True)], snap=snap).approved


# --- per-order rules -------------------------------------------------------

def test_two_orders_for_one_ticker_rejects_the_second():
    result = run([buy("AAA", "40", "45"), buy("AAA", "40", "45")])
    assert len(result.approved) == 1
    assert any("more than one order" in r for r in reasons_of(result))


def test_pending_order_blocks_a_new_one():
    snap = snapshot(pending_order_symbols=frozenset({"AAA"}))
    assert run([buy()], snap=snap).approved == []


def test_daily_order_cap_counts_earlier_orders():
    snap = snapshot(orders_placed_today=3)  # cap is 4
    result = run([buy("AAA", "20", "45"), buy("BBB", "20", "18")], snap=snap)
    assert len(result.approved) == 1


@pytest.mark.parametrize("field,value", [("max_position_pct", 1.5), ("max_open_positions", 0), ("share_mode", "half")])
def test_bad_config_is_refused(field, value):
    from trading_bot.config import ConfigError
    with pytest.raises(ConfigError):
        limits(**{field: value})
