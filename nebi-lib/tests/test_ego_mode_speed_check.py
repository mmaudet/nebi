"""The speed check before Pet mode: a standing robot swings, so the mean of its last second says whether it moves.

A standing LZ100 at rest reports up to 0.20 m/s either way, about ten times a second, while the signed mean over a second stays
below 0.09 (https://github.com/mmaudet/nebi/issues/10, firmware V26.11.19.01). The simulator does not swing: these tests send the
reports of a robot that does, and its seconds pass on a clock of their own.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from nebi.domains import motion
from nebi.domains.motion import MotionController
from nebi.types import RobotPostureState, RobotTelemetrySnapshot

REPORTS_PER_S = 10
SWING_PERIOD_S = 0.5  # two whole swings in the second that the check averages over


def swing(t: float) -> float:
    """The speed of a robot that balances in place: up to 0.20 m/s either way, and a mean of 0 over a second."""
    return 0.20 * math.cos(2 * math.pi * t / SWING_PERIOD_S)


class StandingRobot:
    """What the controller sees of a standing robot: its status reports, and an acknowledgement for every request. What the robot
    does with the request is not under test, only the check before it."""

    is_open = False

    def __init__(self) -> None:
        self.now = 1000.0
        self.telemetry = RobotTelemetrySnapshot()
        self.listeners: dict[str, Callable[[str, Any, int], None]] = {}

    def subscribe_topic(self, topic: str, callback: Callable[[str, Any, int], None]) -> Callable[[], None]:
        self.listeners[topic] = callback
        return lambda: None

    async def request(self, _topic: str, _ack: str, *, timeout: float, **fields: Any) -> Any:
        ack = {"result_code": 0, "current_mission_id": fields["mission_id"], "current_sub_mode": fields["sub_mode"]}
        return SimpleNamespace(data=SimpleNamespace(HasField=lambda _name: False, **ack))

    def moves(self, speed: Callable[[float], float], seconds: float = 2.0) -> None:
        """Time passes, and the robot reports its speed `speed(t)`, with `t` in seconds, in whole cm/s."""
        for n in range(1, round(seconds * REPORTS_PER_S) + 1):
            self.now += 1 / REPORTS_PER_S
            cm_per_s = round(100 * speed(n / REPORTS_PER_S))
            tel = self.telemetry
            tel.robot_state, tel.posture_name = int(RobotPostureState.BALANCING), "BALANCING"
            tel.robot_state_ts, tel.velocity_mps = self.now, cm_per_s / 100
            self.listeners["/status/robot/status"](
                "/status/robot/status", SimpleNamespace(data=SimpleNamespace(velocity=cm_per_s)), n
            )


@pytest.fixture()
def robot(monkeypatch) -> StandingRobot:
    robot = StandingRobot()
    monkeypatch.setattr(motion, "time", SimpleNamespace(monotonic=lambda: robot.now))
    return robot


async def _warnings(controller: MotionController) -> list[str]:
    return (await controller.start_ego_mode(confirm_timeout=0))["warnings"]


@pytest.mark.parametrize(
    "speed",
    [
        pytest.param(swing, id="swinging in place, at the top of a swing"),
        pytest.param(lambda t: 0.08 + swing(t), id="creeping below a tenth of a metre a second"),
        pytest.param(lambda t: 0.5 if t <= 1.0 else 0.0, id="standing still for a second"),
    ],
)
async def test_a_robot_at_rest_gets_no_warning(robot, speed) -> None:
    controller = MotionController(robot, get_telemetry=lambda: robot.telemetry)
    robot.moves(speed, seconds=2.1)
    assert await _warnings(controller) == []


@pytest.mark.parametrize(
    "speed",
    [
        pytest.param(lambda _t: 0.12, id="just above a tenth of a metre a second"),
        pytest.param(lambda _t: -0.30, id="backing up"),
        pytest.param(lambda t: 0.15 - swing(t), id="driving, at the bottom of a swing"),
    ],
)
async def test_a_robot_that_really_moves_gets_the_warning(robot, speed) -> None:
    controller = MotionController(robot, get_telemetry=lambda: robot.telemetry)
    robot.moves(speed)
    warnings = await _warnings(controller)
    assert len(warnings) == 1 and "moving" in warnings[0]


async def test_a_robot_that_stopped_reporting_is_not_said_to_move(robot) -> None:
    controller = MotionController(robot, get_telemetry=lambda: robot.telemetry)
    robot.moves(lambda _t: 0.30)
    robot.now += 1.2  # its posture is still recent enough, the speeds of the last second are not there
    assert await _warnings(controller) == []
    robot.now += 1.0
    warnings = await _warnings(controller)
    assert len(warnings) == 1 and "No recent posture report" in warnings[0]
