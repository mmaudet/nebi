"""`POST /api/camera/photo` still refuses, gives the reason that Mondo's reference gives, and sends nothing to the robot.

The reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/camera/unified_cmd`) marks the
take-photo command reserved: a planned feature that is not active in the current firmware. The command is one-way, so the robot
would return no error. Nobody has checked it on an LZ100 (https://github.com/mmaudet/nebi/issues/75), and the camera of an
LZ110 that an older comment speaks of is not this robot.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi_cockpit.app import create_app

UNIFIED_CMD = "/cmd/camera/unified_cmd"


def test_the_photo_route_refuses_with_the_reason_of_the_reference_and_sends_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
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
        reason = body["detail"]
        assert "reserved" in reason
        assert "not active in the current firmware" in reason
        assert "no error" in reason
        assert "no photo handler" not in reason  # what an LZ110 did on V26.10.28 is not known of the LZ100
        assert UNIFIED_CMD not in received


def test_the_description_of_the_route_gives_the_same_reason_and_says_it_was_not_checked() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        description = client.get("/openapi.json").json()["paths"]["/api/camera/photo"]["post"]["description"]

    text = " ".join(description.split())
    assert "marks that command reserved" in text
    assert "not active in the current firmware" in text
    assert "Whether an LZ100 acts on it was not checked" in text
    assert "older firmware" not in text
