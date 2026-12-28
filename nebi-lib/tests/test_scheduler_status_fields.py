"""The telemetry keeps `ego_active` and `obstacle_avoidance_flags` of `/status/scheduler/status`.

Both are fields of the schema (8 and 9) that nothing read before https://github.com/mmaudet/nebi/issues/102. The robot is the
simulator: it reports `ego_active` 1 while it is in the ego interaction (camera sub-mode 6) and 0 otherwise, which is its own
choice, since an LZ100 read 1 in Camera Manual (https://github.com/mmaudet/nebi/issues/10). Nothing here is sent to a robot.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient
from nebi.catalog.registry import CATALOG
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message
from nebi.types import RobotTelemetrySnapshot

SCHEDULER_STATUS = "/status/scheduler/status"


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


@pytest_asyncio.fixture()
async def sim() -> AsyncIterator[MockNebiRobot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        yield sim
    finally:
        await sim.stop()


@pytest_asyncio.fixture()
async def robot(sim: MockNebiRobot) -> AsyncIterator[AsyncNebiClient]:
    async with AsyncNebiClient(**sim.client_kwargs()) as robot:
        yield robot


@pytest.mark.asyncio
async def test_the_telemetry_follows_ego_active_of_the_scheduler_status(sim, robot) -> None:
    await wait_until(lambda: robot.telemetry.ego_active is False)

    assert (await robot.motion.start_ego_mode())["entered"] is True
    await wait_until(lambda: robot.telemetry.ego_active is True)

    await robot.motion.start_manual_camera_mode()
    await wait_until(lambda: robot.telemetry.ego_active is False)


def scheduler_status():
    """An empty scheduler status of the schema, as a robot that sends only the fields that it sets would send it."""
    cls = CATALOG.get_proto_class(SCHEDULER_STATUS)
    assert cls is not None
    message = cls()
    message.data.current_mode = 1
    return message


def test_a_status_without_ego_active_does_not_say_that_the_robot_is_not_in_ego_mode() -> None:
    telemetry = RobotTelemetrySnapshot()
    assert telemetry.ego_active is None, "nothing was reported yet"
    message = scheduler_status()
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.ego_active is None

    message.data.ego_active = 0
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.ego_active is False
    message.data.ego_active = 1
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.ego_active is True

    message.data.ClearField("ego_active")  # the telemetry says what the latest status says, as it does for the pause
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.ego_active is None


@pytest.mark.asyncio
async def test_the_telemetry_keeps_the_obstacle_avoidance_flags_as_the_number_the_robot_sends(sim, robot) -> None:
    await wait_until(lambda: robot.telemetry.obstacle_avoidance_flags == 0)  # the simulator sets no flag

    sim.obstacle_avoidance_flags = 0b1011  # what the robot would send: nebi keeps the number, and decodes none of its bits
    await wait_until(lambda: robot.telemetry.obstacle_avoidance_flags == 0b1011)

    sim.obstacle_avoidance_flags = 0
    await wait_until(lambda: robot.telemetry.obstacle_avoidance_flags == 0)


def test_a_status_without_the_obstacle_avoidance_flags_leaves_them_unknown_and_zero_is_a_reading() -> None:
    telemetry = RobotTelemetrySnapshot()
    assert telemetry.obstacle_avoidance_flags is None, "nothing was reported yet"
    message = scheduler_status()
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.obstacle_avoidance_flags is None

    message.data.obstacle_avoidance_flags = 0
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.obstacle_avoidance_flags == 0 and telemetry.obstacle_avoidance_flags is not None

    message.data.ClearField("obstacle_avoidance_flags")
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.obstacle_avoidance_flags is None


@pytest.mark.parametrize("sent", [0b0001, 0b0101, 0b1111, 0b1111_0011, 0xFF])
def test_the_obstacle_avoidance_flags_are_the_number_the_robot_sends_whole(sent: int) -> None:
    telemetry = RobotTelemetrySnapshot()
    message = scheduler_status()
    message.data.obstacle_avoidance_flags = sent
    apply_topic_message(telemetry, SCHEDULER_STATUS, message.data)
    assert telemetry.obstacle_avoidance_flags == sent


@pytest.mark.asyncio
async def test_a_session_that_ends_leaves_both_fields_unknown_like_the_pause(sim) -> None:
    """What the last status said is not what the robot does now: until the next session's first status, nothing is reported."""
    robot = AsyncNebiClient(**sim.client_kwargs())
    await robot.connect()
    try:
        assert (await robot.motion.start_ego_mode())["entered"] is True
        sim.obstacle_avoidance_flags = 0b0101
        await wait_until(
            lambda: robot.telemetry.ego_active is True
            and robot.telemetry.obstacle_avoidance_flags == 0b0101
            and robot.telemetry.is_paused is False
        )
    finally:
        await robot.close()

    assert robot.telemetry.is_paused is None
    assert robot.telemetry.ego_active is None
    assert robot.telemetry.obstacle_avoidance_flags is None
