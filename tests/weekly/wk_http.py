"""In-memory stand-in for http.client.HTTPSConnection. Opens no sockets.

It records every request urllib makes and answers from a queue of raw HTTP
responses, parsed by the real http.client.HTTPResponse.
"""

from __future__ import annotations

import http.client
import io


class _Sock:
    def __init__(self, raw: bytes):
        self._raw = raw

    def makefile(self, *args, **kwargs):
        return io.BytesIO(self._raw)

    def close(self):
        pass


def raw_response(status: int, body: bytes = b"", reason: str = "OK", headers: dict | None = None) -> bytes:
    hdrs = {"Content-Type": "application/json", "Content-Length": str(len(body))}
    hdrs.update(headers or {})
    head = f"HTTP/1.1 {status} {reason}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
    return (head + "\r\n").encode("latin-1") + body


def install(monkeypatch, responses: list) -> list[dict]:
    """Patch http.client.HTTPSConnection; return the request log."""
    log: list[dict] = []
    queue = list(responses)

    class FakeHTTPSConnection:
        debuglevel = 0  # read by urllib's HTTPSHandler

        def __init__(self, host, port=None, timeout=None, context=None, **kwargs):
            self.sock = None
            self._entry = {"host": host, "port": port, "timeout": timeout, "context": context}
            log.append(self._entry)

        def set_debuglevel(self, level):
            pass

        def set_tunnel(self, *args, **kwargs):
            raise AssertionError("a proxy tunnel was used")

        def request(self, method, url, body=None, headers=None, *, encode_chunked=False):
            self._entry.update(method=method, path=url, body=body, headers=dict(headers or {}))
            self._method = method

        def getresponse(self):
            item = queue.pop(0)
            if isinstance(item, BaseException):
                raise item
            resp = http.client.HTTPResponse(_Sock(item), method=self._method)
            resp.begin()
            return resp

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", FakeHTTPSConnection)
    return log
