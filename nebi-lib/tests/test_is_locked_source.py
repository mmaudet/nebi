"""`is_locked` of the telemetry comes from the scheduler status alone (https://github.com/mmaudet/nebi/issues/114).

Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK) lists `is_locked` in `/status/scheduler/status` and not
in `/status/function/status`, and what an LZ100 sends in the second one was not recorded. The function status's `is_locked`
goes to `function_status_is_locked`, which nothing reads. Everything here is hand-built messages, or the simulator, and nothing
is sent to a robot.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient
from nebi.catalog.registry import CATALOG
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message
from nebi.types import RobotTelemetrySnapshot

SCHEDULER_STATUS = "/status/scheduler/status"
FUNCTION_STATUS = "/status/function/status"


def message_data(topic: str, **fields: int) -> Any:
    """The `data` of a message of the schema with only the given fields set, as a robot that sends only those would send it."""
    cls = CATALOG.get_proto_class(topic)
    assert cls is not None
    message = cls()
    message.data.SetInParent()
    for name, value in fields.items():
        setattr(message.data, name, value)
    return message.data


def apply(telemetry: RobotTelemetrySnapshot, topic: str, **fields: int) -> None:
    apply_topic_message(telemetry, topic, message_data(topic, **fields))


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


def test_a_function_status_that_says_locked_leaves_the_standing_that_the_scheduler_status_said() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply(telemetry, SCHEDULER_STATUS, current_mode=1, is_locked=0)
    assert telemetry.is_locked is False
    assert telemetry.function_status_is_locked is None, "no function status has arrived"

    apply(telemetry, FUNCTION_STATUS, is_locked=1)

    assert telemetry.is_locked is False
    assert telemetry.function_status_is_locked is True


def test_a_function_status_that_arrives_first_does_not_lock_the_robot_either() -> None:
    telemetry = RobotTelemetrySnapshot()

    apply(telemetry, FUNCTION_STATUS, is_locked=1)

    assert telemetry.is_locked is False, "the default, as before any status"
    assert telemetry.function_status_is_locked is True


def test_a_function_status_that_says_standing_does_not_release_a_locked_robot() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply(telemetry, SCHEDULER_STATUS, current_mode=1, is_locked=1)
    assert telemetry.is_locked is True

    apply(telemetry, FUNCTION_STATUS, is_locked=0)

    assert telemetry.is_locked is True
    assert telemetry.function_status_is_locked is False, "a reading of 0 is not an empty field"


def test_the_scheduler_status_sets_is_locked_in_both_directions_and_leaves_the_function_status_field_alone() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply(telemetry, FUNCTION_STATUS, is_locked=0)

    apply(telemetry, SCHEDULER_STATUS, current_mode=1, is_locked=1)
    assert telemetry.is_locked is True
    assert telemetry.function_status_is_locked is False

    apply(telemetry, SCHEDULER_STATUS, current_mode=1, is_locked=0)
    assert telemetry.is_locked is False
    assert telemetry.function_status_is_locked is False


def test_a_scheduler_status_without_is_locked_still_reads_as_standing() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply(telemetry, SCHEDULER_STATUS, current_mode=1, is_locked=1)
    assert telemetry.is_locked is True

    apply(telemetry, SCHEDULER_STATUS, current_mode=1)

    assert telemetry.is_locked is False


def test_the_function_status_field_is_empty_until_a_status_carries_it_and_follows_the_latest_one() -> None:
    telemetry = RobotTelemetrySnapshot()
    assert telemetry.function_status_is_locked is None, "nothing was reported yet"

    apply(telemetry, FUNCTION_STATUS, ctrl_mode=2)  # a function status that leaves is_locked out
    assert telemetry.function_status_is_locked is None

    apply(telemetry, FUNCTION_STATUS, is_locked=1)
    assert telemetry.function_status_is_locked is True
    apply(telemetry, FUNCTION_STATUS, is_locked=0)
    assert telemetry.function_status_is_locked is False

    apply(telemetry, FUNCTION_STATUS, ctrl_mode=2)  # the telemetry says what the latest status says
    assert telemetry.function_status_is_locked is None


def test_the_field_is_in_the_whole_telemetry_that_nebi_state_full_shows() -> None:
    telemetry = RobotTelemetrySnapshot()
    assert telemetry.to_dict()["function_status_is_locked"] is None

    apply(telemetry, FUNCTION_STATUS, is_locked=1)

    shown = telemetry.to_dict()
    assert shown["function_status_is_locked"] is True
    assert shown["is_locked"] is False


@pytest.mark.asyncio
async def test_a_session_that_ends_forgets_what_the_function_status_said(sim: MockNebiRobot) -> None:
    """The simulator sends no function status, so the test sends one on its bus, as a robot would."""
    robot = AsyncNebiClient(**sim.client_kwargs())
    await robot.connect()
    try:
        sim.bus.publish(FUNCTION_STATUS, is_locked=1)
        await wait_until(lambda: robot.telemetry.function_status_is_locked is True)
    finally:
        await robot.close()

    assert robot.telemetry.function_status_is_locked is None
