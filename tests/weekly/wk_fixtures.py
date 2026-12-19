"""Synthetic local datasets. Every price here is made up."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path

SYMS = ("SPY", "EFA", "IEF", "GLD")
START = date(2024, 1, 1)  # a Monday


def weekdays(n_weeks: int, start: date = START, holidays=frozenset()) -> list[date]:
    assert start.weekday() == 0
    out = []
    for w in range(n_weeks):
        for k in range(5):
            d = start + timedelta(days=7 * w + k)
            if d not in holidays:
                out.append(d)
    return out


def write_dataset(
    root: Path,
    sessions: list[date],
    closes: dict[str, list],
    *,
    opens: dict[str, list] | None = None,
    distributions: dict[str, dict[date, str]] | None = None,
    future_sessions: list[date] = (),
    early_close: frozenset = frozenset(),
) -> Path:
    """Write calendar.csv (data sessions + future sessions), bars and
    distributions. Default open = previous close (first open = first close)."""
    root = Path(root)
    (root / "bars").mkdir(parents=True, exist_ok=True)
    (root / "distributions").mkdir(parents=True, exist_ok=True)
    cal = ["session,close_et"] + [
        f"{d.isoformat()},{'13:00' if d in early_close else '16:00'}"
        for d in list(sessions) + list(future_sessions)
    ]
    (root / "calendar.csv").write_text("\n".join(cal) + "\n")
    for sym in SYMS:
        c = [D(str(x)) for x in closes[sym]]
        assert len(c) == len(sessions), sym
        if opens and sym in opens:
            o = [D(str(x)) for x in opens[sym]]
        else:
            o = [c[0]] + c[:-1]
        rows = ["date,open,close"] + [
            f"{d.isoformat()},{o[i]},{c[i]}" for i, d in enumerate(sessions)
        ]
        (root / "bars" / f"{sym}.csv").write_text("\n".join(rows) + "\n")
        dist = (distributions or {}).get(sym, {})
        drows = ["ex_date,amount"] + [f"{d.isoformat()},{a}" for d, a in sorted(dist.items())]
        (root / "distributions" / f"{sym}.csv").write_text("\n".join(drows) + "\n")
    return root


def ramp(n: int, start=100, step="0.1") -> list[D]:
    return [D(str(start)) + D(step) * i for i in range(n)]


def standard(root: Path, n_weeks: int = 45, holidays=frozenset(), **kw) -> tuple[Path, list[date]]:
    """Rising prices for all four symbols, plus one future week in the calendar."""
    sessions = weekdays(n_weeks, holidays=holidays)
    future = weekdays(1, start=START + timedelta(weeks=n_weeks))
    closes = kw.pop("closes", None) or {s: ramp(len(sessions)) for s in SYMS}
    write_dataset(root, sessions, closes, future_sessions=future, **kw)
    return root, sessions


def scenario(root: Path, n_weeks: int, price, *, holidays=frozenset(), distributions=None, opens=None):
    """Dataset whose close for (symbol, session index, day) is ``price(...)``,
    plus one future week in the calendar."""
    sessions = weekdays(n_weeks, holidays=holidays)
    future = weekdays(1, start=START + timedelta(weeks=n_weeks))
    closes = {s: [price(s, i, d) for i, d in enumerate(sessions)] for s in SYMS}
    write_dataset(root, sessions, closes, opens=opens, distributions=distributions, future_sessions=future)
    return root, sessions, closes


def growth(i: int, rate: str = "1.01") -> D:
    """Steady compounding path: 100 * rate**i, rounded to 6 places."""
    return (D(100) * D(rate) ** i).quantize(D("0.000001"))
