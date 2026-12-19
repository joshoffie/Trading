"""Replay the rule over local data: shadow portfolio, dry intents and logs.

Research fill model: a target eligible on session E is applied at E's
official open (split-adjusted). That is a proxy used by the research
backtest. A 9:45-10:00 ET paper window would be a separate measurement and
is not implemented here.

Accounting:
  - Units held at a session's prior close are entitled to that session's
    ex-date distribution. The cash is credited at the start of the session,
    before any rebalance at the open. Units bought at that open get none.
  - Cash earns nothing. No fees or slippage. Fractional units.
  - Each eligible target resets every sleeve to target weight x equity at
    the open. While increases are not allowed (freeze or halt), no sleeve
    may grow: it becomes min(target value, current value).

Order of events on each session:
  start  -> credit ex-date distributions to units held at the prior close
  open   -> apply the target eligible today, if any
  close  -> closing equity, drawdown rule, log-only diagnostic, and on the
            week's last scheduled session the weekly decision. Any new
            intent is eligible on the NEXT regular session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Callable

from . import SYMBOLS
from .data import MarketData, check_complete
from .intents import DryIntent
from .risk import HALT_DRAWDOWN, RiskState
from .rule import ExitDiagnostic, WeeklySignal, exit_diagnostic, weekly_signal
from .sessions import next_session, week_end_days
from .total_return import total_return_closes

FILL_MODEL = (
    "research proxy: each eligible target is applied at the official open of "
    "its eligibility session; a 9:45-10:00 ET paper window is a separate "
    "measurement and is not implemented or deployed"
)
PRECISION = 40
ZERO = Decimal(0)


@dataclass(frozen=True)
class Rebalance:
    """A simulated reset of sleeve weights in the research replay."""

    session: date
    intent_kind: str
    decided_after_close_of: date
    equity_open: Decimal
    weights_before: dict[str, Decimal]
    weights_after: dict[str, Decimal]
    units_before: dict[str, Decimal]
    units_after: dict[str, Decimal]


@dataclass
class Replay:
    start: date
    through: date
    sessions: list[date]
    equity_close: dict[date, Decimal] = field(default_factory=dict)
    drawdown: dict[date, Decimal] = field(default_factory=dict)
    intents: list[DryIntent] = field(default_factory=list)
    rebalances: list[Rebalance] = field(default_factory=list)
    signals: list[WeeklySignal] = field(default_factory=list)
    diagnostics: list[ExitDiagnostic] = field(default_factory=list)  # LOG ONLY
    diagnostic_errors: list[str] = field(default_factory=list)
    risk: RiskState = field(default_factory=RiskState)
    units: dict[str, Decimal] = field(default_factory=dict)
    cash: Decimal = ZERO
    pending: DryIntent | None = None
    closes: dict[str, dict[date, Decimal]] = field(default_factory=dict)


def _zeros() -> dict[str, Decimal]:
    return {sym: ZERO for sym in SYMBOLS}


def replay(
    md: MarketData,
    through: date,
    *,
    start_equity: Decimal = Decimal(1),
    diagnostic: Callable[..., ExitDiagnostic] = exit_diagnostic,
) -> Replay:
    start = check_complete(md, through)
    calendar = md.calendar
    week_ends = week_end_days(calendar)
    sessions = [s.day for s in calendar if start <= s.day <= through]
    opens = {sym: {b.day: b.open for b in md.bars[sym] if b.day >= start} for sym in SYMBOLS}
    closes = {sym: {b.day: b.close for b in md.bars[sym] if b.day >= start} for sym in SYMBOLS}
    tr = {sym: total_return_closes(md.bars[sym], md.distributions[sym], start) for sym in SYMBOLS}

    rep = Replay(start=start, through=through, sessions=sessions, closes=closes)
    rep.units = _zeros()
    rep.cash = start_equity
    week_closes: dict[str, list[tuple[date, Decimal]]] = {sym: [] for sym in SYMBOLS}

    with localcontext() as ctx:
        ctx.prec = PRECISION
        for i, day in enumerate(sessions):
            # start of session: ex-date distributions to units held at the prior close
            if i > 0:
                for sym in SYMBOLS:
                    dist = md.distributions[sym].get(day)
                    if dist is not None and rep.units[sym] != 0:
                        rep.cash += rep.units[sym] * dist

            # open: apply the target that is eligible today
            if rep.pending is not None:
                if rep.pending.eligible_session != day:
                    raise RuntimeError("internal: an eligible session was skipped")
                _rebalance(rep, rep.pending, day, {s: opens[s][day] for s in SYMBOLS})
                rep.pending = None

            # close
            equity = rep.cash + sum((rep.units[s] * closes[s][day] for s in SYMBOLS), ZERO)
            rep.equity_close[day] = equity
            dd = rep.risk.on_close(day, equity)
            rep.drawdown[day] = dd
            halted_today = rep.risk.halted and rep.risk.halted_on == day

            # log-only diagnostic: gets copies, and its failures are contained
            for sym in SYMBOLS:
                try:
                    rep.diagnostics.append(
                        diagnostic(sym, day, tr[sym][day], [v for _, v in week_closes[sym]])
                    )
                except Exception as exc:  # noqa: BLE001 - diagnostics must never stop the rule
                    rep.diagnostic_errors.append(f"{day} {sym}: {type(exc).__name__}")

            new: DryIntent | None = None
            nxt = next_session(calendar, day)
            if day in week_ends:
                sigs = []
                for sym in SYMBOLS:
                    week_closes[sym].append((day, tr[sym][day]))
                    sig = weekly_signal(sym, week_closes[sym])
                    rep.signals.append(sig)
                    sigs.append(sig)
                if rep.risk.halted:
                    new = DryIntent(
                        "halt", day, nxt, _zeros(), False,
                        (f"persistent halt since {rep.risk.halted_on}",),
                    )
                else:
                    reasons = tuple(_signal_reason(s) for s in sigs)
                    if rep.risk.frozen:
                        reasons += ("8% closing-drawdown freeze: no sleeve may increase",)
                    new = DryIntent(
                        "weekly", day, nxt, {s.symbol: s.target for s in sigs},
                        rep.risk.increases_allowed, reasons,
                    )
            if halted_today and (new is None or new.kind != "halt"):
                new = DryIntent(
                    "halt", day, nxt, _zeros(), False,
                    (f"closing drawdown reached {HALT_DRAWDOWN * 100:.0f}%: persistent halt",),
                )
            if new is not None:
                rep.intents.append(new)
                rep.pending = new
    return rep


def _signal_reason(sig: WeeklySignal) -> str:
    if sig.mean_40w is None:
        return f"{sig.symbol}: warm-up, fewer than 40 completed weeks"
    word = "above" if sig.above else "not above"
    return f"{sig.symbol}: total-return close {word} its 40-week mean"


def _rebalance(rep: Replay, intent: DryIntent, day: date, opens: dict[str, Decimal]) -> None:
    value = {s: rep.units[s] * opens[s] for s in SYMBOLS}
    equity_open = rep.cash + sum(value.values(), ZERO)
    units_before = dict(rep.units)
    for sym in SYMBOLS:
        target_value = intent.targets[sym] * equity_open
        if intent.targets[sym] == 0:
            new_units = ZERO
        elif not intent.increases_allowed and target_value >= value[sym]:
            new_units = rep.units[sym]  # frozen: keep exactly, never grow
        else:
            new_units = target_value / opens[sym]
        rep.cash -= (new_units - rep.units[sym]) * opens[sym]
        rep.units[sym] = new_units
    if rep.cash < -Decimal("1e-20"):
        raise RuntimeError("internal: replay cash went negative")
    rep.rebalances.append(
        Rebalance(
            session=day,
            intent_kind=intent.kind,
            decided_after_close_of=intent.decided_after_close_of,
            equity_open=equity_open,
            weights_before={s: value[s] / equity_open for s in SYMBOLS},
            weights_after={s: rep.units[s] * opens[s] / equity_open for s in SYMBOLS},
            units_before=units_before,
            units_after=dict(rep.units),
        )
    )


def summarize(rep: Replay, start_equity: Decimal = Decimal(1)) -> dict:
    final = rep.equity_close[rep.through]
    return {
        "evaluation_start": rep.start,
        "evaluation_end": rep.through,
        "sessions": len(rep.sessions),
        "weekly_decisions": len(rep.signals) // len(SYMBOLS),
        "dry_intents": len(rep.intents),
        "simulated_rebalances": len(rep.rebalances),
        "final_equity_normalized": final / start_equity,
        "total_return": final / start_equity - 1,
        "max_closing_drawdown": max(rep.drawdown.values()),
        "risk_events": [
            {"session": e.session, "event": e.event, "drawdown": e.drawdown} for e in rep.risk.events
        ],
        "halted_on": rep.risk.halted_on,
        "diagnostic_log_entries": len(rep.diagnostics),
        "diagnostic_at_or_below_count": sum(1 for d in rep.diagnostics if d.at_or_below),
        "diagnostic_errors": len(rep.diagnostic_errors),
        "fill_model": FILL_MODEL,
    }
