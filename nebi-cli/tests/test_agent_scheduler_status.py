"""`nebi state` shows `ego_active` and `obstacle_avoidance_flags` of the robot's scheduler status (https://github.com/mmaudet/nebi/issues/102).

The compact `state` that every reply carries has them, and `nebi state --full`, which is the whole telemetry, has them too. The
flags are the number that the robot sends: nothing reads their bits. The robot is the simulator, which reports `ego_active` 1 in
the ego interaction (camera sub-mode 6) and 0 otherwise, and the flags that a test tells it to report. `nebi status` is the
daemon's own status, and has no telemetry.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from fastapi.testclient import TestClient

from nebi_cli.daemon import create_agent_app


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


def test_state_shows_ego_active_and_the_obstacle_avoidance_flags_as_the_robot_reports_them() -> None:
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            answer: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return answer

        assert call("connect", sim=True)["ok"]
        wait_until(lambda: call("state")["state"]["ego_active"] is False)
        assert call("state")["state"]["obstacle_avoidance_flags"] == 0

        assert call("mode", mode="ego")["ok"]
        wait_until(lambda: call("state")["state"]["ego_active"] is True)

        runtime.manager.simulator.obstacle_avoidance_flags = 0b0101
        wait_until(lambda: call("state")["state"]["obstacle_avoidance_flags"] == 5)

        full = call("state", full=True)["result"]
        assert full["ego_active"] is True and full["obstacle_avoidance_flags"] == 5
