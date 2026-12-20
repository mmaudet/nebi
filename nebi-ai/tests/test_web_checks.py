"""The web UI drives the robot, so it refuses what another site or another machine sends. The checks are the cockpit's
(`nebi_cockpit.security`): the Host, the Origin or Referer, and a token for other machines."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from nebi_ai.agent import PetAgentSession
from nebi_ai.bridge import RobotBridge, RobotTarget
from nebi_ai.cli import main as cli_main
from nebi_ai.config import MemoryStore
from nebi_ai.web import create_web_app

TOKEN = "a-token-of-the-test"
LOCAL = {"base_url": "http://127.0.0.1:8780", "client": ("127.0.0.1", 50000)}
REMOTE = {"base_url": "http://192.0.2.10:8780", "client": ("192.0.2.30", 50000)}  # another machine, on this one's address


@pytest.fixture(autouse=True)
def no_token_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYNEBI_TOKEN", raising=False)


@pytest.fixture()
def build(tmp_path: Path) -> Callable[..., FastAPI]:
    """Build the web app, without a robot."""

    def make(**exposure: Any) -> FastAPI:
        session = PetAgentSession(RobotBridge(RobotTarget(sim=True)), memory_store=MemoryStore(tmp_path / "home"))
        session._stop_event.set()  # /api/events ends after its first message
        return create_web_app(session, manage_lifecycle=False, start_autonomy=False, **exposure)

    return make


def state_changing_routes(app: FastAPI) -> list[tuple[str, str]]:
    return [
        (method, route.path.replace("{rel_path:path}", "notes.md"))
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods - {"GET", "HEAD"}
    ]


# ------------------------------------------------------------------------------------------------------- other sites


@pytest.mark.parametrize(
    "headers",
    [{"Origin": "https://evil.example"}, {"Origin": "null"}, {"Referer": "https://evil.example/page"}],
    ids=["foreign Origin", "null Origin", "foreign Referer only"],
)
def test_another_site_cannot_change_anything(build: Callable[..., FastAPI], headers: dict[str, str]) -> None:
    app = build()
    routes = state_changing_routes(app)
    assert ("POST", "/api/action") in routes and ("DELETE", "/api/memories/notes.md") in routes
    client = TestClient(app, **LOCAL)
    answers = {route: client.request(*route, headers=headers, json={}).status_code for route in routes}
    assert answers == dict.fromkeys(routes, 403)


def test_a_host_name_that_is_not_this_machines_is_refused(build: Callable[..., FastAPI]) -> None:
    client = TestClient(build(), **LOCAL)
    for path in ("/", "/api/info", "/api/camera.jpg"):
        assert client.get(path, headers={"Host": "evil.example:8780"}).status_code == 403


# ---------------------------------------------------------------------------------------------------- other machines


def test_this_machine_works_as_before_with_or_without_a_token(build: Callable[..., FastAPI]) -> None:
    for exposure in ({}, {"bind_host": "0.0.0.0", "token": TOKEN}):
        client = TestClient(build(**exposure), **LOCAL)
        assert client.get("/").status_code == 200
        own_page = {"Origin": "http://127.0.0.1:8780"}
        assert client.put("/api/memories/notes.md", json={"content": "sunny spots"}, headers=own_page).status_code == 200
        assert client.get("/api/memories/notes.md").json()["content"] == "sunny spots"  # curl sends no Origin


def test_another_machine_gets_the_page_but_needs_the_token_for_the_api(build: Callable[..., FastAPI]) -> None:
    client = TestClient(build(bind_host="0.0.0.0", token=TOKEN), **REMOTE)
    page = client.get("/")
    assert page.status_code == 200 and page.text.index("/static/auth.js") < page.text.index("/api/info")
    script = client.get("/static/auth.js")
    assert script.status_code == 200 and "javascript" in script.headers["content-type"] and "X-Pynebi-Token" in script.text

    assert client.get("/api/info").status_code == 403
    assert client.post("/api/session/reset").status_code == 403
    assert client.get("/api/info", headers={"X-Pynebi-Token": "wrong"}).status_code == 403
    assert client.get("/api/info", headers={"X-Pynebi-Token": TOKEN}).status_code == 200


def test_the_event_stream_the_pictures_and_the_clips_take_the_token_from_the_cookie(build: Callable[..., FastAPI]) -> None:
    """A page cannot add a header to an EventSource, an image or an audio element: `auth.js` sets a cookie for them."""
    client = TestClient(build(bind_host="0.0.0.0", token=TOKEN), **REMOTE)
    assert client.get("/api/events").status_code == 403
    client.cookies.set("pynebi_token", TOKEN)
    events = client.get("/api/events")
    assert events.status_code == 200 and '"type": "hello"' in events.text


def test_without_a_token_only_this_machine_is_served(build: Callable[..., FastAPI]) -> None:
    client = TestClient(build(), **REMOTE)
    assert [client.get(path).status_code for path in ("/", "/api/info")] == [403, 403]


# ---------------------------------------------------------------------------------------------------------- nebi-ai run


def run_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *options: str) -> FastAPI:
    """`nebi-ai run`, stopped where it would serve the app, which is returned."""
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    assert cli_main(["run", "--sim", "--memory-dir", str(tmp_path / "home"), *options]) == 0
    return served[0]


def test_run_for_other_machines_prints_the_url_that_carries_the_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app = run_command(monkeypatch, tmp_path, "--web-host", "0.0.0.0")
    printed = re.search(r"http://\S+:8780/\?token=(\S+)", capsys.readouterr().err)
    assert printed is not None
    client = TestClient(app, **REMOTE)
    assert client.get("/api/info").status_code == 403
    assert client.get("/api/info", headers={"X-Pynebi-Token": printed[1]}).status_code == 200


def test_run_with_open_gives_the_token_to_the_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """On the address of the network, this machine's own browser does not come from loopback: it needs the token too."""
    opened, is_open = [], threading.Event()
    monkeypatch.setenv("PYNEBI_TOKEN", "one & two")
    monkeypatch.setattr("webbrowser.open", lambda url: (opened.append(url), is_open.set()))
    run_command(monkeypatch, tmp_path, "--web-host", "192.0.2.10", "--open")
    assert is_open.wait(5.0) and opened == ["http://192.0.2.10:8780/?token=one%20%26%20two"]


def test_run_on_this_machine_only_needs_no_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    app = run_command(monkeypatch, tmp_path)
    assert "token" not in capsys.readouterr().err
    assert TestClient(app, **LOCAL).get("/api/info").status_code == 200
