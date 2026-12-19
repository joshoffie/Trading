"""Optional read-only check that the PAPER account answers.

One fixed URL, GET only:

  - the host and path are constants; nothing (argument, env var, config)
    can change them
  - redirects are refused, not followed
  - proxy environment variables are ignored
  - TLS certificate checks use the system defaults
  - credentials come only from ALPACA_PAPER_KEY_ID / ALPACA_PAPER_SECRET_KEY
    in the environment of the single run that asks for the probe
  - errors report an HTTP status at most: never credentials, headers or
    response bodies
  - only a few non-monetary fields are read; anything else in the response
    is dropped, and an unexpected shape is rejected without echoing it

There is no other network code in this package.
"""

from __future__ import annotations

import json
import re
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Mapping
from urllib.parse import urlsplit

PAPER_HOST = "paper-api.alpaca.markets"
PAPER_ACCOUNT_URL = "https://paper-api.alpaca.markets/v2/account"
KEY_ENV = "ALPACA_PAPER_KEY_ID"
SECRET_ENV = "ALPACA_PAPER_SECRET_KEY"
TIMEOUT_SECONDS = 10
MAX_RESPONSE_BYTES = 64 * 1024

_STATUS_RE = re.compile(r"^[A-Z_]{1,40}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class ProbeError(RuntimeError):
    """Safe to print: never holds credentials, headers or response bodies."""


@dataclass(frozen=True)
class ProbeSummary:
    status: str
    currency: str
    trading_blocked: bool
    account_blocked: bool


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        raise ProbeError(f"refused a redirect (HTTP {code})")


def check_request(method: str, url: str) -> None:
    """Raise unless this is exactly a GET of the fixed paper account URL."""
    if method != "GET":
        raise ProbeError("only GET is allowed")
    if url != PAPER_ACCOUNT_URL:
        raise ProbeError("only the fixed paper account URL is allowed")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname != PAPER_HOST
        or parts.port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ProbeError("only the fixed paper account URL is allowed")


def build_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _RefuseRedirects(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )


def probe_paper_account(env: Mapping[str, str], opener=None) -> ProbeSummary:
    key = (env.get(KEY_ENV) or "").strip()
    secret = (env.get(SECRET_ENV) or "").strip()
    if not key or not secret:
        raise ProbeError(
            f"paper credentials not supplied: set {KEY_ENV} and {SECRET_ENV} "
            "for this run only"
        )

    request = urllib.request.Request(
        PAPER_ACCOUNT_URL,
        method="GET",
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json"},
    )
    check_request(request.get_method(), request.full_url)
    opener = opener if opener is not None else build_opener()

    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            if response.geturl() != PAPER_ACCOUNT_URL:
                raise ProbeError("response came from an unexpected URL")
            if response.status != 200:
                raise ProbeError(f"unexpected HTTP status {response.status}")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except ProbeError:
        raise
    except urllib.error.HTTPError as exc:
        code = exc.code
        exc.close()
        raise ProbeError(f"paper account request failed (HTTP {code})") from None
    except urllib.error.URLError:
        raise ProbeError("paper account request failed (network or TLS error)") from None
    except Exception:  # noqa: BLE001 - never let a raw error carry request details out
        raise ProbeError("paper account request failed") from None

    if len(body) > MAX_RESPONSE_BYTES:
        raise ProbeError("paper account response was too large")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ProbeError("paper account response was not JSON") from None
    return _summarize(data)


def main(env=None, opener=None, stdout=None, stderr=None) -> int:
    """``python -m trading_bot.weekly.paper_probe``: print the paper account's
    status only. Reads the two paper credential variables, nothing else."""
    import os
    import sys

    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        s = probe_paper_account(env if env is not None else os.environ, opener=opener)
    except ProbeError as exc:
        print(f"error: {exc}", file=stderr)
        return 3
    print(
        f"paper account reachable: status={s.status} currency={s.currency} "
        f"trading_blocked={s.trading_blocked} account_blocked={s.account_blocked}",
        file=stdout,
    )
    return 0


def _summarize(data: object) -> ProbeSummary:
    shape_error = ProbeError("unexpected paper account response shape")
    if not isinstance(data, dict):
        raise shape_error
    status, currency = data.get("status"), data.get("currency")
    trading_blocked, account_blocked = data.get("trading_blocked"), data.get("account_blocked")
    if not isinstance(status, str) or not _STATUS_RE.match(status):
        raise shape_error
    if not isinstance(currency, str) or not _CURRENCY_RE.match(currency):
        raise shape_error
    if type(trading_blocked) is not bool or type(account_blocked) is not bool:
        raise shape_error
    return ProbeSummary(status, currency, trading_blocked, account_blocked)


if __name__ == "__main__":
    raise SystemExit(main())
