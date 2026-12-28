"""`nebi state` and `nebi status` show `ego_active` and `obstacle_avoidance_flags` of the robot's scheduler status.

See https://github.com/mmaudet/nebi/issues/102. Every reply carries the compact `state`, and it has both fields.
`nebi status` prints it next to the daemon's own status, which has no telemetry, and `nebi state --full`, the whole
telemetry, has the fields too. The flags are the number that the robot sends: nothing reads their bits. The robot is the
simulator, which reports `ego_active` 1 in the ego interaction (camera sub-mode 6) and 0 otherwise, and the flags that a
test tells it to report.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi_cli.daemon import create_agent_app
from nebi_cli.runtime import AgentRuntime

Call = Callable[..., dict[str, Any]]


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


@pytest.fixture
def daemon() -> Iterator[tuple[Call, AgentRuntime]]:
    """The agent's daemon with the simulator connected: `call(command, **args)` as `nebi` makes it, and the runtime."""
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            answer: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return answer

        assert call("connect", sim=True)["ok"]
        yield call, runtime


def test_state_shows_ego_active_and_the_obstacle_avoidance_flags_as_the_robot_reports_them(
    daemon: tuple[Call, AgentRuntime],
) -> None:
    call, runtime = daemon
    wait_until(lambda: call("state")["state"]["ego_active"] is False)
    assert call("state")["state"]["obstacle_avoidance_flags"] == 0

    assert call("mode", mode="ego")["ok"]
    wait_until(lambda: call("state")["state"]["ego_active"] is True)

    runtime.manager.simulator.obstacle_avoidance_flags = 0b0101
    wait_until(lambda: call("state")["state"]["obstacle_avoidance_flags"] == 5)

    full = call("state", full=True)["result"]
    assert full["ego_active"] is True and full["obstacle_avoidance_flags"] == 5


def test_status_shows_them_too_in_the_state_that_its_reply_carries(daemon: tuple[Call, AgentRuntime]) -> None:
    call, runtime = daemon

    def ego_and_flags() -> tuple[object, object]:
        state = call("status")["state"]
        return state["ego_active"], state["obstacle_avoidance_flags"]

    wait_until(lambda: ego_and_flags() == (False, 0))

    assert call("mode", mode="ego")["ok"]
    runtime.manager.simulator.obstacle_avoidance_flags = 0b0101
    wait_until(lambda: ego_and_flags() == (True, 5))
