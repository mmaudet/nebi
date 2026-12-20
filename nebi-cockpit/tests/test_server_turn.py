"""The half-turn of `/ws/control`: the page that asks for it holds it, as it holds a stick."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cockpit.app import create_app

CENTRED = (0.0, 0.0, 0.0, 0.0)


def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.01)


@pytest.fixture()
def cockpit() -> Iterator[TestClient]:
    with TestClient(create_app(start_simulator=True)) as client:
        wait_until(lambda: client.get("/api/status").json()["telemetry"]["posture_name"] == "BALANCING")
        yield client


@pytest.fixture()
def sim(cockpit: TestClient) -> MockNebiRobot:
    simulator: MockNebiRobot = cockpit.app.state.manager.simulator
    return simulator


def sticks(cockpit: TestClient) -> tuple[float, float, float, float]:
    joystick = cockpit.app.state.manager.client.motion.joystick
    return (joystick.lx, joystick.ly, joystick.rx, joystick.ry)


def turn(ws: Any, action: str) -> None:
    ws.send_json({"type": "turn", "action": action})


def answer(ws: Any, *, hold: bool, also: Callable[[], None] = lambda: None) -> dict[str, Any]:
    """Read the socket until the answer to the turn. With `hold`, say at each status message that the page still wants it."""
    deadline = time.monotonic() + 8.0
    while (message := ws.receive_json())["type"] != "turn":
        assert time.monotonic() < deadline, "no answer to the turn"
        if hold:
            turn(ws, "hold")
        also()
    return dict(message)


def test_the_page_that_holds_it_gets_half_a_turn(cockpit, sim) -> None:
    start = sim.yaw_rad
    with cockpit.websocket_connect("/ws/control") as ws:
        turn(ws, "start")
        result = answer(ws, hold=True)
        assert (result["ok"], result["stopped_reason"], result["direction"]) == (True, "done", "left")
        assert (result["requested_deg"], result["estimated_deg"]) == (180.0, 180.0)
        wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01)
    turned = abs(math.degrees((sim.yaw_rad - start + math.pi) % (2 * math.pi) - math.pi))
    assert turned >= 180 * 0.85
    assert sticks(cockpit) == CENTRED


def _other_page_drives(cockpit: TestClient, _ws: Any) -> None:
    with cockpit.websocket_connect("/ws/control") as other:
        other.send_json({"type": "joystick", "ly": 0.3})
        wait_until(lambda: sticks(cockpit)[1] == 0.3)


@pytest.mark.parametrize(
    ("end_it", "reason"),
    [
        (lambda _cockpit, ws: turn(ws, "stop"), "stopped"),
        (lambda _cockpit, ws: ws.send_json({"type": "joystick", "ly": 0.3}), "taken_over"),
        (_other_page_drives, "taken_over"),
        (lambda cockpit, _ws: cockpit.post("/api/motion/estop"), "emergency_stop"),
        (lambda _cockpit, ws: ws.send_text('{"type": "joystick", "ly": NaN}'), "stopped"),
    ],
    ids=["stop", "a stick", "a stick on another page", "E-STOP", "a malformed stick"],
)
def test_the_half_turn_ends_early_although_the_page_goes_on_holding_it(cockpit, sim, end_it, reason: str) -> None:
    with cockpit.websocket_connect("/ws/control") as ws:
        turn(ws, "start")
        wait_until(lambda: sim.yaw_rate_rps > 0.3)
        end_it(cockpit, ws)
        result = answer(ws, hold=True)
        assert (result["ok"], result["stopped_reason"]) == (True, reason)
        assert result["estimated_deg"] < 90

        for _ in range(10):  # what the page still sends does not start another one
            turn(ws, "hold")
            ws.receive_json()
        wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01)
        assert sticks(cockpit)[2] == 0.0


@pytest.mark.parametrize("deadman_ms", [300, 5000])  # no longer than a stick that is not sent again, 0.5 s
def test_a_page_that_freezes_loses_the_half_turn(cockpit, sim, deadman_ms: int) -> None:
    with cockpit.websocket_connect(f"/ws/control?deadman_ms={deadman_ms}") as ws:
        turn(ws, "start")
        wait_until(lambda: sim.yaw_rate_rps > 0.3)
        turn(ws, "hold")
        held = time.monotonic()
        result = answer(ws, hold=False)  # the page still gets the messages, but sends nothing any more
        assert result["stopped_reason"] == "stopped"
        assert time.monotonic() - held < 1.0
        assert sticks(cockpit) == CENTRED


def test_a_page_that_closes_loses_the_half_turn(cockpit, sim) -> None:
    with cockpit.websocket_connect("/ws/control?deadman_ms=5000") as ws:
        turn(ws, "start")
        wait_until(lambda: sim.yaw_rate_rps > 0.3)
    wait_until(lambda: sticks(cockpit) == CENTRED, timeout=0.5)
    wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01, timeout=1.0)


def test_centred_sticks_do_not_end_it(cockpit, sim) -> None:
    """Every page sends its sticks, centred, when it opens and when a slider moves."""
    sim.config_store["md_function.max_yaw_rate"] = 360.0
    with cockpit.websocket_connect("/ws/control") as ws, cockpit.websocket_connect("/ws/control") as other:

        def centred() -> None:
            for page in (ws, other):
                page.send_json({"type": "joystick", "lx": 0, "ly": 0, "rx": 0, "ry": 0, "height": 0.6})

        turn(ws, "start")
        result = answer(ws, hold=True, also=centred)
    assert (result["stopped_reason"], result["estimated_deg"]) == ("done", 180.0)


def test_a_second_request_during_the_half_turn_adds_nothing(cockpit, sim) -> None:
    sim.config_store["md_function.max_yaw_rate"] = 360.0
    with cockpit.websocket_connect("/ws/control") as ws:
        turn(ws, "start")
        wait_until(lambda: sim.yaw_rate_rps > 0.3)
        turn(ws, "start")
        assert answer(ws, hold=True)["stopped_reason"] == "done"
        wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01)
        turn(ws, "hold")
        time.sleep(0.3)
        assert abs(sim.yaw_rate_rps) < 0.01


def test_a_folded_robot_is_not_turned(cockpit, sim) -> None:
    assert cockpit.post("/api/motion/sit").status_code == 200
    wait_until(lambda: cockpit.get("/api/status").json()["telemetry"]["posture_name"] == "FOLDED")
    with cockpit.websocket_connect("/ws/control") as ws:
        turn(ws, "start")
        result = answer(ws, hold=True)
        assert (result["ok"], result["error"]["code"]) == (False, "TURN_NEEDS_STANDING")
        assert "while it stands" in result["detail"]


def test_without_a_robot_the_page_is_told_so() -> None:
    with TestClient(create_app(start_simulator=False)) as client, client.websocket_connect("/ws/control") as ws:
        turn(ws, "start")
        result = answer(ws, hold=True)
        assert (result["ok"], result["error"]["code"]) == (False, "NOT_CONNECTED")


def test_the_old_route_is_gone(cockpit) -> None:
    """It set bit 62 alone, which did nothing on a real robot (https://github.com/mmaudet/nebi/issues/10), and no request can
    tell that the page still wants the turn."""
    assert cockpit.post("/api/motion/turn_around").status_code in (404, 405)
