"""Turn the model's reply into OrderIntents, strictly.

The model is told to answer with one JSON object:

    {
      "summary": "one paragraph on what it saw today",
      "orders": [
        {"symbol": "XYZ", "side": "buy", "notional_usd": 50,
         "stop_price": 41.20, "reason": "..."},
        {"symbol": "ABC", "side": "sell", "sell_all": true, "reason": "..."}
      ]
    }

Anything else, including extra keys, missing fields or odd types, rejects
the WHOLE reply. A reply that is half right is treated as wrong, so a
garbled or manipulated answer places nothing.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal

from .models import OrderIntent, Side

SYMBOL_RE = re.compile(r"^[A-Z]{1,5}(\.[A-Z])?$")  # e.g. AAPL, BRK.B
TOP_KEYS = {"summary", "orders"}
ORDER_KEYS = {"symbol", "side", "notional_usd", "qty", "sell_all", "stop_price", "reason"}
MAX_REASON_CHARS = 500
FENCE_RE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class ParseError(ValueError):
    pass


def _reject_constant(name: str):
    raise ParseError(f"reply contains {name}, which isn't a real number")


def _number(order: dict, key: str, index: int) -> Decimal:
    value = order[key]
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise ParseError(f"order {index}: {key} must be a number")
    value = Decimal(value)
    if not value.is_finite() or value <= 0:
        raise ParseError(f"order {index}: {key} must be greater than zero")
    return value


def parse_reply(raw: str) -> tuple[str, list[OrderIntent]]:
    """Return (summary, intents) or raise ParseError."""
    text = raw.strip()
    fenced = FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1)

    try:
        data = json.loads(text, parse_float=Decimal, parse_constant=_reject_constant)
    except json.JSONDecodeError as exc:
        raise ParseError(f"reply isn't valid JSON: {exc.msg}") from exc

    if not isinstance(data, dict):
        raise ParseError("reply must be a JSON object")
    extra = set(data) - TOP_KEYS
    if extra:
        raise ParseError(f"reply has unexpected keys: {sorted(extra)}")
    orders = data.get("orders")
    if not isinstance(orders, list):
        raise ParseError("reply must include an 'orders' list (it can be empty)")
    summary = data.get("summary", "")
    if not isinstance(summary, str):
        raise ParseError("summary must be text")

    intents = [_parse_order(order, i) for i, order in enumerate(orders, start=1)]
    return summary, intents


def _parse_order(order: object, index: int) -> OrderIntent:
    if not isinstance(order, dict):
        raise ParseError(f"order {index} must be an object")
    extra = set(order) - ORDER_KEYS
    if extra:
        raise ParseError(f"order {index} has unexpected keys: {sorted(extra)}")

    symbol = order.get("symbol")
    if not isinstance(symbol, str) or not SYMBOL_RE.match(symbol.strip().upper()):
        raise ParseError(f"order {index}: symbol must be a ticker like XYZ")
    symbol = symbol.strip().upper()

    try:
        side = Side(order.get("side"))
    except ValueError as exc:
        raise ParseError(f"order {index}: side must be 'buy' or 'sell'") from exc

    reason = order.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ParseError(f"order {index}: every order needs a reason")
    if len(reason) > MAX_REASON_CHARS:
        raise ParseError(f"order {index}: reason is over {MAX_REASON_CHARS} characters")

    sell_all = order.get("sell_all", False)
    if not isinstance(sell_all, bool):
        raise ParseError(f"order {index}: sell_all must be true or false")

    if side is Side.BUY:
        if "qty" in order or sell_all:
            raise ParseError(f"order {index}: buys use notional_usd, not qty or sell_all")
        if "notional_usd" not in order:
            raise ParseError(f"order {index}: buy needs notional_usd")
        notional = _number(order, "notional_usd", index)
        stop = _number(order, "stop_price", index) if "stop_price" in order else None
        return OrderIntent(
            symbol=symbol, side=side, reason=reason.strip(),
            notional_usd=notional, stop_price=stop,
        )

    # sell
    if "notional_usd" in order or "stop_price" in order:
        raise ParseError(f"order {index}: sells use qty or sell_all, not notional_usd or stop_price")
    has_qty = "qty" in order
    if has_qty == sell_all:
        raise ParseError(f"order {index}: sell needs exactly one of qty or sell_all")
    qty = _number(order, "qty", index) if has_qty else None
    return OrderIntent(symbol=symbol, side=side, reason=reason.strip(), qty=qty, sell_all=sell_all)
