"""Dry run: what the weekly rule says as of a given time. Places nothing.

    python -m trading_bot.weekly.dryrun --data DIR \\
        --as-of 2026-12-18T18:00:00-05:00 [--state FILE] [--out FILE] \\
        [--probe-paper-account]

  - Deterministic: the same data, run time and state file give
    byte-identical output. The run time is always passed in, never read
    from the clock. (The optional probe section is the only exception.)
  - No scheduling: run it by hand.
  - Stops with an error, and writes nothing, on incomplete, outdated,
    repeated or out-of-order data, an outdated calendar, or a run time
    earlier than the last one recorded in the state file.
  - The state file only records the last session processed and a halt. A
    halt is never cleared by this program; clearing it is a deliberate
    human edit of that file.
  - The paper account probe runs only with --probe-paper-account AND both
    paper credential variables set for that run. Without the flag, the
    environment is not read at all.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from . import SYMBOLS
from .data import DataError, MarketData, load_market_data
from .engine import FILL_MODEL, replay
from .intents import DryIntent
from .paper_probe import ProbeError, probe_paper_account
from .report import dumps, intent_dict
from .sessions import last_completed_session, next_session

NOTICE = "Dry targets only. This program contains no order-submission code and places nothing."
STATE_VERSION = 1
STATE_KEYS = {"version", "last_session", "halted_on"}


@dataclass(frozen=True)
class RunState:
    last_session: date
    halted_on: date | None


def parse_as_of(text: str) -> datetime:
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise DataError("--as-of must be an ISO time with a UTC offset") from None
    if value.tzinfo is None or value.utcoffset() is None:
        raise DataError("--as-of must include a UTC offset, e.g. -05:00")
    return value


def _state_date(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise DataError("state file has an unexpected shape")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise DataError("state file has an unexpected shape") from None


def load_state(path: Path) -> RunState | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise DataError("state file is not valid JSON") from None
    if not isinstance(data, dict) or set(data) != STATE_KEYS or data["version"] != STATE_VERSION:
        raise DataError("state file has an unexpected shape")
    last = _state_date(data["last_session"])
    halted = None if data["halted_on"] is None else _state_date(data["halted_on"])
    if halted is not None and halted > last:
        raise DataError("state file has a halt dated after its last session")
    return RunState(last, halted)


def write_state(path: Path, state: RunState) -> None:
    payload = {
        "version": STATE_VERSION,
        "last_session": state.last_session.isoformat(),
        "halted_on": state.halted_on.isoformat() if state.halted_on else None,
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def build_report(md: MarketData, as_of: datetime, state: RunState | None) -> tuple[dict, RunState]:
    last = last_completed_session(md.calendar, as_of)
    if state is not None and last.day < state.last_session:
        raise DataError(
            f"run time is before the last run recorded in the state file "
            f"({state.last_session}): out-of-order run"
        )
    rep = replay(md, last.day)
    nxt = next_session(md.calendar, last.day)

    halts = [d for d in (rep.risk.halted_on, state.halted_on if state else None) if d is not None]
    halted_on = min(halts) if halts else None
    if rep.risk.halted and state is not None and state.halted_on is not None:
        halt_source = "replay_and_state_file"
    elif rep.risk.halted:
        halt_source = "replay"
    elif halted_on is not None:
        halt_source = "state_file"
    else:
        halt_source = None

    latest = rep.intents[-1] if rep.intents else None
    if halt_source == "state_file":
        latest = DryIntent(
            "halt", last.day, nxt, {s: Decimal(0) for s in SYMBOLS}, False,
            (f"persistent halt recorded in the state file on {halted_on}",),
        )

    week = rep.signals[-len(SYMBOLS):] if rep.signals else []
    equity = rep.equity_close[last.day]
    report = {
        "kind": "DRY_RUN_REPORT",
        "notice": NOTICE,
        "as_of": as_of.isoformat(),
        "evaluation_start": rep.start,
        "last_completed_session": last.day,
        "next_regular_session": nxt,
        "fill_model": FILL_MODEL,
        "data_checks": "passed",
        "latest_weekly_decision": {
            "after_close_of": week[0].week_close_session,
            "symbols": {
                s.symbol: {
                    "tr_close": s.tr_close,
                    "mean_40w": s.mean_40w,
                    "strictly_above": s.above,
                    "target_weight": s.target,
                }
                for s in week
            },
        } if week else None,
        "risk": {
            "closing_drawdown": rep.drawdown[last.day],
            "frozen": rep.risk.frozen,
            "halted": halted_on is not None,
            "halted_on": halted_on,
            "halt_source": halt_source,
        },
        "dry_intent": intent_dict(latest, last.day) if latest else None,
        "exit_diagnostic_log_only": {
            d.symbol: {
                "tr_close": d.tr_close,
                "mean_prev_39w": d.mean_prev_39w,
                "at_or_below": d.at_or_below,
            }
            for d in rep.diagnostics
            if d.session == last.day
        },
        "shadow_portfolio": {
            "equity_close_normalized": equity,
            "weights_at_close": {
                s: rep.units[s] * rep.closes[s][last.day] / equity for s in SYMBOLS
            },
        },
        "paper_account_probe": {"ran": False},
    }
    return report, RunState(last.day, halted_on)


def main(argv=None, *, env=None, opener=None, stdout=None, stderr=None) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    parser = argparse.ArgumentParser(prog="trading_bot.weekly.dryrun", description=NOTICE)
    parser.add_argument("--data", required=True, help="local data directory")
    parser.add_argument("--as-of", required=True, help="run time, ISO with UTC offset")
    parser.add_argument("--state", help="local state file (records halts)")
    parser.add_argument("--out", help="write the JSON report here instead of stdout")
    parser.add_argument(
        "--probe-paper-account", action="store_true",
        help="also GET the paper account status (needs paper credentials in the environment)",
    )
    args = parser.parse_args(argv)

    try:
        as_of = parse_as_of(args.as_of)
        md = load_market_data(args.data)
        state_path = Path(args.state) if args.state else None
        state = load_state(state_path) if state_path else None
        report, new_state = build_report(md, as_of, state)
    except DataError as exc:
        print(f"error: {exc}", file=stderr)
        return 2

    code = 0
    if args.probe_paper_account:
        try:
            summary = probe_paper_account(env if env is not None else os.environ, opener=opener)
            report["paper_account_probe"] = {
                "ran": True,
                "ok": True,
                "status": summary.status,
                "currency": summary.currency,
                "trading_blocked": summary.trading_blocked,
                "account_blocked": summary.account_blocked,
            }
        except ProbeError as exc:
            report["paper_account_probe"] = {"ran": True, "ok": False, "error": str(exc)}
            code = 3

    text = dumps(report)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        stdout.write(text)
    if state_path is not None:
        write_state(state_path, new_state)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
