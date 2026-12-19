"""Every test runs with the network blocked.

Sockets refuse to connect, DNS refuses to resolve, and http.client's
connection classes refuse to be created. A test that needs HTTP must install
the in-memory fake from tests/weekly/wk_http.py, which never opens a socket.
"""

import http.client
import socket

import pytest


class _RefusedConnection:
    debuglevel = 0  # read by urllib when an opener is built; connecting still fails

    def __init__(self, *args, **kwargs):
        raise AssertionError("an HTTP connection was attempted during tests")


def _refuse(*args, **kwargs):
    raise AssertionError("network access was attempted during tests")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    monkeypatch.setattr(http.client, "HTTPConnection", _RefusedConnection)
    monkeypatch.setattr(http.client, "HTTPSConnection", _RefusedConnection)
