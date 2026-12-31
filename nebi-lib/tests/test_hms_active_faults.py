"""What an HMS snapshot (`/status/hms/active_snapshot`) does to the active faults.

The rule, and the reference it comes from, are in the docstring of `_on_status_hms_active_snapshot`. What an LZ100 sends in
`recovery_state` and `ret_code` was not recorded (https://github.com/mmaudet/nebi/issues/113): these tests pin what nebi does
with each value, on hand-built messages, and what the simulator sends.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import pytest

from nebi import CATALOG, AsyncNebiClient
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message, hms_alert
from nebi.types import RobotTelemetrySnapshot

SNAPSHOT = "/status/hms/active_snapshot"

CHARGING = 0xF0010004
BATTERY_UNDER_10 = 0xF0010006
OBSTACLE_AVOIDANCE = 0xF0080003


async def wait_until(predicate: Callable[[], object], timeout: float = 3.0, interval: float = 0.02) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


def hms_snapshot_data(
    faults: tuple[tuple[int, int], ...] = (), *, recovery_state: int | None = None, ret_code: int | None = None
) -> Any:
    """The `data` of a hand-built HMS snapshot. `faults` are (complete code, instance). A field given as None is left out of
    the message, which an `optional` field shows."""
    msg = CATALOG.get_proto_class(SNAPSHOT)()
    msg.data.count = len(faults)
    for code, instance in faults:
        msg.data.fault_codes.append(code)
        msg.data.instance_ids.append(instance)
    if recovery_state is not None:
        msg.data.recovery_state = recovery_state
    if ret_code is not None:
        msg.data.ret_code = ret_code
    return msg.data


def with_active(*codes: int) -> RobotTelemetrySnapshot:
    """A telemetry whose active faults came from events."""
    telemetry = RobotTelemetrySnapshot()
    telemetry.hms_alerts = [hms_alert(code, 0, source="event") for code in codes]
    return telemetry


def active_codes(telemetry: RobotTelemetrySnapshot) -> list[str]:
    """The codes of the active faults, in the order of `hms_alerts`."""
    return [alert.code for alert in telemetry.hms_alerts]


def decoder_log_entries(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """The (level, text) of each record that the telemetry decoders logged."""
    return [(record.levelname, record.getMessage()) for record in caplog.records if record.name == "nebi.telemetry"]


# --- what nebi does with an HMS snapshot ------------------------------------------------------------------------------


def test_a_ready_snapshot_that_succeeded_replaces_the_active_faults(caplog: pytest.LogCaptureFixture) -> None:
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    with caplog.at_level(logging.INFO, logger="nebi.telemetry"):
        apply_topic_message(
            telemetry, SNAPSHOT, hms_snapshot_data(((BATTERY_UNDER_10, 0), (OBSTACLE_AVOIDANCE, 0)), recovery_state=2, ret_code=0)
        )
    assert active_codes(telemetry) == ["0xF0010006", "0xF0080003"]
    assert decoder_log_entries(caplog) == []


def test_a_ready_snapshot_without_ret_code_counts_as_a_success(caplog: pytest.LogCaptureFixture) -> None:
    """`ret_code` is `optional` too, and a number that is missing reads as 0, the code of a success."""
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    with caplog.at_level(logging.INFO, logger="nebi.telemetry"):
        apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(((OBSTACLE_AVOIDANCE, 0),), recovery_state=2))
    assert active_codes(telemetry) == ["0xF0080003"]
    assert decoder_log_entries(caplog) == []


def test_a_ready_snapshot_with_no_fault_clears_the_active_faults() -> None:
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(recovery_state=2, ret_code=0))
    assert active_codes(telemetry) == []


@pytest.mark.parametrize("ret_code", [None, 0], ids=["no ret_code", "ret_code 0"])
def test_a_snapshot_without_recovery_state_still_replaces_the_active_faults_and_says_that_the_field_was_absent(
    caplog: pytest.LogCaptureFixture, ret_code: int | None
) -> None:
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    with caplog.at_level(logging.INFO, logger="nebi.telemetry"):
        apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(((OBSTACLE_AVOIDANCE, 0),), ret_code=ret_code))
    assert active_codes(telemetry) == ["0xF0080003"]
    [(level, text)] = decoder_log_entries(caplog)
    assert level == "INFO"
    assert "recovery_state" in text and "absent" in text


def test_a_snapshot_without_recovery_state_and_with_no_fault_still_clears_the_active_faults() -> None:
    """As before this change, until the recording shows what an LZ100 sends. Read as 0, the absence would leave a robot that never
    sets the field with no way to show a fault that was already active at connection."""
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(ret_code=0))
    assert active_codes(telemetry) == []


@pytest.mark.parametrize("listed", [(), ((OBSTACLE_AVOIDANCE, 0),)], ids=["no fault", "another fault"])
@pytest.mark.parametrize(
    ("recovery_state", "ret_code"),
    [
        (0, 0),  # invalid
        (1, 0),  # recovering
        (2, 1),  # ready, but the filter was invalid
        (2, 2),  # ready, but the capacity was exceeded
        (0, 2),
        (1, 1),
        (3, 0),  # a state outside 0 to 2: not ready either
        (2, 3),  # a code outside 0 to 2: not a success either
    ],
)
def test_a_snapshot_that_is_not_ready_or_that_failed_leaves_the_active_faults_and_warns_with_both_values(
    caplog: pytest.LogCaptureFixture, listed: tuple[tuple[int, int], ...], recovery_state: int, ret_code: int
) -> None:
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    with caplog.at_level(logging.INFO, logger="nebi.telemetry"):
        apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(listed, recovery_state=recovery_state, ret_code=ret_code))
    assert active_codes(telemetry) == ["0xF0010004", "0xF0010006"]
    [(level, text)] = decoder_log_entries(caplog)
    assert level == "WARNING"
    assert f"recovery_state {recovery_state}, ret_code {ret_code}" in text


def test_a_snapshot_that_failed_and_leaves_out_recovery_state_logs_the_absence_once_and_leaves_the_active_faults(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The absence is read as ready and logged where it is read, so the warning that follows gives the 2 that was read."""
    telemetry = with_active(CHARGING, BATTERY_UNDER_10)
    with caplog.at_level(logging.INFO, logger="nebi.telemetry"):
        apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(recovery_state=None, ret_code=1))
    assert active_codes(telemetry) == ["0xF0010004", "0xF0010006"]
    [(absence_level, absence_text), (level, text)] = decoder_log_entries(caplog)
    assert (absence_level, level) == ("INFO", "WARNING")
    assert "recovery_state" in absence_text and "absent" in absence_text
    assert "recovery_state 2, ret_code 1" in text


def test_a_snapshot_that_is_not_ready_leaves_the_faults_that_a_ready_one_then_replaces() -> None:
    telemetry = with_active(CHARGING)
    apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(((BATTERY_UNDER_10, 0),), recovery_state=1, ret_code=0))
    assert active_codes(telemetry) == ["0xF0010004"]
    apply_topic_message(telemetry, SNAPSHOT, hms_snapshot_data(((BATTERY_UNDER_10, 0),), recovery_state=2, ret_code=0))
    assert active_codes(telemetry) == ["0xF0010006"]


# --- the simulator ----------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_snapshot_that_the_simulator_sends_is_ready_and_a_success() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            snapshots: list[tuple[bool, int, int]] = []  # (recovery_state is set, its value, ret_code) of each HMS snapshot
            robot.bus.subscribe_topic(
                SNAPSHOT,
                lambda _topic, msg, _seq: snapshots.append(
                    (msg.data.HasField("recovery_state"), msg.data.recovery_state, msg.data.ret_code)
                ),
            )
            sim.inject_hms_fault("0xF0080003", 0)
            assert await wait_until(lambda: active_codes(robot.telemetry) == ["0xF0080003"])

            await robot.system.query_active_faults()

            assert snapshots and set(snapshots) == {(True, 2, 0)}
            assert active_codes(robot.telemetry) == ["0xF0080003"]
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_query_active_faults_returns_the_ret_code_of_a_snapshot_that_is_not_ready_and_the_faults_stay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            sim.inject_hms_fault("0xF0080003", 0)
            assert await wait_until(lambda: active_codes(robot.telemetry) == ["0xF0080003"])

            def answer(seq_num: int | None = None, request_id: int = 0) -> None:  # the robot, from now on
                sim.bus.publish(SNAPSHOT, seq_num=seq_num, request_id=request_id, count=0, recovery_state=1, ret_code=2)

            monkeypatch.setattr(sim, "publish_hms_snapshot", answer)
            assert await robot.system.query_active_faults() == {"count": 0, "fault_codes": [], "instance_ids": [], "ret_code": 2}
            assert active_codes(robot.telemetry) == ["0xF0080003"]
    finally:
        await sim.stop()
