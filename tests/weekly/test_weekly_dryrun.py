import io
import json
from collections.abc import Mapping
from datetime import date
from decimal import Decimal as D

import pytest

from trading_bot.weekly import dryrun
from wk_fixtures import SYMS, START, growth, ramp, scenario, standard, weekdays, write_dataset
from wk_http import install, raw_response

AFTER_FRI = "2024-11-08T17:00:00-05:00"  # after the last data session's close
FAKE_ENV = {"ALPACA_PAPER_KEY_ID": "fake-id-for-tests", "ALPACA_PAPER_SECRET_KEY": "fake-secret-for-tests"}
INTENT_KEYS = {"label", "kind", "decided_after_close_of", "eligible_session", "target_weights",
               "increases_allowed", "reasons", "status"}


def run(*args, env=None, opener=None):
    out, err = io.StringIO(), io.StringIO()
    code = dryrun.main(list(args), env=env, opener=opener, stdout=out, stderr=err)
    return code, out.getvalue(), err.getvalue()


def test_output_is_byte_identical_across_runs(tmp_path):
    root, _ = standard(tmp_path / "d")
    a = run("--data", str(root), "--as-of", AFTER_FRI)
    b = run("--data", str(root), "--as-of", AFTER_FRI)
    assert a[0] == 0 and a == b
    out = tmp_path / "r.json"
    run("--data", str(root), "--as-of", AFTER_FRI, "--out", str(out))
    assert out.read_text() == a[1]


def test_report_is_a_dry_intent_with_no_order_fields(tmp_path):
    root, _ = standard(tmp_path)
    code, out, _ = run("--data", str(root), "--as-of", AFTER_FRI)
    rep = json.loads(out)
    assert code == 0 and rep["kind"] == "DRY_RUN_REPORT"
    assert "no order-submission code" in rep["notice"]
    intent = rep["dry_intent"]
    assert set(intent) == INTENT_KEYS and intent["label"] == "DRY_INTENT"
    assert intent["decided_after_close_of"] == "2024-11-08"
    assert intent["eligible_session"] == "2024-11-11" and intent["status"] == "pending"
    assert set(intent["target_weights"]) == set(SYMS)
    assert rep["paper_account_probe"] == {"ran": False}
    assert set(rep["exit_diagnostic_log_only"]) == set(SYMS)


def test_mid_week_run_shows_the_target_in_effect(tmp_path):
    sessions = weekdays(45)
    data, future = sessions[:-1], [sessions[-1]] + weekdays(1, start=date(2024, 11, 11))
    write_dataset(tmp_path, data, {s: ramp(len(data)) for s in SYMS}, future_sessions=future)
    code, out, _ = run("--data", str(tmp_path), "--as-of", "2024-11-07T16:30:00-05:00")
    intent = json.loads(out)["dry_intent"]
    assert code == 0 and intent["decided_after_close_of"] == "2024-11-01"
    assert intent["status"] == "in_effect"


def test_bar_before_the_close_is_refused_as_incomplete(tmp_path):
    root, _ = standard(tmp_path)
    code, out, err = run("--data", str(root), "--as-of", "2024-11-08T15:00:00-05:00")
    assert code == 2 and out == "" and "had not closed" in err


def test_outdated_data_is_refused_and_nothing_is_written(tmp_path):
    root, _ = standard(tmp_path / "d")
    state, report = tmp_path / "s.json", tmp_path / "r.json"
    code, out, err = run("--data", str(root), "--as-of", "2024-11-12T17:00:00-05:00",
                         "--state", str(state), "--out", str(report))
    assert code == 2 and "outdated" in err
    assert not state.exists() and not report.exists()


def _crash_data(root, crash=date(2024, 10, 16)):
    def price(sym, i, day):
        return growth(i) if day < crash else (growth(i) * D("0.5")).quantize(D("0.000001"))

    return scenario(root, 45, price)[0]


def test_halt_persists_through_the_state_file(tmp_path):
    state = tmp_path / "s.json"
    crashed = _crash_data(tmp_path / "crash")
    code, out, _ = run("--data", str(crashed), "--as-of", AFTER_FRI, "--state", str(state))
    assert code == 0 and json.loads(out)["risk"]["halt_source"] == "replay"
    assert json.loads(state.read_text())["halted_on"] == "2024-10-16"

    calm, _ = standard(tmp_path / "calm")  # same dates, no crash: replay alone would not halt
    code, out, _ = run("--data", str(calm), "--as-of", AFTER_FRI, "--state", str(state))
    rep = json.loads(out)
    assert code == 0 and rep["risk"]["halted"] and rep["risk"]["halt_source"] == "state_file"
    assert rep["dry_intent"]["kind"] == "halt"
    assert all(D(w) == 0 for w in rep["dry_intent"]["target_weights"].values())
    assert not rep["dry_intent"]["increases_allowed"]
    assert json.loads(state.read_text())["halted_on"] == "2024-10-16"  # never cleared


def test_repeated_run_is_idempotent(tmp_path):
    root, _ = standard(tmp_path / "d")
    state = tmp_path / "s.json"
    first = run("--data", str(root), "--as-of", AFTER_FRI, "--state", str(state))
    s1 = state.read_text()
    second = run("--data", str(root), "--as-of", AFTER_FRI, "--state", str(state))
    assert first == second and state.read_text() == s1


def test_out_of_order_run_is_refused(tmp_path):
    sessions = weekdays(45)
    data, future = sessions[:-1], [sessions[-1]] + weekdays(1, start=date(2024, 11, 11))
    write_dataset(tmp_path / "d", data, {s: ramp(len(data)) for s in SYMS}, future_sessions=future)
    state = tmp_path / "s.json"
    state.write_text(json.dumps({"version": 1, "last_session": "2024-11-08", "halted_on": None}))
    code, _, err = run("--data", str(tmp_path / "d"), "--as-of", "2024-11-07T17:00:00-05:00",
                       "--state", str(state))
    assert code == 2 and "out-of-order run" in err


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        json.dumps({"version": 2, "last_session": "2024-11-01", "halted_on": None}),
        json.dumps({"version": 1, "last_session": "2024-11-01", "halted_on": None, "extra": 1}),
        json.dumps({"version": 1, "last_session": "11/01/2024", "halted_on": None}),
        json.dumps({"version": 1, "last_session": "2024-11-01", "halted_on": "2024-11-05"}),
    ],
)
def test_bad_state_files_are_refused(tmp_path, content):
    root, _ = standard(tmp_path / "d")
    state = tmp_path / "s.json"
    state.write_text(content)
    code, _, err = run("--data", str(root), "--as-of", AFTER_FRI, "--state", str(state))
    assert code == 2 and "state file" in err
    assert state.read_text() == content


class ExplodingEnv(Mapping):
    def __getitem__(self, key):
        raise AssertionError("environment was read")

    def __iter__(self):
        raise AssertionError("environment was read")

    def __len__(self):
        raise AssertionError("environment was read")

    def get(self, key, default=None):
        raise AssertionError("environment was read")


def test_without_the_flag_the_environment_is_not_read(tmp_path, monkeypatch):
    root, _ = standard(tmp_path)
    log = install(monkeypatch, [])
    code, out, _ = run("--data", str(root), "--as-of", AFTER_FRI, env=ExplodingEnv())
    assert code == 0 and json.loads(out)["paper_account_probe"] == {"ran": False}
    assert log == []


def test_probe_flag_without_credentials_makes_no_request(tmp_path, monkeypatch):
    root, _ = standard(tmp_path)
    log = install(monkeypatch, [])
    code, out, _ = run("--data", str(root), "--as-of", AFTER_FRI, "--probe-paper-account", env={})
    probe = json.loads(out)["paper_account_probe"]
    assert code == 3 and probe["ok"] is False and "not supplied" in probe["error"]
    assert log == []


def test_probe_flag_with_credentials_does_one_paper_get(tmp_path, monkeypatch):
    root, _ = standard(tmp_path)
    body = json.dumps({"status": "ACTIVE", "currency": "USD", "trading_blocked": False,
                       "account_blocked": False, "equity": "999"}).encode()
    log = install(monkeypatch, [raw_response(200, body)])
    code, out, err = run("--data", str(root), "--as-of", AFTER_FRI, "--probe-paper-account", env=FAKE_ENV)
    assert code == 0
    assert json.loads(out)["paper_account_probe"] == {
        "ran": True, "ok": True, "status": "ACTIVE", "currency": "USD",
        "trading_blocked": False, "account_blocked": False,
    }
    assert [(r["host"], r["method"], r["path"]) for r in log] == [
        ("paper-api.alpaca.markets", "GET", "/v2/account")
    ]
    assert "999" not in out and "fake-secret" not in out + err
