"""Daily swing-trading bot: the model proposes, the guardrails decide.

DISABLED: the model-driven order scaffold in this package (guardrails.py,
parse.py, models.py, config.py) has no runner and nothing calls it. Its
per-order stop prices belong to that design only. The active code is the
deterministic weekly rule in ``trading_bot.weekly``, which produces dry
targets and never imports this scaffold.
"""
