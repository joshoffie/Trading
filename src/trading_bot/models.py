"""Plain data types shared by the bot.

Money and share counts are Decimal everywhere, never float, so a $0.10
rounding error can't creep into cash checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass(frozen=True)
class OrderIntent:
    """An order the model wants to place. Nothing here has been checked yet."""

    symbol: str
    side: Side
    reason: str
    notional_usd: Decimal | None = None  # buys: dollars to spend
    qty: Decimal | None = None  # sells: shares to sell
    sell_all: bool = False  # sells: close the whole position
    stop_price: Decimal | None = None  # buys: protective stop price


@dataclass(frozen=True)
class Position:
    symbol: str
    qty: Decimal
    market_value: Decimal


@dataclass(frozen=True)
class AccountSnapshot:
    """Everything the guardrails need to know about the account right now."""

    equity: Decimal
    settled_cash: Decimal  # cash that is safe to buy with in a cash account
    day_start_equity: Decimal  # equity at the previous close
    positions: dict[str, Position]
    # Symbols with an unfilled buy or sell order, NOT counting the
    # protective stop orders that sit under held positions.
    pending_order_symbols: frozenset[str]
    orders_placed_today: int
    last_prices: dict[str, Decimal]
    market_open: bool


@dataclass(frozen=True)
class ApprovedOrder:
    symbol: str
    side: Side
    reason: str
    qty: Decimal | None  # whole-share buys and all sells
    notional_usd: Decimal | None  # fractional buys
    stop_price: Decimal | None
    est_cost_usd: Decimal  # buys: estimated cash used; sells: 0


@dataclass(frozen=True)
class Rejection:
    intent: OrderIntent | None  # None when the whole reply was unusable
    reasons: tuple[str, ...]


@dataclass
class GuardrailResult:
    approved: list[ApprovedOrder] = field(default_factory=list)
    rejected: list[Rejection] = field(default_factory=list)
    halted_all: bool = False  # nothing at all may be placed this run
    buys_blocked: bool = False  # sells still allowed, buys are not
    notes: list[str] = field(default_factory=list)
