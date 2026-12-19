"""Closing-drawdown risk rule, separate from the weekly rule.

Measured on closing equity only, against the highest closing equity so far:

  - drawdown >= 8%: FREEZE. Targets may not raise any sleeve above its
    current size; trims are still allowed. The freeze ends when closing
    equity is back at its prior closing peak (drawdown <= 0).
  - drawdown >= 12%: HALT. Persistent: it never clears on its own. A
    zero target for every symbol becomes eligible on the next regular
    session, and every later target is zero too.

These produce DRY intents only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext

FREEZE_DRAWDOWN = Decimal("0.08")
HALT_DRAWDOWN = Decimal("0.12")
FREEZE_RELEASE_DRAWDOWN = Decimal("0")  # "recovered" = back at the prior closing peak


@dataclass(frozen=True)
class RiskEvent:
    session: date
    event: str  # "freeze", "freeze_released", "halt"
    drawdown: Decimal


@dataclass
class RiskState:
    peak_close_equity: Decimal | None = None
    frozen: bool = False
    halted: bool = False
    halted_on: date | None = None
    events: list[RiskEvent] = field(default_factory=list)

    def on_close(self, session: date, equity: Decimal) -> Decimal:
        """Update with a session's closing equity. Returns the drawdown."""
        if equity <= 0:
            raise ValueError("closing equity must be above zero")
        if self.peak_close_equity is None or equity > self.peak_close_equity:
            self.peak_close_equity = equity
        with localcontext() as ctx:
            ctx.prec = 40
            drawdown = 1 - equity / self.peak_close_equity

        if not self.halted and drawdown >= HALT_DRAWDOWN:
            self.halted = True
            self.halted_on = session
            self.events.append(RiskEvent(session, "halt", drawdown))
        if not self.frozen and drawdown >= FREEZE_DRAWDOWN:
            self.frozen = True
            self.events.append(RiskEvent(session, "freeze", drawdown))
        elif self.frozen and drawdown <= FREEZE_RELEASE_DRAWDOWN:
            self.frozen = False
            self.events.append(RiskEvent(session, "freeze_released", drawdown))
        return drawdown

    @property
    def increases_allowed(self) -> bool:
        return not self.frozen and not self.halted
