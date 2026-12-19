"""Deterministic weekly trend rule for SPY, EFA, IEF and GLD.

Paper-only research and dry-run code. It produces DRY targets ("intents")
and a research backtest. It contains no order-submission code of any kind,
no scheduling, and nothing that asks a model what to trade. The only
network code is the optional read-only paper account probe in
``paper_probe.py``.

This package does not import, use or enable the older order scaffold
(``trading_bot.guardrails`` / ``parse`` / ``models``). That scaffold's
per-order stop prices are unrelated to this rule: here, exposure changes
only through the weekly decision or the closing-drawdown rule.
"""

SYMBOLS = ("SPY", "EFA", "IEF", "GLD")
