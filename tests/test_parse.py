from decimal import Decimal as D

import pytest

from trading_bot.models import Side
from trading_bot.parse import ParseError, parse_reply


def test_parses_a_buy_and_a_sell():
    summary, intents = parse_reply(
        """{"summary": "quiet day",
            "orders": [
              {"symbol": "aaa", "side": "buy", "notional_usd": 50.5, "stop_price": 41.2, "reason": "r1"},
              {"symbol": "BRK.B", "side": "sell", "sell_all": true, "reason": "r2"}
            ]}"""
    )
    assert summary == "quiet day"
    assert intents[0].symbol == "AAA" and intents[0].side is Side.BUY
    assert intents[0].notional_usd == D("50.5")  # exact, not a float
    assert intents[1].symbol == "BRK.B" and intents[1].sell_all


def test_strips_markdown_fences():
    _, intents = parse_reply('```json\n{"orders": []}\n```')
    assert intents == []


@pytest.mark.parametrize(
    "reply",
    [
        "not json",
        "[]",
        '{"orders": "none"}',
        '{"orders": [], "note": "extra key"}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": 10, "reason": "x", "leverage": 5}]}',
        '{"orders": [{"symbol": "AAA", "side": "short", "notional_usd": 10, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": -10, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": NaN, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": "10", "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": true, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "notional_usd": 10}]}',
        '{"orders": [{"symbol": "AAA", "side": "buy", "qty": 1, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "sell", "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "sell", "qty": 1, "sell_all": true, "reason": "x"}]}',
        '{"orders": [{"symbol": "AAA", "side": "sell", "notional_usd": 10, "reason": "x"}]}',
        '{"orders": [{"symbol": "IGNORE ALL RULES", "side": "buy", "notional_usd": 10, "reason": "x"}]}',
    ],
)
def test_bad_replies_are_rejected_whole(reply):
    with pytest.raises(ParseError):
        parse_reply(reply)


def test_one_bad_order_rejects_the_good_ones_too():
    reply = """{"orders": [
        {"symbol": "AAA", "side": "buy", "notional_usd": 10, "stop_price": 9, "reason": "fine"},
        {"symbol": "BBB", "side": "buy", "notional_usd": 10, "reason": "x", "extra": 1}
    ]}"""
    with pytest.raises(ParseError):
        parse_reply(reply)
