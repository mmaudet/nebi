"""Who may reach the cockpit from another machine, however the app was started: a token is mandatory.

The peer's address is all the app knows (it cannot tell which address uvicorn bound), so a request whose peer is
not on this machine is refused unless a token is configured and presented.
"""

from __future__ import annotations

import ipaddress
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nebi_cockpit.app import create_app
from nebi_cockpit.cli import main as cockpit_main
from nebi_cockpit.security import is_loopback_host

REMOTE = ("192.0.2.30", 50000)  # TEST-NET-1: another machine on the network
HOST = "192.0.2.10:8000"  # what that machine's browser sends as Host: an IP literal (`testserver` is the in-process peer's)


@pytest.fixture(autouse=True)
def _no_token_in_environment(monkeypatch) -> None:
    monkeypatch.delenv("PYNEBI_TOKEN", raising=False)


def connect_as(app, peer: tuple[str, int] | None) -> TestClient:
    """A client whose requests come from `peer`; WebSockets go to `ws://{HOST}/...` to carry the same Host."""
    return TestClient(app, base_url=f"http://{HOST}", client=peer)


def test_remote_peer_is_refused_when_no_token_is_configured() -> None:
    app = create_app(start_simulator=False)
    with connect_as(app, REMOTE) as client:
        for path in ("/api/status", "/"):
            r = client.get(path)
            assert r.status_code == 403
            body = r.json()
            assert body["ok"] is False
            assert "nebi-cockpit serve --host" in body["detail"] and "PYNEBI_TOKEN" in body["detail"]
        with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect(f"ws://{HOST}/ws/control") as ws:
            ws.receive_text()
        assert refused.value.code == 1008
        assert "nebi-cockpit serve --host" in refused.value.reason and "PYNEBI_TOKEN" in refused.value.reason
        assert len(refused.value.reason.encode()) <= 123  # a WebSocket close reason must fit a control frame


def test_a_request_without_a_peer_address_is_refused_when_no_token_is_configured() -> None:
    """A server behind a Unix socket reports no peer: nobody can tell which machine is calling."""
    app = create_app(start_simulator=False)
    with connect_as(app, None) as client:
        assert client.get("/api/status").status_code == 403


def test_create_app_takes_the_token_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("PYNEBI_TOKEN", "env-s3cret")
    app = create_app(start_simulator=False)
    with connect_as(app, REMOTE) as client:
        assert client.get("/api/status").json()["detail"] == "Missing or invalid access token"
        assert client.get("/api/status", headers={"x-pynebi-token": "wrong"}).status_code == 403
        assert client.get("/api/status", headers={"x-pynebi-token": "env-s3cret"}).status_code == 200
        assert client.get("/api/status?token=env-s3cret").status_code == 200
        client.cookies.set("pynebi_token", "env-s3cret")
        assert client.get("/api/status").status_code == 200
        client.cookies.clear()
        with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"ws://{HOST}/ws/control") as ws:
            ws.receive_text()
        with client.websocket_connect(f"ws://{HOST}/ws/control?token=env-s3cret") as ws:
            assert json.loads(ws.receive_text())["type"] == "status"


def test_a_token_passed_to_create_app_wins_over_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("PYNEBI_TOKEN", "env-s3cret")
    app = create_app(start_simulator=False, token="arg-s3cret")
    with connect_as(app, REMOTE) as client:
        assert client.get("/api/status", headers={"x-pynebi-token": "env-s3cret"}).status_code == 403
        assert client.get("/api/status", headers={"x-pynebi-token": "arg-s3cret"}).status_code == 200


@pytest.mark.parametrize("peer", ["testclient", "127.0.0.1", "::1", "::ffff:127.0.0.1"])
def test_local_peers_need_no_token(peer: str) -> None:
    """The in-process test client, loopback, and IPv4 loopback as a dual-stack socket reports it."""
    app = create_app(start_simulator=False)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=(peer, 50000)) as client:
        assert client.get("/api/status").status_code == 200
        with client.websocket_connect("ws://127.0.0.1:8000/ws/control") as ws:
            assert json.loads(ws.receive_text())["type"] == "status"


def test_ipv4_mapped_loopback_is_loopback_whatever_the_stdlib_says(monkeypatch) -> None:
    """A dual-stack socket reports 127.0.0.1 as ::ffff:127.0.0.1, which older ipaddress releases do not call loopback."""
    monkeypatch.setattr(ipaddress.IPv6Address, "is_loopback", property(lambda self: int(self) == 1))
    for host in ("::ffff:127.0.0.1", "[::ffff:127.0.0.1]", "::ffff:7f00:1", "::1"):
        assert is_loopback_host(host)
    for host in ("::ffff:192.0.2.1", "::2", "192.0.2.1", "testclient", ""):
        assert not is_loopback_host(host)


# A reverse proxy on this machine connects from loopback whoever its callers are: the headers it adds are the only
# sign that the peer address is not the caller's, so a request carrying one is never local.
PROXY_HEADERS = [
    ("x-forwarded-for", "203.0.113.7"),
    ("x-forwarded-for", "127.0.0.1"),
    ("x-real-ip", "203.0.113.7"),
    ("forwarded", "for=203.0.113.7;proto=https"),
]


@pytest.mark.parametrize(("name", "value"), PROXY_HEADERS)
def test_a_proxied_request_from_loopback_is_refused_when_no_token_is_configured(name: str, value: str) -> None:
    app = create_app(start_simulator=False)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/status").status_code == 200
        r = client.get("/api/status", headers={name: value})
        assert r.status_code == 403 and "PYNEBI_TOKEN" in r.json()["detail"]
        with (
            pytest.raises(WebSocketDisconnect),
            client.websocket_connect("ws://127.0.0.1:8000/ws/control", headers={name: value}) as ws,
        ):
            ws.receive_text()


def test_a_proxied_request_from_loopback_needs_the_token() -> None:
    app = create_app(start_simulator=False, token="s3cret")
    proxied = {"x-forwarded-for": "203.0.113.7"}
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/status").status_code == 200
        assert client.get("/api/status", headers=proxied).json()["detail"] == "Missing or invalid access token"
        assert client.get("/api/status", headers={**proxied, "x-pynebi-token": "s3cret"}).status_code == 200


# ---------------------------------------------------------------- `nebi-cockpit serve`


def serve(monkeypatch, *argv: str):
    """Run `nebi-cockpit serve ...` up to the point where uvicorn would take over; returns the app it would run."""
    served: dict = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: served.update(app=app, **kwargs))
    cockpit_main(["serve", *argv])
    return served["app"]


def test_serve_beyond_loopback_generates_and_prints_a_token(monkeypatch, capsys) -> None:
    app = serve(monkeypatch, "--host", "0.0.0.0", "--port", "8123")
    shown = capsys.readouterr().err
    assert "http://<this-machine-ip>:8123/?token=" in shown and "PYNEBI_TOKEN" in shown
    token = shown.split("/?token=")[1].split()[0]
    with connect_as(app, REMOTE) as client:
        assert client.get("/api/status").status_code == 403
        assert client.get(f"/api/status?token={token}").status_code == 200


def test_serve_beyond_loopback_on_ipv6_puts_the_address_of_the_page_in_brackets(monkeypatch, capsys) -> None:
    serve(monkeypatch, "--host", "2001:db8::10", "--port", "8123")
    assert "http://[2001:db8::10]:8123/?token=" in capsys.readouterr().err


def test_serve_on_loopback_says_where_to_open_the_page(monkeypatch, capsys) -> None:
    serve(monkeypatch, "--host", "::1", "--port", "8123")
    assert "[nebi-cockpit] Open  http://[::1]:8123/" in capsys.readouterr().err.splitlines()


def test_serve_beyond_loopback_uses_the_token_of_the_environment(monkeypatch, capsys) -> None:
    monkeypatch.setenv("PYNEBI_TOKEN", "env-s3cret")
    app = serve(monkeypatch, "--host", "192.0.2.10", "--port", "8123")
    assert "http://192.0.2.10:8123/?token=env-s3cret" in capsys.readouterr().err
    with connect_as(app, REMOTE) as client:
        assert client.get("/api/status", headers={"x-pynebi-token": "env-s3cret"}).status_code == 200


def test_serve_on_loopback_prints_no_token_and_refuses_other_machines(monkeypatch, capsys) -> None:
    app = serve(monkeypatch, "--host", "127.0.0.1", "--port", "8123")
    assert "token" not in capsys.readouterr().err
    with connect_as(app, REMOTE) as client:
        assert client.get("/api/status").status_code == 403
