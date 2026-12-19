"""Load and validate the hard limits from config/limits.toml.

Bad or missing values stop the bot at startup instead of being guessed.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

SHARE_MODES = ("whole", "fractional")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Limits:
    allowed_symbols: frozenset[str]
    share_mode: str  # "whole" keeps stops working overnight; see README
    max_position_usd: Decimal
    max_position_pct: Decimal  # share of equity, between 0 and 1
    max_open_positions: int
    max_orders_per_day: int
    max_intents_per_run: int
    min_order_usd: Decimal
    cash_reserve_usd: Decimal
    equity_floor_usd: Decimal
    max_daily_loss_pct: Decimal  # between 0 and 1
    max_stop_distance_pct: Decimal  # between 0 and 1
    price_buffer_pct: Decimal  # slippage allowance for whole-share sizing
    kill_switch_file: Path


def _dec(raw: dict, key: str) -> Decimal:
    if key not in raw:
        raise ConfigError(f"missing setting: {key}")
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigError(f"{key} must be a number")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ConfigError(f"{key} must be a number") from exc
    if not result.is_finite() or result < 0:
        raise ConfigError(f"{key} must be a finite number of zero or more")
    return result


def _pct(raw: dict, key: str) -> Decimal:
    value = _dec(raw, key)
    if not (Decimal(0) < value < Decimal(1)):
        raise ConfigError(f"{key} must be between 0 and 1 (e.g. 0.05 for 5%)")
    return value


def _int(raw: dict, key: str) -> int:
    if key not in raw:
        raise ConfigError(f"missing setting: {key}")
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"{key} must be a whole number of 1 or more")
    return value


def limits_from_dict(raw: dict, base_dir: Path | None = None) -> Limits:
    symbols = raw.get("allowed_symbols")
    if not isinstance(symbols, list) or not all(isinstance(s, str) for s in symbols):
        raise ConfigError("allowed_symbols must be a list of tickers")

    share_mode = raw.get("share_mode")
    if share_mode not in SHARE_MODES:
        raise ConfigError(f"share_mode must be one of {SHARE_MODES}")

    kill = raw.get("kill_switch_file", "STOP")
    if not isinstance(kill, str) or not kill:
        raise ConfigError("kill_switch_file must be a file path")
    kill_path = Path(kill)
    if not kill_path.is_absolute() and base_dir is not None:
        kill_path = base_dir / kill_path

    limits = Limits(
        allowed_symbols=frozenset(s.strip().upper() for s in symbols),
        share_mode=share_mode,
        max_position_usd=_dec(raw, "max_position_usd"),
        max_position_pct=_pct(raw, "max_position_pct"),
        max_open_positions=_int(raw, "max_open_positions"),
        max_orders_per_day=_int(raw, "max_orders_per_day"),
        max_intents_per_run=_int(raw, "max_intents_per_run"),
        min_order_usd=_dec(raw, "min_order_usd"),
        cash_reserve_usd=_dec(raw, "cash_reserve_usd"),
        equity_floor_usd=_dec(raw, "equity_floor_usd"),
        max_daily_loss_pct=_pct(raw, "max_daily_loss_pct"),
        max_stop_distance_pct=_pct(raw, "max_stop_distance_pct"),
        price_buffer_pct=_dec(raw, "price_buffer_pct"),
        kill_switch_file=kill_path,
    )
    if limits.min_order_usd > limits.max_position_usd:
        raise ConfigError("min_order_usd can't be larger than max_position_usd")
    if limits.price_buffer_pct >= 1:
        raise ConfigError("price_buffer_pct must be below 1 (e.g. 0.01 for 1%)")
    return limits


def load_limits(path: str | Path) -> Limits:
    path = Path(path).resolve()
    try:
        with path.open("rb") as fh:
            raw = tomllib.load(fh)
    except FileNotFoundError as exc:
        raise ConfigError(f"limits file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"limits file isn't valid TOML: {exc}") from exc
    return limits_from_dict(raw, base_dir=path.parent.parent)


def kill_switch_engaged(limits: Limits) -> bool:
    """The kill switch is on whenever the STOP file exists."""
    return limits.kill_switch_file.exists()
