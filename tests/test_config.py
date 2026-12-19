from pathlib import Path

import pytest

from trading_bot.config import ConfigError, kill_switch_engaged, load_limits

REPO = Path(__file__).resolve().parent.parent


def test_example_config_loads_and_fails_closed():
    limits = load_limits(REPO / "config" / "limits.example.toml")
    assert limits.allowed_symbols == frozenset()  # can't buy anything until you fill it in
    assert limits.kill_switch_file == REPO / "STOP"


def test_kill_switch_follows_the_file(tmp_path):
    (tmp_path / "config").mkdir()
    cfg = tmp_path / "config" / "limits.toml"
    cfg.write_text((REPO / "config" / "limits.example.toml").read_text())
    limits = load_limits(cfg)
    assert not kill_switch_engaged(limits)
    (tmp_path / "STOP").touch()
    assert kill_switch_engaged(limits)


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_limits(tmp_path / "nope.toml")
