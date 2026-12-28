"""`GET /api/status` and the `status` pushed on `/ws/control` carry `ego_active` and `obstacle_avoidance_flags`, which the robot
reports in its scheduler status (https://github.com/mmaudet/nebi/issues/102).

They are in `telemetry`, as the robot sends them: `ego_active` true or false, the flags as a number whose bits nebi does not read.
The robot is the simulator, which reports `ego_active` 1 in the ego interaction (camera sub-mode 6) and 0 otherwise, and the flags
that a test tells it to report. Nothing here is sent to a real robot.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cockpit.app import create_app


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


def telemetry_of(client: TestClient) -> dict[str, Any]:
    telemetry: dict[str, Any] = client.get("/api/status").json()["telemetry"]
    return telemetry


@pytest.fixture()
def cockpit() -> Iterator[TestClient]:
    with TestClient(create_app(start_simulator=True)) as client:
        wait_until(lambda: telemetry_of(client)["posture_name"] == "BALANCING")
        yield client


@pytest.fixture()
def sim(cockpit: TestClient) -> MockNebiRobot:
    simulator: MockNebiRobot = cockpit.app.state.manager.simulator
    return simulator


def test_the_status_shows_ego_active_as_the_robot_reports_it(cockpit: TestClient) -> None:
    wait_until(lambda: telemetry_of(cockpit)["ego_active"] is False)

    assert cockpit.post("/api/motion/ego").json()["entered"] is True
    wait_until(lambda: telemetry_of(cockpit)["ego_active"] is True)

    assert cockpit.post("/api/motion/mission", json={"mission_id": 1, "sub_mode": 0}).status_code == 200
    wait_until(lambda: telemetry_of(cockpit)["ego_active"] is False)


def test_the_status_shows_the_obstacle_avoidance_flags_as_the_number_the_robot_reports(
    cockpit: TestClient, sim: MockNebiRobot
) -> None:
    wait_until(lambda: telemetry_of(cockpit)["obstacle_avoidance_flags"] == 0)

    sim.obstacle_avoidance_flags = 0b0101
    wait_until(lambda: telemetry_of(cockpit)["obstacle_avoidance_flags"] == 5)


def test_the_status_pushed_on_the_control_socket_has_both(cockpit: TestClient, sim: MockNebiRobot) -> None:
    assert cockpit.post("/api/motion/ego").json()["entered"] is True
    sim.obstacle_avoidance_flags = 0b0011
    with cockpit.websocket_connect("/ws/control") as socket:
        for _ in range(200):  # about 15 a second, and the simulator's scheduler status 2.5 times a second
            telemetry = json.loads(socket.receive_text())["telemetry"]
            if telemetry["ego_active"] is True and telemetry["obstacle_avoidance_flags"] == 3:
                break
        else:
            pytest.fail(
                f"the pushed status never showed both: {telemetry['ego_active']!r}, {telemetry['obstacle_avoidance_flags']!r}"
            )
