import json
import ssl

import pytest

from trading_bot.weekly import paper_probe as pp
from wk_http import install, raw_response

# Obviously fake values. Real keys are never used in tests.
FAKE_KEY = "fake-paper-key-id-for-tests"
FAKE_SECRET = "fake-paper-secret-for-tests"
ENV = {pp.KEY_ENV: FAKE_KEY, pp.SECRET_ENV: FAKE_SECRET}
GOOD = {
    "status": "ACTIVE", "currency": "USD", "trading_blocked": False, "account_blocked": False,
    "equity": "123.45", "cash": "67.89", "account_number": "should-never-be-read",
}


def ok(body=GOOD):
    return raw_response(200, json.dumps(body).encode())


def leaked(text):
    return FAKE_KEY in text or FAKE_SECRET in text


def test_one_get_to_the_fixed_paper_url_and_only_status_fields_back(monkeypatch):
    log = install(monkeypatch, [ok()])
    summary = pp.probe_paper_account(ENV)
    assert summary == pp.ProbeSummary("ACTIVE", "USD", False, False)
    assert not hasattr(summary, "equity") and not hasattr(summary, "cash")
    assert len(log) == 1
    req = log[0]
    assert req["host"] == "paper-api.alpaca.markets" and req["method"] == "GET"
    assert req["path"] == "/v2/account" and req["body"] is None
    assert req["headers"]["Apca-Api-Key-Id"] == FAKE_KEY  # credentials go only in headers
    ctx = req["context"]
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


@pytest.mark.parametrize("code", [301, 302, 303, 307, 308])
def test_redirects_are_refused_not_followed(monkeypatch, code):
    log = install(monkeypatch, [
        raw_response(code, b"", reason="Moved", headers={"Location": "https://api.alpaca.markets/v2/account"}),
        ok(),
    ])
    with pytest.raises(pp.ProbeError, match="refused a redirect"):
        pp.probe_paper_account(ENV)
    assert len(log) == 1 and log[0]["host"] == "paper-api.alpaca.markets"


@pytest.mark.parametrize("code", [401, 403, 404, 429, 500])
def test_http_errors_report_the_status_only(monkeypatch, code):
    body = json.dumps({"message": f"bad key {FAKE_KEY} {FAKE_SECRET}"}).encode()
    install(monkeypatch, [raw_response(code, body, reason="Nope")])
    with pytest.raises(pp.ProbeError) as info:
        pp.probe_paper_account(ENV)
    msg = str(info.value)
    assert msg == f"paper account request failed (HTTP {code})"
    assert not leaked(msg) and not leaked(repr(info.value))
    assert info.value.__cause__ is None and info.value.__suppress_context__


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        json.dumps({"currency": "USD"}).encode(),
        json.dumps({**GOOD, "status": "active"}).encode(),
        json.dumps({**GOOD, "currency": "US Dollars"}).encode(),
        json.dumps({**GOOD, "trading_blocked": "false"}).encode(),
        json.dumps({**GOOD, "account_blocked": 0}).encode(),
        b"\xff\xfe",
    ],
)
def test_unexpected_shapes_are_rejected_without_echo(monkeypatch, body):
    install(monkeypatch, [raw_response(200, body)])
    with pytest.raises(pp.ProbeError) as info:
        pp.probe_paper_account(ENV)
    msg = str(info.value)
    assert msg in ("unexpected paper account response shape", "paper account response was not JSON")
    assert "USD" not in msg and "123.45" not in msg


def test_oversized_response_is_rejected(monkeypatch):
    big = json.dumps({**GOOD, "pad": "x" * pp.MAX_RESPONSE_BYTES}).encode()
    install(monkeypatch, [raw_response(200, big)])
    with pytest.raises(pp.ProbeError, match="too large"):
        pp.probe_paper_account(ENV)


def test_network_errors_are_generic(monkeypatch):
    install(monkeypatch, [ConnectionResetError("reset"), ssl.SSLError("bad cert")])
    for _ in range(2):
        with pytest.raises(pp.ProbeError) as info:
            pp.probe_paper_account(ENV)
        assert not leaked(str(info.value))


@pytest.mark.parametrize("env", [{}, {pp.KEY_ENV: FAKE_KEY}, {pp.SECRET_ENV: FAKE_SECRET},
                                 {pp.KEY_ENV: " ", pp.SECRET_ENV: FAKE_SECRET}])
def test_missing_credentials_make_no_request(monkeypatch, env):
    log = install(monkeypatch, [ok()])
    with pytest.raises(pp.ProbeError, match="not supplied"):
        pp.probe_paper_account(env)
    assert log == []


def test_live_style_variable_names_are_ignored(monkeypatch):
    log = install(monkeypatch, [ok()])
    with pytest.raises(pp.ProbeError, match="not supplied"):
        pp.probe_paper_account({"ALPACA_API_KEY": FAKE_KEY, "ALPACA_SECRET_KEY": FAKE_SECRET,
                                "APCA_API_BASE_URL": "https://api.alpaca.markets"})
    assert log == []


@pytest.mark.parametrize(
    "method,url",
    [
        ("POST", pp.PAPER_ACCOUNT_URL), ("PUT", pp.PAPER_ACCOUNT_URL), ("PATCH", pp.PAPER_ACCOUNT_URL),
        ("DELETE", pp.PAPER_ACCOUNT_URL), ("HEAD", pp.PAPER_ACCOUNT_URL), ("OPTIONS", pp.PAPER_ACCOUNT_URL),
        ("get", pp.PAPER_ACCOUNT_URL),
        ("GET", "https://api.alpaca.markets/v2/account"),
        ("GET", "https://paper-api.alpaca.markets/v2/orders"),
        ("GET", "https://paper-api.alpaca.markets/v2/account/"),
        ("GET", "http://paper-api.alpaca.markets/v2/account"),
        ("GET", "https://paper-api.alpaca.markets:8443/v2/account"),
        ("GET", "https://user:pw@paper-api.alpaca.markets/v2/account"),
        ("GET", "https://paper-api.alpaca.markets/v2/account?x=1"),
        ("GET", "https://paper-api.alpaca.markets/v2/account#x"),
        ("GET", "https://paper-api.alpaca.markets.example.net/v2/account"),
        ("GET", "https://data.alpaca.markets/v2/account"),
    ],
)
def test_guard_allows_nothing_but_the_fixed_get(method, url):
    with pytest.raises(pp.ProbeError):
        pp.check_request(method, url)


def test_guard_allows_the_fixed_get():
    pp.check_request("GET", pp.PAPER_ACCOUNT_URL)


def test_opener_refuses_redirects_and_ignores_proxies(monkeypatch):
    import urllib.request

    for var in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(var, "http://proxy.example:3128")
    opener = pp.build_opener()
    assert not [h for h in opener.handlers if getattr(h, "proxies", None)]
    assert any(isinstance(h, pp._RefuseRedirects) for h in opener.handlers)
    assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in opener.handlers)
    # end to end: with proxy variables set, the request still goes straight to
    # the paper host (the fake fails the test if urllib tries to tunnel)
    log = install(monkeypatch, [ok()])
    pp.probe_paper_account(ENV)
    assert [r["host"] for r in log] == ["paper-api.alpaca.markets"]


def test_cli_prints_status_only(monkeypatch, capsys):
    install(monkeypatch, [ok()])
    assert pp.main(env=ENV) == 0
    out = capsys.readouterr()
    assert "status=ACTIVE" in out.out and "123.45" not in out.out
    assert not leaked(out.out + out.err)


def test_cli_error_path_leaks_nothing(monkeypatch, capsys):
    install(monkeypatch, [raw_response(401, json.dumps({"k": FAKE_KEY}).encode())])
    assert pp.main(env=ENV) == 3
    out = capsys.readouterr()
    assert "HTTP 401" in out.err and not leaked(out.out + out.err)
