"""`nebi photo` still refuses, and nothing that nebi-cli says offers it any more.

Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/camera/unified_cmd`) marks the
take-photo command reserved: a planned feature that is not active in the current firmware, and one-way, so the robot would return
no error. nebi sends none, and nobody has checked it on an LZ100 (https://github.com/mmaudet/nebi/issues/75). The command stays,
so that whoever asks for a photo is told why there is none. The guide, the examples of the command and the capabilities that
`nebi info` lists no longer offer one.

The command lists the photos on the robot's media server before it asks the camera for one: that is a read over HTTP, which these
tests do not watch. What they watch is what the robot is sent on the bus, where a request for a photo would go.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from importlib import resources
from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi_cli import spec as S
from nebi_cli.cli import build_parser
from nebi_cli.daemon import create_agent_app


@dataclass
class Daemon:
    """The daemon on the simulator, and the topics that the simulator received."""

    http: TestClient
    received: list[str]

    def __call__(self, command: str, **args: Any) -> dict[str, Any]:
        return dict(self.http.post("/agent/call", json={"command": command, "args": args}).json())

    def camera_commands(self) -> list[str]:
        return [topic for topic in self.received if topic.startswith("/cmd/camera/")]


@pytest.fixture()
def daemon(monkeypatch: pytest.MonkeyPatch) -> Iterator[Daemon]:
    received: list[str] = []
    dispatch = sim_robot.dispatch_app_topic

    def recording(robot: Any, topic: str, msg: Any, seq: int) -> None:
        received.append(topic)
        dispatch(robot, topic, msg, seq)

    monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)
    app, _runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        session = Daemon(http, received)
        assert session("connect", sim=True)["ok"]
        yield session


@pytest.mark.parametrize("args", [{}, {"download": "./shot.jpg"}])
def test_photo_refuses_with_the_reason_of_the_reference_and_sends_no_camera_command(daemon: Daemon, args: dict[str, str]) -> None:
    r = daemon("photo", **args)

    assert r["ok"] is False
    assert r["error"]["code"] == "CAMERA_PHOTO_UNSUPPORTED"
    assert "reserved" in r["error"]["message"]
    assert "not active in the current firmware" in r["error"]["message"]
    assert "no photo handler" not in r["error"]["message"]  # what an LZ110 did on V26.10.28 is not known of the LZ100
    assert "/api/video/snapshot.jpg" in r["error"]["hint"]
    assert daemon.camera_commands() == []


def test_the_guide_no_longer_offers_a_photo() -> None:
    guide = resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8")

    assert "nebi photo" not in guide
    assert "`photo`" not in guide
    assert "nebi look -o ./quick.jpg" in guide  # a frame of the live stream is the picture that nebi offers


def test_the_command_table_gives_photo_no_example_and_says_that_it_is_refused() -> None:
    entry = S.schema_dict("photo")["commands"][0]

    assert list(entry["examples"]) == []
    assert "Refused with CAMERA_PHOTO_UNSUPPORTED" in entry["summary"]
    assert "reserved" in entry["summary"]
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
