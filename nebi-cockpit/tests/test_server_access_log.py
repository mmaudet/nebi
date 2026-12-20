"""A real uvicorn server on a free port, with uvicorn's default logging: its access log holds the whole request line,
query string included, and the cockpit page puts `?token=` on its requests, so the token must never reach the log.

The app is served without the simulator: starting one makes uvicorn mute its INFO logs for the whole process.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
import uvicorn
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from nebi_cockpit.app import create_app
from nebi_cockpit.security import mask_token

SECRET = "s3cret-token-value"
PROXIED = {"X-Forwarded-For": "203.0.113.7"}  # a reverse proxy on this machine, naming the caller it connects for


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch) -> Iterator[None]:
    monkeypatch.delenv("PYNEBI_TOKEN", raising=False)
    loggers = [logging.getLogger(name) for name in ("uvicorn", "uvicorn.error", "uvicorn.access")]
    saved = [(logger, logger.handlers[:], logger.level, logger.propagate) for logger in loggers]
    yield
    for logger, handlers, level, propagate in saved:  # uvicorn's handlers write to this test's captured streams
        logger.handlers[:] = handlers
        logger.setLevel(level)
        logger.propagate = propagate


@contextmanager
def serving(app: str | object, family: socket.AddressFamily = socket.AF_INET, **config) -> Iterator[int]:
    """Serve `app` on a free port of this machine, with uvicorn's own logging at INFO; yields the port.
    AF_INET6 binds `::` for IPv4 and IPv6 alike (an IPv4 client then shows up as `::ffff:a.b.c.d`)."""
    sock = socket.socket(family)
    if family == socket.AF_INET6:
        sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
    sock.bind(("::" if family == socket.AF_INET6 else "127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="info", **config))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started
    try:
        yield port
    finally:
        server.should_exit = True
        thread.join(20)
        sock.close()


def get(port: int, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read())


def test_access_log_masks_the_token_of_http_and_websocket_urls(capfd) -> None:
    with serving(create_app(start_simulator=False)) as port:
        assert get(port, f"/api/health?x=1&token={SECRET}&y=2")[0] == 200
        with connect(f"ws://127.0.0.1:{port}/ws/control?token={SECRET}&deadman_ms=500") as ws:
            assert json.loads(ws.recv())["type"] == "status"
        with pytest.raises(InvalidStatus):  # a refused handshake is logged too
            connect(f"ws://127.0.0.1:{port}/ws/control?token={SECRET}", additional_headers=PROXIED)
    seen = capfd.readouterr()
    log = seen.out + seen.err
    assert SECRET not in log
    # only the value goes: the client, the rest of the query and the outcome stay
    assert "127.0.0.1:" in log and '"GET /api/health?x=1&token=***&y=2 HTTP/1.1" 200 OK' in log
    assert '"WebSocket /ws/control?token=***&deadman_ms=500" [accepted]' in log
    # uvicorn 0.30.0 writes ('203.0.113.7', 0) where later versions write 203.0.113.7:0
    assert re.search(r'203\.0\.113\.7\W+0\)? - "WebSocket /ws/control\?token=\*\*\*" 403', log)


def test_mask_token_keeps_the_rest_of_the_line() -> None:
    assert mask_token("/a?token=abc") == "/a?token=***"
    assert mask_token("/a?x=1&token=abc&y=2") == "/a?x=1&token=***&y=2"
    assert mask_token("/a?token=abc&token=def") == "/a?token=***&token=***"
    assert mask_token('GET /a?x=1&token=abc HTTP/1.1" 200') == 'GET /a?x=1&token=*** HTTP/1.1" 200'
    # a token chosen with PYNEBI_TOKEN may hold quotes, which curl sends as they are
    assert mask_token("""/a?token=ab'c"d&y=2""") == "/a?token=***&y=2"
    # the server reads the name percent-decoded, and the page may send any case
    assert mask_token("/a?to%6Ben=abc") == "/a?to%6Ben=***"
    assert mask_token("/a?Token=abc") == "/a?Token=***"
    # other parameters and paths are left alone
    for untouched in ("/a", "/a?x=1", "/a?mytoken=abc&token2=def", "/token=abc", "127.0.0.1:50000", "GET", ""):
        assert mask_token(untouched) == untouched


def test_factory_app_masks_the_token_and_refuses_a_proxied_request_without_it(monkeypatch, capfd) -> None:
    """`uvicorn nebi_cockpit.app:create_app --factory`, with a token from the environment."""
    monkeypatch.setenv("PYNEBI_TOKEN", SECRET)
    with serving("nebi_cockpit.app:create_app", factory=True) as port:
        assert get(port, "/api/health")[0] == 200  # this machine needs no token
        status, body = get(port, "/api/health", PROXIED)
        assert (status, body["detail"]) == (403, "Missing or invalid access token")
        assert get(port, f"/api/health?token={SECRET}", PROXIED)[0] == 200
    seen = capfd.readouterr()
    assert SECRET not in seen.out + seen.err
    assert '203.0.113.7:0 - "GET /api/health?token=*** HTTP/1.1" 200 OK' in seen.out


def test_factory_app_without_a_token_refuses_a_proxied_request() -> None:
    with serving("nebi_cockpit.app:create_app", factory=True) as port:
        assert get(port, "/api/health")[0] == 200
        status, body = get(port, "/api/health", PROXIED)
        assert status == 403 and "nebi-cockpit serve --host" in body["detail"] and "PYNEBI_TOKEN" in body["detail"]
        with pytest.raises(InvalidStatus) as refused:
            connect(f"ws://127.0.0.1:{port}/ws/control", additional_headers=PROXIED)
        assert refused.value.response.status_code == 403


def dual_stack_available() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            s.bind(("::", 0))
    except OSError:
        return False
    return True


@pytest.mark.skipif(not dual_stack_available(), reason="no dual-stack sockets on this machine")
def test_dual_stack_socket_serves_its_own_machine_without_a_token() -> None:
    """uvicorn reports an IPv4 client of a `::` socket as `::ffff:127.0.0.1`."""
    with serving(create_app(start_simulator=False), socket.AF_INET6) as port:
        assert get(port, "/api/status")[0] == 200
        with connect(f"ws://127.0.0.1:{port}/ws/control") as ws:
            assert json.loads(ws.recv())["type"] == "status"
        assert get(port, "/api/status", PROXIED)[0] == 403
