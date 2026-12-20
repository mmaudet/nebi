"""POST /api/motion/estop pauses the robot however often it is sent; only POST /api/motion/resume releases the pause."""

from __future__ import annotations

import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from nebi.client import AsyncNebiClient
from nebi.domains.motion import MotionController
from nebi.domains.system import SystemController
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


OUT_OF_REACH = (None, True)


def _wait_until_the_link_is_down(client, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while client.get("/api/status").json()["connected"]:
        assert time.monotonic() < deadline, "the link did not drop"
        time.sleep(0.02)


def _connect(client) -> None:
    assert client.post("/api/connection", json={"mode": "simulator"}).status_code == 200


def test_a_stop_pressed_while_the_link_is_down_goes_out_when_it_is_back(cockpit) -> None:
    _wait_for_status(cockpit, (False, False))
    cockpit.post("/api/sim/link_drop", json={"duration_sec": 4.2})  # longer than the heartbeat timeout
    _wait_until_the_link_is_down(cockpit)
    response = cockpit.post("/api/motion/estop")
    assert response.status_code == 200
    answer = response.json()
    assert (answer["ok"], answer["is_paused"]) == (False, None) and "out of reach" in answer["hint"]
    assert _status(cockpit) == OUT_OF_REACH
    _wait_for_status(cockpit, (True, False), timeout=15.0)


def test_resume_takes_back_a_stop_that_waits_for_the_link(cockpit) -> None:
    _wait_for_status(cockpit, (False, False))
    cockpit.post("/api/sim/link_drop", json={"duration_sec": 4.2})
    _wait_until_the_link_is_down(cockpit)
    cockpit.post("/api/motion/estop")
    answer = cockpit.post("/api/motion/resume").json()
    assert (answer["ok"], answer["is_paused"]) == (False, None) and "No stop waits" in answer["hint"]
    assert _status(cockpit) == (None, False)
    _wait_for_status(cockpit, (False, False), timeout=15.0)
    time.sleep(1.5)  # past the moment when a stop that waits goes out
    assert _status(cockpit) == (False, False) and not cockpit.app.state.manager.simulator.paused


def test_a_stop_pressed_before_the_first_connection_waits_for_the_robot() -> None:
    with TestClient(create_app()) as client:
        answer = client.post("/api/motion/estop").json()
        assert (answer["ok"], answer["is_paused"]) == (False, None) and "out of reach" in answer["hint"]
        assert client.get("/api/status").json()["estop_unconfirmed"] is True
        _connect(client)
        assert _status(client) == (True, False)  # the answer to the connection came after the stop
        assert client.post("/api/motion/resume").json()["is_paused"] is False


def test_a_stop_outlives_a_connection_that_somebody_closes_and_opens_again(cockpit) -> None:
    simulator = cockpit.app.state.manager.simulator
    cockpit.post("/api/motion/estop")
    status = cockpit.post("/api/connection/disconnect").json()
    assert status["estop_unconfirmed"] is True and status["estop_waiting"] is True
    simulator.simulate_restart()
    _connect(cockpit)
    assert _status(cockpit) == (True, False) and simulator.paused


def test_resume_without_a_link_takes_back_the_stop_for_good(cockpit) -> None:
    simulator = cockpit.app.state.manager.simulator
    cockpit.post("/api/motion/estop")
    cockpit.post("/api/connection/disconnect")
    simulator.simulate_restart()
    answer = cockpit.post("/api/motion/resume").json()
    assert (answer["ok"], answer["is_paused"]) == (False, None) and "No stop waits" in answer["hint"]
    assert cockpit.get("/api/status").json()["estop_unconfirmed"] is False
    assert cockpit.post("/api/motion/resume").status_code == 503  # nothing is left to take back
    _connect(cockpit)
    _wait_for_status(cockpit, (False, False))
    time.sleep(1.5)
    assert not simulator.paused


def test_a_stop_waits_for_the_robot_that_it_was_meant_for(cockpit, monkeypatch) -> None:
    simulator = cockpit.app.state.manager.simulator
    cockpit.post("/api/motion/estop")
    cockpit.post("/api/connection/disconnect")
    simulator.simulate_restart()

    with monkeypatch.context() as patch:

        async def another_one(self, timeout: float = 1.0) -> str:
            return "another robot"

        patch.setattr(SystemController, "get_serial_number", another_one)
        _connect(cockpit)
        _wait_for_status(cockpit, (False, False))
        assert not simulator.paused
        assert cockpit.get("/api/status").json()["estop_waiting"] is True and cockpit.app.state.manager.stop_asked

        assert cockpit.post("/api/motion/estop").json()["is_paused"] is True  # a stop for the robot that is connected
        assert cockpit.post("/api/motion/resume").json()["is_paused"] is False
        assert cockpit.get("/api/status").json()["estop_waiting"] is True  # the first one still waits
        cockpit.post("/api/connection/disconnect")

    _connect(cockpit)
    assert _status(cockpit) == (True, False)
    assert cockpit.get("/api/status").json()["estop_waiting"] is False


def test_resume_takes_back_a_stop_that_waits_for_another_robot_than_the_connected_one(cockpit, monkeypatch) -> None:
    cockpit.post("/api/motion/estop")
    cockpit.post("/api/connection/disconnect")
    cockpit.app.state.manager.simulator.simulate_restart()

    with monkeypatch.context() as patch:

        async def another_one(self, timeout: float = 1.0) -> str:
            return "another robot"

        patch.setattr(SystemController, "get_serial_number", another_one)
        _connect(cockpit)
        _wait_for_status(cockpit, (False, False))
        answer = cockpit.post("/api/motion/resume").json()
        assert answer["is_paused"] is None and "No stop waits" in answer["hint"]
        assert cockpit.get("/api/status").json()["estop_waiting"] is False and not cockpit.app.state.manager.stop_asked

    _connect(cockpit)
    _wait_for_status(cockpit, (False, False))


def test_a_stop_pressed_while_another_robot_is_being_connected_goes_to_it(cockpit, monkeypatch) -> None:
    """Nobody can tell which of the two it was meant for."""
    connect_flow = AsyncNebiClient.connect_flow

    async def press_and_connect(*args: object, **kwargs: object) -> AsyncNebiClient:
        await cockpit.app.state.manager.emergency_stop()
        return await connect_flow(*args, **kwargs)

    async def another_one(self, timeout: float = 1.0) -> str:
        return "another robot"

    monkeypatch.setattr(AsyncNebiClient, "connect_flow", press_and_connect)
    monkeypatch.setattr(SystemController, "get_serial_number", another_one)
    _connect(cockpit)
    assert _status(cockpit) == (True, False)


def test_a_stop_outlives_a_connection_that_is_cancelled_as_it_goes_out(cockpit, monkeypatch) -> None:
    simulator = cockpit.app.state.manager.simulator
    cockpit.post("/api/motion/estop")
    cockpit.post("/api/connection/disconnect")
    simulator.simulate_restart()

    with monkeypatch.context() as patch:

        async def a_newer_request_comes(self) -> None:
            raise asyncio.CancelledError

        patch.setattr(MotionController, "_ensure_baseline_sent", a_newer_request_comes)
        response = cockpit.post("/api/connection", json={"mode": "simulator"})
        assert response.json()["error"]["code"] == "LINK_OP_CANCELLED"

    _connect(cockpit)
    assert _status(cockpit) == (True, False)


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
