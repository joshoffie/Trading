"""DRY intents: target weights written down for a person to read.

A DryIntent is not an order and nothing in this package can turn one into
an order. It carries target weights, never share counts, prices, stops,
order types or account identifiers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from . import SYMBOLS
from .rule import MAX_GROSS, SLEEVE_WEIGHT

LABEL = "DRY_INTENT"


@dataclass(frozen=True)
class DryIntent:
    kind: str  # "weekly" or "halt"
    decided_after_close_of: date
    eligible_session: date | None  # next regular session; None if the calendar ends first
    targets: dict[str, Decimal]
    increases_allowed: bool  # False during the 8% freeze or after a halt
    reasons: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.kind not in ("weekly", "halt"):
            raise ValueError(f"unknown intent kind {self.kind!r}")
        if set(self.targets) != set(SYMBOLS):
            raise ValueError("targets must cover exactly the four symbols")
        for sym, w in self.targets.items():
            if w not in (Decimal(0), SLEEVE_WEIGHT):
                raise ValueError(f"{sym}: target must be 0 or {SLEEVE_WEIGHT}")
        if sum(self.targets.values(), Decimal(0)) > MAX_GROSS:
            raise ValueError("target gross above 40%")
        if self.kind == "halt" and any(self.targets.values()):
            raise ValueError("a halt intent must target zero everywhere")
        if self.eligible_session is not None and self.eligible_session <= self.decided_after_close_of:
            raise ValueError("an intent is never eligible at or before its deciding close")
