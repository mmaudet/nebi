"""`nebi track` returns at once, so what keeps its lock alive is the follow watchdog of the server behind it: the command's
reply says so, and the lock ends 2 s later when neither a cockpit page nor a heartbeat is there."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi.types import CameraSubMode, MissionId
from nebi_cli.daemon import create_agent_app

Call = Callable[..., dict[str, Any]]
TIMEOUT_S = 0.5  # the watchdog's 2 s, shortened so that the tests do not wait for it


@pytest.fixture()
def daemon() -> Iterator[tuple[Call, TestClient, MockNebiRobot]]:
    """`call(command, **args)` on the agent API with the simulator behind it, the HTTP client of the same server, and the
    simulator itself."""
    app, runtime = create_agent_app(port=0)
    runtime.manager.watchdog.timeout_s, runtime.manager.watchdog.retry_s, runtime.manager.watchdog.poll_s = TIMEOUT_S, 0.2, 0.02
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        yield call, http, runtime.manager.simulator


def wait_for(pred: Callable[[], object], timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def in_manual_without_target(sim: MockNebiRobot) -> bool:
    return not sim.tracking_enabled and sim.mission_id == int(MissionId.CAMERA) and sim.sub_mode == int(CameraSubMode.MANUAL)


def test_track_says_that_its_lock_lasts_only_while_a_page_or_a_heartbeat_is_there(daemon) -> None:
    call, _http, sim = daemon
    reply = call("track", target="0.5,0.5")
    assert reply["ok"] and reply["result"]["locked_point"] == [0.5, 0.5]  # what it returned before is unchanged
    (note,) = [w for w in reply["warnings"] if "heartbeat" in w]
    assert "cockpit page" in note and "/api/control/heartbeat" in note and f"{TIMEOUT_S:g} s" in note
    assert wait_for(lambda: sim.tracking_enabled)


def test_a_lock_started_through_the_agent_api_is_released_when_nobody_controls_it(daemon) -> None:
    call, http, sim = daemon
    assert call("track", target="0.5,0.5")["ok"]
    assert wait_for(lambda: sim.tracking_enabled)  # like the robot, it starts a moment after the acknowledgement
    assert wait_for(lambda: in_manual_without_target(sim))
    assert wait_for(lambda: not http.get("/api/status").json()["control"]["armed"])  # the telemetry confirmed it
    assert http.get("/api/status").json()["control"]["last_stop"]["reason"].startswith("no control client answered")


def test_a_script_that_heartbeats_keeps_the_lock_of_nebi_track(daemon) -> None:
    call, http, sim = daemon
    assert call("track", target="0.5,0.5")["ok"]
    for _ in range(int(4 * TIMEOUT_S / 0.1)):  # four times the timeout
        assert http.post("/api/control/heartbeat").status_code == 200
        time.sleep(0.1)
    assert sim.tracking_enabled
    assert wait_for(lambda: in_manual_without_target(sim))  # and it is released once the script stops
