"""`POST /api/camera/photo` still refuses, gives the reason of nebi-lib, and sends nothing to the robot.

nebi-lib writes the reason once (`PHOTO_REFUSAL_REASON`, which a test of nebi-lib pins), and it names Mondo's reference
(https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/camera/unified_cmd`). Nobody has checked the
command on an LZ100 (https://github.com/mmaudet/nebi/issues/75), and the camera of an LZ110 that an older comment speaks of is not
this robot. These tests ask for the code, for the name of the reference, and for what the simulator receives.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi_cockpit.app import create_app

UNIFIED_CMD = "/cmd/camera/unified_cmd"


def test_the_photo_route_refuses_naming_the_reference_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    received: list[str] = []
    dispatch = sim_robot.dispatch_app_topic

    def recording(robot: Any, topic: str, msg: Any, seq: int) -> None:
        received.append(topic)
        dispatch(robot, topic, msg, seq)

    monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)
    with TestClient(create_app(start_simulator=True)) as client:
        response = client.post("/api/camera/photo")

        assert response.status_code == 501
        body = response.json()
        assert body["ok"] is False
        assert body["error"]["code"] == "CAMERA_PHOTO_UNSUPPORTED"
        assert body["error"]["recoverable"] is False
        assert "/api/video/snapshot.jpg" in body["error"]["hint"]
        assert "Mondo's reference" in body["detail"]
        assert UNIFIED_CMD not in received


def test_the_description_of_the_route_names_the_reference_and_says_it_was_not_checked() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        description = client.get("/openapi.json").json()["paths"]["/api/camera/photo"]["post"]["description"]

    assert "Mondo's reference" in description
    assert "was not checked" in description
    assert "older firmware" not in description
