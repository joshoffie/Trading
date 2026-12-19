"""Research backtest of the weekly rule over local data. Places nothing.

    python -m trading_bot.weekly.backtest --data DIR [--through YYYY-MM-DD] [--out FILE]

Fills use the research proxy described in ``engine.FILL_MODEL``. Results
are normalized to a starting equity of 1.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from .data import DataError, MarketData, load_market_data
from .engine import replay, summarize
from .report import dumps, intent_dict

NOTICE = "Research backtest of dry targets. No orders exist or are placed."


def common_end(md: MarketData) -> date:
    ends = {bars[-1].day for bars in md.bars.values()}
    if len(ends) != 1:
        raise DataError(f"symbols end on different sessions: {sorted(d.isoformat() for d in ends)}")
    return ends.pop()


def trim(md: MarketData, through: date) -> MarketData:
    return replace(md, bars={s: tuple(b for b in bars if b.day <= through) for s, bars in md.bars.items()})


def run(data_dir: str | Path, through: date | None = None) -> dict:
    md = load_market_data(data_dir)
    if through is not None:
        md = trim(md, through)
    end = common_end(md)
    rep = replay(md, end)
    return {
        "kind": "RESEARCH_BACKTEST",
        "notice": NOTICE,
        "summary": summarize(rep),
        "dry_intents": [intent_dict(i) for i in rep.intents],
        "simulated_rebalances": [
            {
                "session": r.session,
                "intent_kind": r.intent_kind,
                "decided_after_close_of": r.decided_after_close_of,
                "weights_before": r.weights_before,
                "weights_after": r.weights_after,
            }
            for r in rep.rebalances
        ],
    }


def main(argv=None, *, stdout=None, stderr=None) -> int:
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    parser = argparse.ArgumentParser(prog="trading_bot.weekly.backtest", description=NOTICE)
    parser.add_argument("--data", required=True)
    parser.add_argument("--through", help="last session to include, YYYY-MM-DD")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    try:
        through = date.fromisoformat(args.through) if args.through else None
        text = dumps(run(args.data, through))
    except (DataError, ValueError) as exc:
        print(f"error: {exc}", file=stderr)
        return 2
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
