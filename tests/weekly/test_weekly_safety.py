"""Static proof that the weekly package can't reach a live URL, can't send
anything but one GET, has no order or scheduling code, and asks no model.

These read the source itself, so a future edit that adds a second request,
a configurable URL, a POST, an order call or a scheduler fails here even if
no other test exercises it.
"""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import trading_bot.weekly as wk
from trading_bot.weekly import paper_probe as pp

PKG = Path(wk.__file__).parent
REPO = PKG.parents[2]
FILES = sorted(PKG.glob("*.py"))
TREES = {p.name: ast.parse(p.read_text(), filename=str(p)) for p in FILES}


def strings(tree):
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def identifiers(tree):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(n.name)
        elif isinstance(n, ast.Name):
            out.append(n.id)
        elif isinstance(n, ast.Attribute):
            out.append(n.attr)
        elif isinstance(n, ast.arg):
            out.append(n.arg)
    return out


def imports(tree):
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            out.append(("." * n.level) + (n.module or ""))
            out += [("." * n.level) + (n.module + "." if n.module else "") + a.name for a in n.names]
    return out


def calls(tree):
    return [n for n in ast.walk(tree) if isinstance(n, ast.Call)]


def test_package_files_are_what_we_expect():
    assert {p.name for p in FILES} == {
        "__init__.py", "backtest.py", "data.py", "dryrun.py", "engine.py", "intents.py",
        "paper_probe.py", "report.py", "risk.py", "rule.py", "sessions.py", "total_return.py",
    }


def test_the_only_broker_address_is_the_fixed_paper_url():
    assert pp.PAPER_ACCOUNT_URL == "https://paper-api.alpaca.markets/v2/account"
    for name, tree in TREES.items():
        for s in strings(tree):
            if "alpaca.markets" in s or "://" in s:
                assert name == "paper_probe.py", (name, s)
                assert s in (pp.PAPER_ACCOUNT_URL, pp.PAPER_HOST), s
    live = re.compile(r"(?<![\w-])api\.alpaca\.markets|data\.alpaca\.markets|broker-api")
    for p in FILES:
        assert not live.search(p.read_text()), p.name


def test_no_http_method_other_than_get():
    banned = {"POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "CONNECT", "TRACE"}
    for name, tree in TREES.items():
        assert not [s for s in strings(tree) if s.upper() in banned], name
        for call in calls(tree):
            for kw in call.keywords:
                if kw.arg == "method":
                    assert isinstance(kw.value, ast.Constant) and kw.value.value == "GET", name


def test_exactly_one_request_is_built_and_it_is_the_fixed_get():
    built = []
    for name, tree in TREES.items():
        for call in calls(tree):
            f = call.func
            if (isinstance(f, ast.Attribute) and f.attr == "Request") or (isinstance(f, ast.Name) and f.id == "Request"):
                built.append((name, call))
    assert len(built) == 1
    name, call = built[0]
    assert name == "paper_probe.py"
    assert isinstance(call.args[0], ast.Name) and call.args[0].id == "PAPER_ACCOUNT_URL"
    kws = {k.arg: k.value for k in call.keywords}
    assert set(kws) == {"method", "headers"}  # no data/body
    assert kws["method"].value == "GET"


def test_exactly_one_send_site():
    sends = []
    for name, tree in TREES.items():
        for call in calls(tree):
            f = call.func
            if isinstance(f, ast.Attribute) and f.attr in {"urlopen", "request", "send", "sendall", "connect", "putrequest"}:
                raise AssertionError(f"{name}: network-style call .{f.attr}()")
            if isinstance(f, ast.Name) and f.id == "urlopen":
                raise AssertionError(f"{name}: urlopen()")
            if isinstance(f, ast.Attribute) and f.attr == "open":
                receiver = f.value.id if isinstance(f.value, ast.Name) else None
                if name == "data.py" and receiver == "path":
                    continue  # reading a local CSV file
                sends.append((name, receiver, call))
    assert len(sends) == 1
    name, receiver, call = sends[0]
    assert (name, receiver) == ("paper_probe.py", "opener")
    assert isinstance(call.args[0], ast.Name) and call.args[0].id == "request"


def test_no_forbidden_imports():
    banned = {"requests", "httpx", "aiohttp", "urllib3", "alpaca", "alpaca_trade_api", "http",
              "http.client", "socket", "subprocess", "sched", "threading", "asyncio",
              "multiprocessing", "anthropic", "openai", "google"}
    probe_only = ("urllib.request", "urllib.error", "ssl")
    for name, tree in TREES.items():
        for mod in imports(tree):
            root = mod.lstrip(".")
            assert root not in banned and root.split(".")[0] not in banned, (name, mod)
            if root.split(".")[0] in {"urllib", "ssl"} and not root.startswith("urllib.parse"):
                assert name == "paper_probe.py", (name, mod)  # network modules only in the probe
                assert root.startswith(probe_only), (name, mod)
            assert not mod.startswith(".."), (name, mod)  # nothing from the parent package
            scaffold = ("trading_bot.guardrails", "trading_bot.parse", "trading_bot.models", "trading_bot.config")
            assert not root.startswith(scaffold), (name, mod)  # the old order scaffold stays unused


def test_no_order_execution_vocabulary():
    banned = re.compile(
        r"submit|place_order|create_order|replace_order|cancel|close_position|liquidat|"
        r"bracket|time_in_force|limit_price|stop_price|notional|/orders|/positions",
        re.IGNORECASE,
    )
    for name, tree in TREES.items():
        for token in identifiers(tree) + strings(tree):
            assert not banned.search(token), (name, token)


def test_no_scheduling():
    for name, tree in TREES.items():
        for n in ast.walk(tree):
            if isinstance(n, ast.While):
                raise AssertionError(f"{name}: loops forever-style code is not allowed")
        for s in strings(tree):
            assert not re.search(r"crontab|launchctl|StartCalendarInterval|LaunchAgents", s), name
        assert "sleep" not in identifiers(tree), name
    assert not [p for p in REPO.rglob("*.plist") if ".git" not in p.parts]


def test_no_model_decides_anything():
    model = re.compile(r"claude|\bagy\b|gemini|anthropic|openai|\bllm\b|prompt", re.IGNORECASE)
    for name, tree in TREES.items():
        for token in identifiers(tree) + strings(tree):
            assert not model.search(token), (name, token)
        assert "system" not in identifiers(tree) and "popen" not in [i.lower() for i in identifiers(tree)]


def test_no_live_key_names_or_url_overrides():
    banned = {"ALPACA_API_KEY", "ALPACA_SECRET_KEY", "APCA_API_KEY_ID", "APCA_API_SECRET_KEY",
              "APCA_API_BASE_URL", "BASE_URL", "ALPACA_BASE_URL"}
    for name, tree in TREES.items():
        assert not [s for s in strings(tree) if s in banned], name
        assert "getenv" not in identifiers(tree), name
        for n in ast.walk(tree):
            if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Attribute) and n.value.attr == "environ":
                raise AssertionError(f"{name}: direct os.environ[...] read")
    assert (pp.KEY_ENV, pp.SECRET_ENV) == ("ALPACA_PAPER_KEY_ID", "ALPACA_PAPER_SECRET_KEY")


def test_no_secret_like_strings_anywhere_in_the_repo():
    key_id = re.compile(r"\b[PA]K[A-Z0-9]{16,}\b")
    long_token = re.compile(r"\b[A-Za-z0-9]{40,}\b")
    skip = {".git", "__pycache__", ".pytest_cache", ".venv"}
    for p in REPO.rglob("*"):
        if p.is_dir() or skip & set(p.parts):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        assert not key_id.search(text), p
        assert not long_token.search(text), p


def test_weekly_entry_points_do_not_load_the_old_order_scaffold():
    code = (
        "import sys, trading_bot.weekly.dryrun, trading_bot.weekly.backtest, "
        "trading_bot.weekly.paper_probe; "
        "print(sorted(m for m in sys.modules if m in "
        "('trading_bot.guardrails','trading_bot.parse','trading_bot.models','trading_bot.config')))"
    )
    env = {**os.environ, "PYTHONPATH": str(REPO / "src")}
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, env=env, cwd=REPO)
    if out.returncode != 0 and "No module named" in out.stderr:
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=REPO)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
