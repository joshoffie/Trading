"""Hard limits between the model and your money.

The model proposes; this module decides what may actually be placed. It is
plain code with no AI in it, so a bad news article, a confused model or a
prompt injection can't talk its way past these checks.

Rules, in the order they apply:

Whole run stops (nothing placed):
  - kill switch file exists
  - market is closed
  - the model proposed more orders than max_intents_per_run

Buys stop, sells still allowed (selling only reduces risk):
  - equity is below equity_floor_usd
  - equity fell more than max_daily_loss_pct since the previous close

Every order:
  - one order per symbol per run
  - no new order for a symbol that already has an unfilled order
  - daily order cap

Sells:
  - only shares you hold (no short selling), never more than you hold

Buys:
  - ticker must be on your allowlist (an empty allowlist allows nothing)
  - needs a current price and a stop below it, not too far below
  - at least min_order_usd
  - position after the buy stays under both max_position_usd and
    max_position_pct of equity
  - max_open_positions
  - only settled cash, minus cash_reserve_usd
  - in whole-share mode, must afford at least one whole share
"""

from __future__ import annotations

from decimal import ROUND_DOWN, Decimal

from .config import Limits
from .models import (
    AccountSnapshot,
    ApprovedOrder,
    GuardrailResult,
    OrderIntent,
    Rejection,
    Side,
)

CENT = Decimal("0.01")


def usd(value: Decimal) -> str:
    return f"${value.quantize(CENT)}"


def pct(fraction: Decimal) -> str:
    return f"{(fraction * 100).normalize():f}%"


def check(
    intents: list[OrderIntent],
    snapshot: AccountSnapshot,
    limits: Limits,
    *,
    kill_switch_active: bool,
) -> GuardrailResult:
    result = GuardrailResult()

    # --- whole-run stops -------------------------------------------------
    stop_reason = None
    if kill_switch_active:
        stop_reason = "kill switch is on"
    elif not snapshot.market_open:
        stop_reason = "market is closed"
    elif len(intents) > limits.max_intents_per_run:
        stop_reason = (
            f"model proposed {len(intents)} orders, over the limit of "
            f"{limits.max_intents_per_run}; whole batch rejected"
        )
    if stop_reason:
        result.halted_all = True
        result.notes.append(stop_reason)
        result.rejected = [Rejection(i, (stop_reason,)) for i in intents]
        return result

    # --- buy stops -------------------------------------------------------
    buy_block = None
    if snapshot.equity < limits.equity_floor_usd:
        buy_block = (
            f"equity {usd(snapshot.equity)} is below your floor of "
            f"{usd(limits.equity_floor_usd)}"
        )
    elif snapshot.day_start_equity > 0:
        loss_line = snapshot.day_start_equity * (1 - limits.max_daily_loss_pct)
        if snapshot.equity < loss_line:
            buy_block = (
                f"daily loss limit hit: equity {usd(snapshot.equity)} vs "
                f"{usd(snapshot.day_start_equity)} at the last close"
            )
    if buy_block:
        result.buys_blocked = True
        result.notes.append(f"buys blocked: {buy_block}")

    # --- per-order checks ------------------------------------------------
    orders_left = limits.max_orders_per_day - snapshot.orders_placed_today
    cash_left = snapshot.settled_cash - limits.cash_reserve_usd
    held = {s for s, p in snapshot.positions.items() if p.qty > 0}
    seen: set[str] = set()

    # Sells first: they free up position slots. In a cash account their
    # proceeds don't settle today, so they never add to cash_left.
    ordered = [i for i in intents if i.side is Side.SELL] + [
        i for i in intents if i.side is Side.BUY
    ]

    for intent in ordered:
        sym = intent.symbol
        reasons: list[str] = []

        if sym in seen:
            reasons.append("more than one order for this ticker in one run")
        if sym in snapshot.pending_order_symbols:
            reasons.append("this ticker already has an unfilled order")
        if orders_left <= 0:
            reasons.append(f"daily order cap of {limits.max_orders_per_day} reached")

        if intent.side is Side.SELL:
            approved = _check_sell(intent, snapshot, reasons)
        else:
            approved = _check_buy(
                intent, snapshot, limits, reasons,
                buy_block=buy_block, cash_left=cash_left,
                open_count=len(held), held=held,
            )

        seen.add(sym)
        if reasons or approved is None:
            result.rejected.append(Rejection(intent, tuple(reasons)))
            continue

        result.approved.append(approved)
        orders_left -= 1
        if approved.side is Side.BUY:
            cash_left -= approved.est_cost_usd
            held.add(sym)
        elif intent.sell_all:
            held.discard(sym)

    return result


def _check_sell(
    intent: OrderIntent, snapshot: AccountSnapshot, reasons: list[str]
) -> ApprovedOrder | None:
    pos = snapshot.positions.get(intent.symbol)
    if pos is None or pos.qty <= 0:
        reasons.append("you don't hold this; selling it would be a short sale")
        return None
    qty = pos.qty if intent.sell_all else intent.qty
    if qty is None or qty <= 0:
        reasons.append("sell quantity must be above zero")
        return None
    if qty > pos.qty:
        reasons.append(f"tried to sell {qty} shares but you hold {pos.qty} (no shorting)")
        return None
    if reasons:
        return None
    return ApprovedOrder(
        symbol=intent.symbol, side=Side.SELL, reason=intent.reason,
        qty=qty, notional_usd=None, stop_price=None, est_cost_usd=Decimal(0),
    )


def _check_buy(
    intent: OrderIntent,
    snapshot: AccountSnapshot,
    limits: Limits,
    reasons: list[str],
    *,
    buy_block: str | None,
    cash_left: Decimal,
    open_count: int,
    held: set[str],
) -> ApprovedOrder | None:
    sym = intent.symbol
    if buy_block:
        reasons.append(f"buys blocked: {buy_block}")
    if sym not in limits.allowed_symbols:
        reasons.append("not on your allowlist")

    notional = intent.notional_usd
    if notional is None or notional <= 0:
        reasons.append("buy needs a dollar amount above zero")
        return None
    if notional < limits.min_order_usd:
        reasons.append(f"{usd(notional)} is under the minimum order of {usd(limits.min_order_usd)}")

    price = snapshot.last_prices.get(sym)
    if price is None or price <= 0:
        reasons.append("no current price for this ticker")
        return None

    stop = intent.stop_price
    if stop is None:
        reasons.append("every buy needs a stop price")
    elif stop >= price:
        reasons.append(f"stop {usd(stop)} must be below the current price {usd(price)}")
    elif stop < price * (1 - limits.max_stop_distance_pct):
        reasons.append(
            f"stop {usd(stop)} is more than {pct(limits.max_stop_distance_pct)} "
            f"below the current price {usd(price)}"
        )

    qty: Decimal | None = None
    if limits.share_mode == "whole":
        padded_price = price * (1 + limits.price_buffer_pct)
        qty = (notional / padded_price).to_integral_value(rounding=ROUND_DOWN)
        if qty < 1:
            reasons.append(f"{usd(notional)} can't buy one whole share at {usd(price)}")
            return None
        cost = qty * padded_price
        order_notional = None
    else:
        cost = notional
        order_notional = notional

    pos = snapshot.positions.get(sym)
    existing = pos.market_value if pos is not None and pos.qty > 0 else Decimal(0)
    cap = min(limits.max_position_usd, limits.max_position_pct * snapshot.equity)
    if existing + cost > cap:
        reasons.append(
            f"position would be {usd(existing + cost)}, over your cap of {usd(cap)}"
        )
    if sym not in held and open_count >= limits.max_open_positions:
        reasons.append(f"already at the max of {limits.max_open_positions} open positions")
    if cost > cash_left:
        reasons.append(
            f"needs {usd(cost)} but only {usd(max(cash_left, Decimal(0)))} of settled "
            "cash is free after your reserve"
        )

    if reasons:
        return None
    return ApprovedOrder(
        symbol=sym, side=Side.BUY, reason=intent.reason,
        qty=qty, notional_usd=order_notional, stop_price=stop, est_cost_usd=cost,
    )
