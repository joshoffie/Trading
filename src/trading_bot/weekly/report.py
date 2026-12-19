"""Stable JSON output: same inputs, same bytes."""

from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from .intents import LABEL, DryIntent

DIGITS = Decimal("1e-10")


def num(value: Decimal) -> str:
    return f"{value.quantize(DIGITS, rounding=ROUND_HALF_EVEN):f}"


def jsonable(obj):
    if isinstance(obj, Decimal):
        return num(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    return obj


def intent_dict(intent: DryIntent, last_session: date | None = None) -> dict:
    out = {
        "label": LABEL,
        "kind": intent.kind,
        "decided_after_close_of": intent.decided_after_close_of,
        "eligible_session": intent.eligible_session,
        "target_weights": intent.targets,
        "increases_allowed": intent.increases_allowed,
        "reasons": list(intent.reasons),
    }
    if last_session is not None:
        pending = intent.eligible_session is None or intent.eligible_session > last_session
        out["status"] = "pending" if pending else "in_effect"
    return out


def dumps(report: dict) -> str:
    return json.dumps(jsonable(report), indent=2, sort_keys=True) + "\n"
