"""While the emergency stop holds, what moves the robot is refused with a 409 `ROBOT_PAUSED`, and nothing is sent to the robot.

On a real LZ100 (2026-12-21, https://github.com/mmaudet/nebi/issues/93, recorded in
https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329), Stand up alone stood a folded robot up while its pause was
on, and the pause ended with it, though nobody had clicked Resume. nebi-lib refuses the requests (its own tests ask for each of
them), so the routes here only have to say it, and the sticks of `/ws/control` have to be dropped without ending the socket.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi.simulator import MockNebiRobot
from nebi.types import JoystickState, RobotPostureState, StuntDirection
from nebi_cockpit.app import create_app

# What the robot is sent to make it do something by itself, as opposed to the sticks and the stand bit of the joystick word.
COMMANDS = (
    "/cmd/mission/request",
    "/cmd/game/control_req",
    "/cmd/game/player_input",
    "/cmd/camera/relative_trajectory_replay",
    "/cmd/real_rl/control_request",
)


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


class Seen:
    """What the simulator receives: its joystick frames, and the commands of `COMMANDS`."""

    def __init__(self, sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch) -> None:
        self.frames: list[JoystickState] = []
        self.commands: list[str] = []
        take = sim.apply_joystick_state

        def watched(state: JoystickState, **kwargs: Any) -> None:
            take(state, **kwargs)
            self.frames.append(state)

        sim.apply_joystick_state = watched
        dispatch = sim_robot.dispatch_app_topic

        def recording(robot: MockNebiRobot, topic: str, msg: Any, seq: int) -> None:
            if topic in COMMANDS:
                self.commands.append(topic)
            dispatch(robot, topic, msg, seq)

        monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)

    def forget(self) -> None:
        self.frames.clear()
        self.commands.clear()


@pytest.fixture()
def cockpit() -> Iterator[TestClient]:
    with TestClient(create_app(start_simulator=True)) as client:
        wait_until(lambda: client.get("/api/status").json()["telemetry"]["posture_name"] == "BALANCING")
        yield client


@pytest.fixture()
def sim(cockpit: TestClient) -> MockNebiRobot:
    simulator: MockNebiRobot = cockpit.app.state.manager.simulator
    return simulator


@pytest.fixture()
def seen(sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch) -> Seen:
    return Seen(sim, monkeypatch)


def stop_a_folded_robot(cockpit: TestClient, sim: MockNebiRobot, seen: Seen) -> JoystickState:
    """Fold the robot and stop it, as somebody finds it. Returns the last frame it got, and forgets what it got until then."""
    assert cockpit.post("/api/motion/sit").status_code == 200
    wait_until(lambda: sim.posture_state == RobotPostureState.FOLDED)
    assert cockpit.post("/api/motion/estop").json()["is_paused"] is True
    wait_until(lambda: seen.frames)
    last = seen.frames[-1]
    seen.forget()
    return last


MOVES = {
    "stand up": ("/api/motion/stand", None),
    "fold": ("/api/motion/sit", None),
    "jump": ("/api/motion/jump", {"confirm": True}),
    "flip": ("/api/motion/flip", {"confirm": True, "direction": 2}),
    "a mission": ("/api/motion/mission", {"mission_id": 3, "sub_mode": 0}),
    "docking": ("/api/motion/dock", None),
    "undocking": ("/api/motion/undock", None),
    "ego mode": ("/api/motion/ego", None),
    "Spotlight": ("/api/tracking/follow_mode", {"sub_mode": 1}),
    "a game": ("/api/games/start", {"game_type": 1}),
    "a game that was paused": ("/api/games/action", {"action": "resume"}),
    "a game again": ("/api/games/action", {"action": "restart"}),
    "a player's input": ("/api/games/input", {"pitch_deg": 5.0}),
    "a replay of a camera trajectory": ("/api/camera/trajectories/play", {"trajectory_id": "t1"}),
}


def test_what_moves_a_stopped_robot_is_refused_with_a_409_and_sends_nothing(cockpit, sim, seen) -> None:
    before = stop_a_folded_robot(cockpit, sim, seen)

    for name, (route, body) in MOVES.items():
        response = cockpit.post(route, json=body)
        answer = response.json()
        assert response.status_code == 409, (name, response.status_code, answer)
        assert answer["ok"] is False and answer["error"]["code"] == "ROBOT_PAUSED", (name, answer)
        assert "Resume" in answer["error"]["hint"], (name, answer)
    time.sleep(0.3)  # the frames that follow would carry what was asked, if it had been accepted

    assert seen.frames, "the robot gets no frame any more"
    for frame in seen.frames:
        assert (frame.lx, frame.ly, frame.rx, frame.ry, frame.roll) == (0.0,) * 5
        assert not frame.jump_trigger and frame.stunt == StuntDirection.NONE
        assert frame.stand_up_fold == before.stand_up_fold, "the stand bit changed"
        assert frame.height == pytest.approx(before.height)
    assert seen.commands == []
    assert sim.paused and sim.posture_state == RobotPostureState.FOLDED
    assert cockpit.get("/api/status").json()["telemetry"]["is_paused"] is True

    assert cockpit.post("/api/motion/resume").json()["is_paused"] is False
    assert cockpit.post("/api/motion/stand").status_code == 200
    wait_until(lambda: sim.posture_state == RobotPostureState.BALANCING)


def test_what_ends_a_movement_goes_through_while_the_stop_holds(cockpit, sim, seen) -> None:
    stop_a_folded_robot(cockpit, sim, seen)

    assert cockpit.post("/api/motion/estop").json()["is_paused"] is True
    assert cockpit.post("/api/motion/mission", json={"mission_id": 1, "sub_mode": 0}).status_code == 200  # Camera Manual
    assert cockpit.post("/api/tracking/follow_mode", json={"sub_mode": 0}).status_code == 200  # leaving Spotlight
    assert cockpit.post("/api/camera/trajectories/stop").status_code == 200
    assert sim.paused

    assert cockpit.post("/api/motion/resume").json()["is_paused"] is False


def test_the_sticks_that_the_stop_refuses_are_dropped_and_the_socket_goes_on(cockpit, sim, seen) -> None:
    assert cockpit.post("/api/motion/estop").json()["is_paused"] is True
    where = (sim.pos_x, sim.pos_y)
    with cockpit.websocket_connect("/ws/control") as ws:
        for _ in range(40):  # a page that holds a stick says so about 20 times a second
            ws.send_json({"type": "joystick", "ly": 1.0, "rx": 0.5, "height": 1.0})
            ws.send_json({"type": "game_input", "pitch_deg": 10.0})
        time.sleep(0.3)  # the server has taken all of them
        assert cockpit.get("/api/status").json()["control"]["clients"] == 1, "the socket ended"
        messages = [ws.receive_json() for _ in range(20)]
        assert {message["type"] for message in messages} == {"status"}, "the page was answered about the sticks"
        assert all(message["telemetry"]["is_paused"] is True for message in messages)
        assert (sim.pos_x, sim.pos_y) == where
        assert all((f.lx, f.ly, f.rx, f.ry) == (0.0,) * 4 for f in seen.frames)

        ws.send_json({"type": "joystick", "ly": 0.0, "height": 1.0})  # whoever lets go is heard
        assert cockpit.post("/api/motion/resume").json()["is_paused"] is False
        ws.send_json({"type": "joystick", "ly": 0.5})
        wait_until(lambda: abs(sim.vx_mps) > 0.1)  # the same socket drives the robot once it is resumed
        ws.send_json({"type": "joystick", "ly": 0.0})


def test_a_half_turn_that_the_stop_refuses_is_answered_with_the_error_and_names_resume(cockpit) -> None:
    assert cockpit.post("/api/motion/estop").json()["is_paused"] is True
    with cockpit.websocket_connect("/ws/control") as ws:
        ws.send_json({"type": "turn", "action": "start"})
        deadline = time.monotonic() + 8.0
        while (message := ws.receive_json())["type"] != "turn":
            assert time.monotonic() < deadline, "no answer to the turn"
    assert message["ok"] is False and message["error"]["code"] == "ROBOT_PAUSED"
    assert "Resume" in message["error"]["hint"]
