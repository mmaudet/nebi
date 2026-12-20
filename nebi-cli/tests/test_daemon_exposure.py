"""`python -m nebi_cli.daemon --host <beyond loopback>` asks other machines for a token, as `nebi-cockpit serve` does."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nebi_cli import daemon

REMOTE = ("192.0.2.30", 50000)  # TEST-NET-1: another machine on the network
HOST = "192.0.2.10:8766"  # what that machine's browser sends as Host


@pytest.fixture(autouse=True)
def _no_token_in_environment(monkeypatch) -> None:
    monkeypatch.delenv("PYNEBI_TOKEN", raising=False)


def run_daemon(monkeypatch, tmp_path: Path, *argv: str) -> FastAPI:
    """Run `daemon.main` up to the point where uvicorn would serve; returns the app it would serve."""
    served: dict[str, FastAPI] = {}
    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: served.update(app=self.config.app))
    monkeypatch.setattr(sys, "argv", ["nebi-daemon", "--port", "8766", "--pidfile", str(tmp_path / "daemon.pid"), *argv])
    daemon.main()
    return served["app"]


def test_daemon_beyond_loopback_generates_and_prints_a_token(monkeypatch, capsys, tmp_path) -> None:
    app = run_daemon(monkeypatch, tmp_path, "--host", "0.0.0.0")
    shown = capsys.readouterr().err
    assert "http://<this-machine-ip>:8766/?token=" in shown
    token = shown.split("/?token=")[1].split()[0]
    with TestClient(app, base_url=f"http://{HOST}", client=REMOTE) as client:
        assert client.get("/agent/ping").status_code == 403
        assert client.get("/agent/ping", headers={"x-pynebi-token": "wrong"}).status_code == 403
        assert client.get("/agent/ping", headers={"x-pynebi-token": token}).json()["agent"] is True


def test_daemon_beyond_loopback_uses_the_token_of_the_environment(monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.setenv("PYNEBI_TOKEN", "env-s3cret")
    app = run_daemon(monkeypatch, tmp_path, "--host", "192.0.2.10")
    assert "http://192.0.2.10:8766/?token=env-s3cret" in capsys.readouterr().err
    with TestClient(app, base_url=f"http://{HOST}", client=REMOTE) as client:
        assert client.get("/agent/ping", headers={"x-pynebi-token": "env-s3cret"}).status_code == 200


def test_daemon_on_loopback_prints_no_token_and_refuses_other_machines(monkeypatch, capsys, tmp_path) -> None:
    app = run_daemon(monkeypatch, tmp_path)
    assert "token" not in capsys.readouterr().err
    with TestClient(app, base_url=f"http://{HOST}", client=REMOTE) as client:
        assert client.get("/agent/ping").status_code == 403
    with TestClient(app) as client:  # the `nebi` CLI talks to 127.0.0.1
        assert client.get("/agent/ping").status_code == 200
