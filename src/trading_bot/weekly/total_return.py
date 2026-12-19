"""Forward total-return closes.

TR(first session) = split-adjusted close on the first evaluated session.
TR(t) = TR(t-1) * (close(t) + distribution(t)) / close(t-1)

where distribution(t) is the split-adjusted cash distribution whose ex-date
is t (zero if none). Distributions on or before the first evaluated session
are outside the window and ignored. The level is arbitrary; only ratios
matter to the weekly rule.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, localcontext

from .data import Bar, DataError

PRECISION = 40


def total_return_closes(
    bars: tuple[Bar, ...], distributions: dict[date, Decimal], start: date
) -> dict[date, Decimal]:
    out: dict[date, Decimal] = {}
    prev_close: Decimal | None = None
    prev_tr: Decimal | None = None
    with localcontext() as ctx:
        ctx.prec = PRECISION
        for bar in bars:
            if bar.day < start:
                continue
            if prev_close is None:
                tr = bar.close
            else:
                dist = distributions.get(bar.day, Decimal(0))
                if dist >= prev_close:
                    raise DataError(
                        f"distribution {dist} on {bar.day} is not below the prior "
                        f"close {prev_close}; check split adjustment"
                    )
                tr = prev_tr * (bar.close + dist) / prev_close
            out[bar.day] = tr
            prev_close, prev_tr = bar.close, tr
    return out
