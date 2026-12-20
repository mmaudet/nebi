"""POST /api/motion/estop pauses the robot however often it is sent; only POST /api/motion/resume releases the pause."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cockpit.app import create_app


@pytest.fixture()
def cockpit():
    with TestClient(create_app(start_simulator=True)) as client:
        yield client


def _status(client) -> tuple[bool | None, bool]:
    status = client.get("/api/status").json()
    return status["telemetry"]["is_paused"], status["estop_unconfirmed"]


def _wait_for_status(client, expected: tuple[bool | None, bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while (seen := _status(client)) != expected:
        assert time.monotonic() < deadline, f"last status: {seen}"
        time.sleep(0.02)


def test_a_second_estop_leaves_the_robot_paused_and_resume_releases_it(cockpit) -> None:
    simulator = cockpit.app.state.manager.simulator
    _wait_for_status(cockpit, (False, False))
    for _ in range(2):
        answer = cockpit.post("/api/motion/estop").json()
        assert (answer["ok"], answer["is_paused"]) == (True, True)
        assert "hint" not in answer
        assert simulator.paused
        assert _status(cockpit) == (True, False)

    answer = cockpit.post("/api/motion/resume").json()
    assert (answer["ok"], answer["is_paused"]) == (True, False)
    assert not simulator.paused
    assert _status(cockpit) == (False, False)


def test_an_estop_that_the_robot_does_not_confirm_is_not_reported_as_done(cockpit, monkeypatch) -> None:
    _wait_for_status(cockpit, (False, False))
    monkeypatch.setattr(MockNebiRobot, "apply_joystick_state", lambda self, state, **kwargs: None)
    answer = cockpit.post("/api/motion/estop").json()
    assert (answer["ok"], answer["is_paused"]) == (False, False)
    assert "may still move" in answer["hint"]
    assert _status(cockpit) == (False, True)

    assert cockpit.post("/api/motion/resume").json()["ok"] is True
    assert _status(cockpit) == (False, False)


def test_the_status_without_a_robot_has_no_pending_stop() -> None:
    with TestClient(create_app()) as client:
        status = client.get("/api/status").json()
        assert status["telemetry"] is None and status["estop_unconfirmed"] is False
        assert client.post("/api/motion/resume").status_code == 503


def test_the_end_of_spotlight_when_no_page_answers_leaves_the_pause(cockpit) -> None:
    manager = cockpit.app.state.manager
    assert cockpit.post("/api/tracking/follow_mode", json={"mode": "spotlight"}).status_code == 200
    cockpit.post("/api/motion/estop")
    deadline = time.monotonic() + 10.0
    while manager.watchdog.status()["last_stop"] is None:
        assert time.monotonic() < deadline, "the watchdog did not end Spotlight"
        time.sleep(0.05)
    assert manager.simulator.paused
    assert _status(cockpit) == (True, False)
