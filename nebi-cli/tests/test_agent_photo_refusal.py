"""`nebi photo` still refuses, and nothing that nebi-cli says offers it any more.

Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/camera/unified_cmd`) lists the
take-photo command as reserved. nebi sends none, and nobody has checked it on an LZ100 (https://github.com/mmaudet/nebi/issues/75).
The command stays, so that whoever asks for a photo is told why there is none: the reason is the one that nebi-lib writes once
(`PHOTO_REFUSAL_REASON`, which a test of nebi-lib pins), and these tests ask for the code and for the name of the reference. The
guide, the examples of the command and the capabilities that `nebi info` lists no longer offer a photo.

The command refuses first: it neither asks the camera nor lists anything on the robot's media server. The tests watch what the
simulator is sent: a command for the camera on the bus, and a request for its media over HTTP.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from importlib import resources
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.types import ASGIApp, Receive, Scope, Send

import nebi.sim.robot as sim_robot
from nebi_cli import spec as S
from nebi_cli.cli import build_parser
from nebi_cli.daemon import create_agent_app


class SeenPaths:
    """ASGI wrapper noting the path of every HTTP request that reaches the simulator's HTTP app."""

    def __init__(self, app: ASGIApp, paths: list[str]) -> None:
        self.app = app
        self.paths = paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            self.paths.append(scope["path"])
        await self.app(scope, receive, send)


@dataclass
class Daemon:
    """The daemon on the simulator, the topics that the simulator received and the paths of the HTTP requests that it got."""

    http: TestClient
    received: list[str]
    requested: list[str]

    def __call__(self, command: str, **args: Any) -> dict[str, Any]:
        return dict(self.http.post("/agent/call", json={"command": command, "args": args}).json())

    def camera_commands(self) -> list[str]:
        return [topic for topic in self.received if topic.startswith("/cmd/camera/")]

    def media_requests(self) -> list[str]:
        return [path for path in self.requested if path.startswith("/media/")]


@pytest.fixture()
def daemon(monkeypatch: pytest.MonkeyPatch) -> Iterator[Daemon]:
    received: list[str] = []
    requested: list[str] = []
    dispatch = sim_robot.dispatch_app_topic
    build_http_app = sim_robot.build_http_app

    def recording(robot: Any, topic: str, msg: Any, seq: int) -> None:
        received.append(topic)
        dispatch(robot, topic, msg, seq)

    monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)
    monkeypatch.setattr(sim_robot, "build_http_app", lambda robot: SeenPaths(build_http_app(robot), requested))
    app, _runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        session = Daemon(http, received, requested)
        assert session("connect", sim=True)["ok"]
        yield session


@pytest.mark.parametrize("args", [{}, {"download": "./shot.jpg"}])
def test_photo_refuses_naming_the_reference_and_sends_nothing_to_the_simulator(daemon: Daemon, args: dict[str, str]) -> None:
    r = daemon("photo", **args)

    assert r["ok"] is False
    assert r["error"]["code"] == "CAMERA_PHOTO_UNSUPPORTED"
    assert "Mondo's reference" in r["error"]["message"]
    assert "/api/video/snapshot.jpg" in r["error"]["hint"]
    assert daemon.camera_commands() == []
    assert daemon.media_requests() == []  # no listing of the photos on the robot either


def test_the_guide_no_longer_offers_a_photo_and_still_says_what_it_said_of_look() -> None:
    guide = resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8")

    assert "nebi photo" not in guide
    assert "`photo`" not in guide
    assert "full resolution" not in guide
    assert "nebi look -o ./quick.jpg" in guide  # a frame of the live stream is the picture that nebi offers
    assert "# instant low-res frame from the live stream" in guide
    assert re.search(r"`look` is the live stream \(\S*640\S*960 px wide\)", guide)


def test_the_command_table_gives_photo_no_example_and_says_that_it_is_refused() -> None:
    entry = S.schema_dict("photo")["commands"][0]

    assert list(entry["examples"]) == []
    assert "Refused with CAMERA_PHOTO_UNSUPPORTED" in entry["summary"]
    assert "Mondo's reference" in entry["summary"]
    assert "full-resolution" not in entry["summary"]


def test_the_help_of_photo_shows_no_example(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["photo", "--help"])

    shown = capsys.readouterr().out
    assert "examples:" not in shown
    assert "nebi photo --download" not in shown


def test_nebi_info_does_not_list_photos_among_the_capabilities_of_the_camera(daemon: Daemon) -> None:
    camera = daemon("info")["result"]["capabilities"]["camera"]

    assert "photo" not in camera
    assert "video" in camera  # the rest of the list stays
