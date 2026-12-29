"""What hands do to the simulated robot: `tilt`, `shake`, `push` and `put_down` change what its status reports say, and
nothing else.

The numbers are worked out by hand. The robot stands level and still, so its own pitch, roll and speed are 0. A push at 1.0 m/s
makes it lean by -4.5 degrees (its own lean is -4.5 degrees for each m/s), and a tilt adds to the lean and the roll that it keeps.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import NamedTuple

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient
from nebi.simulator import MockNebiRobot

STATUS = "/status/robot/status"


class Report(NamedTuple):
    pitch_deg: float
    roll_deg: float
    speed_mps: float


class Robot:
    """The simulator, a client on it, and the status reports that the client has seen."""

    def __init__(self, sim: MockNebiRobot, client: AsyncNebiClient) -> None:
        self.sim = sim
        self.client = client
        self.reports: list[Report] = []
        self._last_stamp = 0.0
        client.add_telemetry_listener(self._on_telemetry)

    def _on_telemetry(self, tel) -> None:
        stamp = tel.topic_ts.get(STATUS, 0.0)
        if stamp != self._last_stamp:  # every topic wakes this listener, a report is a new stamp of the status
            self._last_stamp = stamp
            self.reports.append(Report(tel.pitch_deg, tel.roll_deg, tel.velocity_mps))

    async def until(self, predicate: Callable[[Report], bool], timeout: float = 4.0) -> Report:
        """The first report from now on that `predicate` accepts."""
        seen = len(self.reports)
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            for report in self.reports[seen:]:
                if predicate(report):
                    return report
            seen = len(self.reports)
            assert asyncio.get_running_loop().time() < deadline, f"no report accepted, the last was {self.reports[-1:]}"
            await asyncio.sleep(0.02)

    async def reports_for(self, seconds: float) -> list[Report]:
        seen = len(self.reports)
        await asyncio.sleep(seconds)
        return self.reports[seen:]


@pytest_asyncio.fixture()
async def robot() -> AsyncIterator[Robot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=24)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as client:
            seen = Robot(sim, client)
            await seen.until(lambda r: True)  # the first report: the robot stands level and still
            yield seen
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_robot_that_is_tipped_reports_the_angles_of_the_hand_until_it_is_put_down(robot: Robot) -> None:
    assert robot.reports[-1] == Report(0.0, 0.0, 0.0)
    robot.sim.tilt(pitch_deg=30.0, roll_deg=-12.0)
    assert await robot.until(lambda r: r.pitch_deg == 30.0) == Report(30.0, -12.0, 0.0)
    assert {r.pitch_deg for r in await robot.reports_for(0.5)} == {30.0}  # held, not a blow that fades
    robot.sim.put_down()
    assert await robot.until(lambda r: r.pitch_deg == 0.0) == Report(0.0, 0.0, 0.0)


@pytest.mark.asyncio
async def test_a_robot_that_is_pushed_is_reported_at_the_speed_of_the_hand(robot: Robot) -> None:
    robot.sim.push(1.0, seconds=30.0)
    assert await robot.until(lambda r: r.speed_mps == 1.0) == Report(-4.5, 0.0, 1.0)  # its own lean: -4.5 degrees for each m/s
    assert {r.speed_mps for r in await robot.reports_for(0.5)} == {1.0}  # whatever the sticks say
    robot.sim.put_down()
    assert (await robot.until(lambda r: r.speed_mps < 0.1)).pitch_deg == pytest.approx(0.0, abs=0.5)  # its wheels coast to a stop


@pytest.mark.asyncio
async def test_a_push_ends_by_itself_after_its_seconds(robot: Robot) -> None:
    robot.sim.push(1.0, seconds=1.0)
    await robot.until(lambda r: r.speed_mps == 1.0)
    await robot.until(lambda r: r.speed_mps < 1.0)  # the hand lets go, and the wheels coast
    assert (await robot.until(lambda r: r.speed_mps < 0.1)).pitch_deg == pytest.approx(0.0, abs=0.5)


@pytest.mark.asyncio
async def test_the_hand_adds_its_angle_to_the_lean_that_the_robot_keeps(robot: Robot) -> None:
    robot.sim.tilt(pitch_deg=10.0)
    await robot.until(lambda r: r.pitch_deg == 10.0)
    robot.sim.push(1.0, seconds=30.0)
    assert await robot.until(lambda r: r.speed_mps == 1.0) == Report(5.5, 0.0, 1.0)  # 10 - 4.5
    robot.sim.put_down()
    assert await robot.until(lambda r: r.speed_mps < 0.1 and abs(r.pitch_deg) < 0.5)  # neither of them is kept


@pytest.mark.asyncio
async def test_a_robot_that_is_shaken_swings_its_roll_on_both_sides_for_as_long_as_it_is_shaken(robot: Robot) -> None:
    robot.sim.shake(amplitude_deg=7.0, hz=3.0, seconds=1.0)
    swings = await robot.reports_for(1.0)
    rolls = [r.roll_deg for r in swings]
    assert len(rolls) >= 6  # a report about every 0.08 s
    assert max(rolls) > 3.0 > -3.0 > min(rolls)  # both sides, at the 7 degrees of the hand, or just under
    assert max(abs(roll) for roll in rolls) <= 7.0
    assert {r.pitch_deg for r in swings} == {0.0} and {r.speed_mps for r in swings} == {0.0}
    assert await robot.until(lambda r: r.roll_deg == 0.0) == Report(0.0, 0.0, 0.0)  # the shake has ended
