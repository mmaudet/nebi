"""`POST /api/motion/speed_gear` refuses Soft and Sport, `/dock` and `/undock` always refuse, and so does `/mission` for the Pet
mission with sub-mode 1 or 2: a 501, and nothing is sent.

nebi-lib writes the reasons once (`SPEED_GEAR_REFUSAL_REASON` and `DOCK_REFUSAL_REASON`, which tests of nebi-lib pin). They name
Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`), which names the two bits of the gear
`nav_flag` and lists no sub-mode 1 for the Pet mission. Nobody has checked any of it on an LZ100
(https://github.com/mmaudet/nebi/issues/10; the refusals are https://github.com/mmaudet/nebi/issues/122). These tests ask for the
status, the code and the name of the reference, and for what the simulator receives. The API's `roll_mode` is not part of this:
it stays, and the page is what stops sending it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi.simulator import MockNebiRobot
from nebi_cockpit.app import create_app

STANDARD_OF_THE_SIMULATOR = 2  # the simulator counts Soft 1, Standard 2, Sport 3


class Cockpit:
    """A client of the cockpit on the simulator, and the commands (`/cmd/...`) that the simulator received."""

    def __init__(self, client: TestClient, simulator: MockNebiRobot, received: list[str]) -> None:
        self.client = client
        self.simulator = simulator
        self.received = received


@pytest.fixture()
def cockpit(monkeypatch: pytest.MonkeyPatch) -> Iterator[Cockpit]:
    received: list[str] = []
    dispatch = sim_robot.dispatch_app_topic

    def recording(robot: Any, topic: str, msg: Any, seq: int) -> None:
        if topic.startswith("/cmd/"):
            received.append(topic)
        dispatch(robot, topic, msg, seq)

    monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        yield Cockpit(client, app.state.manager.simulator, received)


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


@pytest.mark.parametrize(("gear", "name"), [(1, "soft"), (3, "sport")])
def test_soft_and_sport_answer_501_with_the_reason_and_the_gear_does_not_change(cockpit, gear, name) -> None:
    response = cockpit.client.post("/api/motion/speed_gear", json={"gear": gear})

    assert response.status_code == 501, response.text
    body = response.json()
    assert body["ok"] is False
    error = body["error"]
    assert (error["code"], error["recoverable"], error["details"]) == ("SPEED_GEAR_UNSUPPORTED", False, {"gear": name})
    assert "nav_flag" in body["detail"] and "Mondo's reference" in body["detail"]
    assert "nebi gear standard" in error["hint"]
    time.sleep(0.4)  # the stream of the page would have carried a gear that was accepted
    assert cockpit.simulator.speed_gear == STANDARD_OF_THE_SIMULATOR
    assert cockpit.client.get("/api/status").json()["telemetry"]["sport_mode"] == STANDARD_OF_THE_SIMULATOR


def test_standard_goes_through_and_the_simulator_gets_it(cockpit) -> None:
    response = cockpit.client.post("/api/motion/speed_gear", json={"gear": 2})

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    wait_until(lambda: cockpit.simulator.speed_gear == STANDARD_OF_THE_SIMULATOR)


def test_a_gear_outside_1_to_3_is_still_a_422_that_names_its_field(cockpit) -> None:
    """As `test_server_bad_values.py` asks: the refusal of Soft and Sport is not a range."""
    for gear in (0, 4):
        response = cockpit.client.post("/api/motion/speed_gear", json={"gear": gear})
        assert response.status_code == 422, response.text
        assert [entry["loc"] for entry in response.json()["detail"]] == [["body", "gear"]]


# Every route that asks for a dock or an undock, with its body: the route of the dock and of the undock, and the route that
# sends any mission, with the Pet mission and the sub-mode 1 or 2 that the dock and the undock would send.
DOCKING_ROUTES = [
    pytest.param("/api/motion/dock", None, "dock", 1, id="dock"),
    pytest.param("/api/motion/undock", None, "undock", 2, id="undock"),
    pytest.param("/api/motion/mission", {"mission_id": 3, "sub_mode": 1}, "dock", 1, id="mission-pet-1"),
    pytest.param("/api/motion/mission", {"mission_id": 3, "sub_mode": 2}, "undock", 2, id="mission-pet-2"),
]


@pytest.mark.parametrize(("route", "body", "request_name", "sub_mode"), DOCKING_ROUTES)
def test_dock_and_undock_answer_501_with_the_reason_and_send_no_mission_request(
    cockpit, route, body, request_name, sub_mode
) -> None:
    mission = (cockpit.simulator.mission_id, cockpit.simulator.sub_mode)

    response = cockpit.client.post(route, json=body)

    assert response.status_code == 501, response.text
    answer = response.json()
    assert answer["ok"] is False
    error = answer["error"]
    assert (error["code"], error["recoverable"], error["details"]) == (
        "DOCK_UNSUPPORTED",
        False,
        {"request": request_name, "mission_id": 3, "sub_mode": sub_mode},
    )
    assert "Mondo's reference" in answer["detail"] and "no sub-mode 1" in answer["detail"]
    assert "charging cable" in error["hint"]
    time.sleep(0.4)
    assert "/cmd/mission/request" not in cockpit.received
    assert (cockpit.simulator.mission_id, cockpit.simulator.sub_mode) == mission


@pytest.mark.parametrize(("route", "body", "request_name", "sub_mode"), DOCKING_ROUTES)
def test_a_stop_that_holds_does_not_turn_the_501_of_a_dock_into_a_409(cockpit, route, body, request_name, sub_mode) -> None:
    """Resume would not make the request go out, so the refusal of the dock is the answer, and the stop goes on."""
    assert cockpit.client.post("/api/motion/estop").json()["is_paused"] is True

    response = cockpit.client.post(route, json=body)

    assert response.status_code == 501, response.text
    assert response.json()["error"]["code"] == "DOCK_UNSUPPORTED"
    assert cockpit.simulator.paused
    assert "/cmd/mission/request" not in cockpit.received


def test_the_mission_route_still_sends_the_companion_mode(cockpit) -> None:
    """Pet with sub-mode 0 goes out: the route refuses the Pet sub-modes 1 and 2, and only those (see `DOCKING_ROUTES`)."""
    response = cockpit.client.post("/api/motion/mission", json={"mission_id": 3, "sub_mode": 0})

    assert response.status_code == 200, response.text
    assert "/cmd/mission/request" in cockpit.received
    wait_until(lambda: (cockpit.simulator.mission_id, cockpit.simulator.sub_mode) == (3, 0))


def test_the_api_still_sets_bit_61_when_a_client_of_the_control_socket_asks_for_it(cockpit) -> None:
    """The page no longer does (its Roll tilt switch is off), and the socket keeps `roll_mode`, as the ticket asks."""
    with cockpit.client.websocket_connect("/ws/control") as ws:
        ws.send_json({"type": "joystick", "roll_mode": True, "ly": 0.0})
        wait_until(lambda: cockpit.simulator.joystick.roll_mode is True)
        ws.send_json({"type": "joystick", "roll_mode": False, "ly": 0.0})
        wait_until(lambda: cockpit.simulator.joystick.roll_mode is False)


def test_the_routes_say_in_their_descriptions_and_responses_what_they_refuse_and_that_it_was_not_checked(cockpit) -> None:
    paths = cockpit.client.get("/openapi.json").json()["paths"]

    gear = paths["/api/motion/speed_gear"]["post"]
    assert "nav_flag" in gear["description"] and "Mondo's reference" in gear["description"]
    assert "nobody has checked" in gear["description"]
    assert "`SPEED_GEAR_UNSUPPORTED`" in gear["responses"]["501"]["description"]
    for route in ("/api/motion/dock", "/api/motion/undock"):
        dock = paths[route]["post"]
        assert dock["description"].startswith("Always refused, and nothing is sent. A dock would send the Pet mission")
        assert "Nobody has checked" in dock["description"]
        assert "`DOCK_UNSUPPORTED`" in dock["responses"]["501"]["description"]
        assert "409" not in dock["responses"]  # the refusal comes before the check of the stop
    mission = paths["/api/motion/mission"]["post"]
    assert "Pet mission with sub-mode 1 or 2" in mission["description"] and "`DOCK_UNSUPPORTED`" in mission["description"]
    assert "`DOCK_UNSUPPORTED`" in mission["responses"]["501"]["description"]
    assert "`ROBOT_PAUSED`" in mission["responses"]["409"]["description"]  # the other missions still wait for Resume
