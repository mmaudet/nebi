"""`nebi state --full` shows `function_status_is_locked` next to the scheduler status's `is_locked`.

See https://github.com/mmaudet/nebi/issues/114. The robot is the simulator, which reports `is_locked` in the scheduler status
(0 while it is standing, and it starts standing) and sends no function status, so the test sends one on its bus, as a robot
would. The compact `state` that every reply carries has only the scheduler status's reading, `locomotion_locked`.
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


def test_state_full_shows_what_the_function_status_says_apart_from_the_scheduler_status(
    daemon: tuple[Call, AgentRuntime],
) -> None:
    call, runtime = daemon

    def full() -> dict[str, Any]:
        shown: dict[str, Any] = call("state", full=True)["result"]
        return shown

    wait_until(lambda: full()["topic_ts"].get("/status/scheduler/status"))
    assert full()["is_locked"] is False, "the simulator stands, and says so in its scheduler status"
    assert full()["function_status_is_locked"] is None, "the simulator sends no function status"

    runtime.manager.simulator.bus.publish("/status/function/status", is_locked=1)
    wait_until(lambda: full()["function_status_is_locked"] is True)

    shown = full()
    assert shown["is_locked"] is False, "the function status does not overrule the scheduler status"
    assert call("state")["state"]["locomotion_locked"] is False
