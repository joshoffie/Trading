"""The weekly rule and the log-only daily exit diagnostic.

Weekly rule (decides targets): after the close of the last scheduled
session of a week, a symbol is IN when its total-return close is strictly
above the mean of its last 40 completed week closes, counting the week
that just closed. IN means a 10% target; otherwise 0%. Fewer than 40
completed weeks means 0% (warm-up). The target becomes eligible on the next
regular session, never at the deciding close.

Daily exit diagnostic (decides nothing): each session's total-return close
compared with the mean of the 39 completed week closes before the current
week. Note that ``close > mean(39 previous)`` is algebraically the same test
as ``close > mean(39 previous + this close)``, so the diagnostic shows what
the weekly rule would say if the week ended today. It is written to the log
and cannot change any target.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext

LOOKBACK_WEEKS = 40
DIAGNOSTIC_WEEKS = LOOKBACK_WEEKS - 1
SLEEVE_WEIGHT = Decimal("0.10")
MAX_GROSS = Decimal("0.40")
PRECISION = 40


@dataclass(frozen=True)
class WeeklySignal:
    symbol: str
    week_close_session: date
    tr_close: Decimal
    mean_40w: Decimal | None  # None during warm-up
    above: bool  # strictly above the mean; False during warm-up

    @property
    def target(self) -> Decimal:
        return SLEEVE_WEIGHT if self.above else Decimal(0)


@dataclass(frozen=True)
class ExitDiagnostic:
    """LOG ONLY. Nothing reads this to set a target."""

    symbol: str
    session: date
    tr_close: Decimal
    mean_prev_39w: Decimal | None
    at_or_below: bool | None  # None during warm-up


def weekly_signal(symbol: str, week_closes: list[tuple[date, Decimal]]) -> WeeklySignal:
    """``week_closes``: completed week closes, oldest first, ending with the
    week that just closed."""
    if not week_closes:
        raise ValueError("no completed weeks")
    day, tr = week_closes[-1]
    if len(week_closes) < LOOKBACK_WEEKS:
        return WeeklySignal(symbol, day, tr, None, False)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        window = [v for _, v in week_closes[-LOOKBACK_WEEKS:]]
        mean = sum(window, Decimal(0)) / LOOKBACK_WEEKS
    return WeeklySignal(symbol, day, tr, mean, tr > mean)


def exit_diagnostic(
    symbol: str, session: date, tr_close: Decimal, previous_week_closes: list[Decimal]
) -> ExitDiagnostic:
    """``previous_week_closes``: completed week closes from weeks BEFORE the
    current one, oldest first."""
    if len(previous_week_closes) < DIAGNOSTIC_WEEKS:
        return ExitDiagnostic(symbol, session, tr_close, None, None)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        mean = sum(previous_week_closes[-DIAGNOSTIC_WEEKS:], Decimal(0)) / DIAGNOSTIC_WEEKS
    return ExitDiagnostic(symbol, session, tr_close, mean, not (tr_close > mean))
