"""Probe: select a target by position, hold Spotlight for a few seconds, and come back to Manual with no target.

It checks on a real robot what https://github.com/mmaudet/nebi/issues/10 recorded on an LZ100 (firmware V26.11.19.01), and
what Mondo Robotics' protocol reference documents (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`):

- a selection by position starts tracking within 0.5 s;
- Spotlight (camera sub-mode 1, nine zero bytes of `mode_params`), sent after a selection, is acknowledged with sub-mode 1
  and the telemetry reports it for as long as it lasts;
- Manual followed by the documented cancel leaves the robot in Manual with no target.

Needs the robot connected, folded or standing still, and a person in view of its camera (2 to 3 m). The probe sends no
joystick frame, so it cannot drive; the camera does turn to keep the person framed. The robot is always put back in Manual
with no target, also when a check fails. It skips, with the reason, when the robot is not in a state to be probed.
"""

from __future__ import annotations

import asyncio
import logging
import statistics
import time
from collections.abc import Callable

import pytest

from nebi.client import AsyncNebiClient
from nebi.types import NO_TARGET_ID, CameraSubMode, RobotPostureState

logger = logging.getLogger(__name__)

SAMPLE_S = 0.25
SPOTLIGHT_HOLD_S = 4.0
TRACKING_WITHIN_S = 2.0  # the robot takes 0.5 s (see the docstring); the rest is room for the link
TELEMETRY_WITHIN_S = 2.0  # the telemetry follows the acknowledgement, it does not come with it
STILL_MEAN_MPS = 0.25  # standing still, velocity_mps swings between -0.14 and 0.14 m/s, once 0.27 (see the docstring)


async def _until(predicate: Callable[[], object], timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(SAMPLE_S / 5)
    return bool(predicate())


async def _skip_unless_folded_or_standing_still(robot: AsyncNebiClient) -> None:
    if not await _until(lambda: time.monotonic() - robot.telemetry.robot_state_ts < 1.0, 5.0):
        pytest.skip("no fresh posture report from the robot")
    state = robot.telemetry.robot_state
    if state == int(RobotPostureState.FOLDED):
        return
    if state != int(RobotPostureState.BALANCING):
        pytest.skip(f"the robot is {robot.telemetry.posture_name}: it must be folded, or standing still")
    speeds: list[float] = []
    end = time.monotonic() + 1.5  # averaged: the balancing alone makes the speed swing
    while time.monotonic() < end:
        speeds.append(abs(robot.telemetry.velocity_mps))
        await asyncio.sleep(SAMPLE_S / 2)
    if statistics.fmean(speeds) > STILL_MEAN_MPS:
        pytest.skip(f"the robot is moving (mean speed {statistics.fmean(speeds):.2f} m/s): it must stand still")


async def _return_to_manual_without_target(robot: AsyncNebiClient) -> list[str]:
    """Manual, then the documented cancel. Every step is tried; what failed is returned, never raised."""
    failures: list[str] = []
    for step, action in (("manual", robot.motion.start_manual_camera_mode), ("cancel", robot.tracking.unlock_target)):
        try:
            await action()
        except Exception as exc:
            logger.error("probe cleanup, %s: %s", step, exc)
            failures.append(f"{step}: {exc}")
    return failures


async def test_select_by_position_then_spotlight_then_manual(robot: AsyncNebiClient) -> None:
    assert robot.connected
    await _skip_unless_folded_or_standing_still(robot)
    if not await _until(lambda: bool(robot.telemetry.targets), 10.0):
        pytest.skip("nobody in view of the camera: stand 2 to 3 m in front of the robot")
    target = robot.telemetry.targets[0]

    try:
        await robot.tracking.lock_target(target.target_id)  # by the position of its box
        assert await _until(lambda: robot.telemetry.tracking_active, TRACKING_WITHIN_S), (
            f"no tracking {TRACKING_WITHIN_S} s after selecting target {target.target_id} by position"
        )
        assert robot.telemetry.locked_target_id != NO_TARGET_ID

        ack = await robot.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT)
        assert ack["current_sub_mode"] == int(CameraSubMode.SPOTLIGHT)
        assert await _until(lambda: robot.telemetry.sub_mode == int(CameraSubMode.SPOTLIGHT), TELEMETRY_WITHIN_S), (
            f"the acknowledgement said Spotlight, but {TELEMETRY_WITHIN_S} s later the telemetry reports "
            f"{robot.telemetry.sub_mode_name}"
        )
        started = time.monotonic()
        while (held := time.monotonic() - started) < SPOTLIGHT_HOLD_S:
            tel = robot.telemetry
            assert tel.sub_mode == int(CameraSubMode.SPOTLIGHT), (
                f"Spotlight lost after {held:.1f} s: the telemetry reports {tel.sub_mode_name} "
                "(this probe sends no joystick frame)"
            )
            assert tel.tracking_active, f"tracking lost after {held:.1f} s"
            await asyncio.sleep(SAMPLE_S)
    finally:
        failures = await _return_to_manual_without_target(robot)

    assert not failures, failures
    assert await _until(lambda: robot.telemetry.sub_mode == int(CameraSubMode.MANUAL), TELEMETRY_WITHIN_S), (
        robot.telemetry.sub_mode_name
    )
    assert await _until(lambda: not robot.telemetry.tracking_active, TELEMETRY_WITHIN_S)
    assert robot.telemetry.locked_target_id == NO_TARGET_ID
