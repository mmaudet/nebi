"""`turn()`: a timed turn on the spot with the yaw stick, which ends early for whoever has a reason to stop it."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient, NebiError, SpeedGear, StuntDirection
from nebi.simulator import MockNebiRobot
from nebi.types import JoystickState, MissionId, RobotPostureState

CENTRED = (0.0, 0.0, 0.0, 0.0)


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


def sticks(state: JoystickState) -> tuple[float, float, float, float]:
    return (state.lx, state.ly, state.rx, state.ry)


class Heading:
    """How far the simulator has turned, in degrees and to the left. Its own heading wraps at 180.

    The steps are not wrapped with `math.remainder()`: on x86, it raises ValueError once x265, the simulator's encoder, has left
    the x87 unit of the thread in MMX mode."""

    def __init__(self, sim: MockNebiRobot) -> None:
        self.deg = 0.0
        self._sim = sim
        self._task = asyncio.create_task(self._watch())

    async def _watch(self) -> None:
        last = self._sim.yaw_rad
        while True:
            await asyncio.sleep(0.01)
            self.deg += math.degrees((self._sim.yaw_rad - last + math.pi) % (2 * math.pi) - math.pi)
            last = self._sim.yaw_rad

    async def settled(self) -> float:
        """The angle once the simulator has stopped turning."""
        await wait_until(lambda: abs(self._sim.yaw_rate_rps) < 0.01)
        await asyncio.sleep(0.03)
        assert not self._task.done()
        self._task.cancel()
        return self.deg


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
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8) as robot:
        await wait_until(lambda: robot.telemetry.posture_name == "BALANCING")
        yield robot


@pytest.mark.asyncio
@pytest.mark.parametrize(("direction", "sign"), [("left", 1), ("right", -1)])
async def test_a_half_turn_turns_the_robot_by_about_180_degrees(sim, robot, direction, sign) -> None:
    heading = Heading(sim)
    result = await robot.motion.turn(180, direction=direction, speed=1.0)
    assert result["stopped_reason"] == "done"
    assert (result["direction"], result["requested_deg"], result["estimated_deg"]) == (direction, 180.0, 180.0)
    assert await heading.settled() * sign == pytest.approx(180, rel=0.15)
    assert sticks(robot.motion.joystick) == sticks(sim.joystick) == CENTRED


@pytest.mark.asyncio
async def test_turn_around_is_a_half_turn_to_the_left(sim, robot) -> None:
    # set_speed_gear refuses Sport (https://github.com/mmaudet/nebi/issues/122): the estimate of the turn has to follow the gear
    # that the word holds, whoever set it, and the simulator turns by the gear that it reads in the words
    robot.motion.joystick.speed_gear = SpeedGear.SPORT
    robot.motion.send_joystick_once()
    heading = Heading(sim)
    result = await robot.motion.turn_around()
    assert (result["direction"], result["requested_deg"]) == ("left", 180.0)
    assert await heading.settled() == pytest.approx(180, rel=0.15)


@pytest.mark.asyncio
async def test_the_turn_is_timed_with_the_yaw_rate_that_the_robot_has(sim, robot) -> None:
    sim.config_store["md_function.max_yaw_rate"] = 180.0
    heading = Heading(sim)
    started = time.monotonic()
    assert (await robot.motion.turn(180, speed=1.0))["rate_dps"] == 180.0
    assert time.monotonic() - started < 1.8  # it would take 2 s at the usual 90 degrees per second
    assert await heading.settled() == pytest.approx(180, rel=0.25)  # the time added for the ramp weighs more in a short turn


async def _emergency_stop(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    await robot.motion.emergency_stop()


async def _pause_from_elsewhere(_robot: AsyncNebiClient, sim: MockNebiRobot) -> None:
    sim.paused = True  # with the robot's remote, or the phone app


async def _neutral(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    robot.motion.neutral()


async def _sit(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    await robot.motion.sit()


async def _stand(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    await robot.motion.stand()


async def _jump(robot: AsyncNebiClient, sim: MockNebiRobot) -> None:
    await robot.motion.jump()
    await wait_until(lambda: sim.joystick.jump_trigger)
    assert sim.joystick.rx == 0.0  # the robot does not jump with the stick of the turn


async def _flip(robot: AsyncNebiClient, sim: MockNebiRobot) -> None:
    await robot.motion.flip(StuntDirection.BACK_FLIP)
    await wait_until(lambda: sim.joystick.stunt != StuntDirection.NONE)
    assert sim.joystick.rx == 0.0


async def _other_mission(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    await robot.motion.set_mission(MissionId.CAMERA)


async def _drive(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    robot.motion.set_axes(ly=0.3)


async def _turn_again(robot: AsyncNebiClient, _sim: MockNebiRobot) -> None:
    await robot.motion.turn(5, direction="right")


async def _drop_the_link(_robot: AsyncNebiClient, sim: MockNebiRobot) -> None:
    sim.simulate_link_drop(duration_sec=1.05)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("end_it", "reason"),
    [
        (_emergency_stop, "emergency_stop"),
        (_pause_from_elsewhere, "emergency_stop"),
        (_neutral, "stopped"),
        (_sit, "stopped"),
        (_stand, "stopped"),
        (_jump, "stopped"),
        (_flip, "stopped"),
        (_other_mission, "stopped"),
        (_drive, "taken_over"),
        (_turn_again, "taken_over"),
        (_drop_the_link, "link_lost"),
    ],
)
async def test_a_turn_ends_early_and_says_why(
    sim, robot, end_it: Callable[[AsyncNebiClient, MockNebiRobot], Awaitable[None]], reason: str
) -> None:
    heading = Heading(sim)
    turn = asyncio.create_task(robot.motion.turn(720))
    await wait_until(lambda: heading.deg > 20)
    await end_it(robot, sim)
    result = await asyncio.wait_for(turn, timeout=2.0)
    assert result["stopped_reason"] == reason
    assert 15 < result["estimated_deg"] < 100
    assert robot.motion.joystick.rx == 0.0

    sim.paused = False
    await wait_until(lambda: robot.connected, timeout=15.0)  # the robot does not go on turning after a reconnection
    await wait_until(lambda: sticks(robot.motion.joystick) == CENTRED)
    await wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01)


@pytest.fixture()
def yaw_rate_is_read(robot, monkeypatch) -> asyncio.Event:
    """Until this is set, a turn waits for the robot's yaw rate."""
    read = asyncio.Event()

    async def slow() -> tuple[float, float]:
        await read.wait()
        return 2.0, 90.0

    monkeypatch.setattr(robot.motion, "kinematics", slow)
    return read


@pytest.mark.asyncio
async def test_a_stop_while_the_yaw_rate_is_being_read_cancels_the_turn(sim, robot, yaw_rate_is_read) -> None:
    turn = asyncio.create_task(robot.motion.turn(720))
    await asyncio.sleep(0.05)
    robot.motion.neutral()
    yaw_rate_is_read.set()
    result = await turn
    assert (result["stopped_reason"], result["estimated_deg"]) == ("stopped", 0.0)
    await asyncio.sleep(0.2)
    assert abs(sim.yaw_rate_rps) < 0.01


@pytest.mark.asyncio
async def test_a_stop_asked_while_the_yaw_rate_is_being_read_sends_no_stick(sim, robot, yaw_rate_is_read) -> None:
    """The look at the stop that refuses a turn comes before this wait, so the turn is registered first: a stop ends it, and it
    sends no stick once the wait is over."""
    turn = asyncio.create_task(robot.motion.turn(720))
    await asyncio.sleep(0.05)
    assert (await robot.motion.emergency_stop())["is_paused"] is True
    yaw_rate_is_read.set()
    result = await asyncio.wait_for(turn, timeout=1.0)
    assert (result["stopped_reason"], result["estimated_deg"]) == ("emergency_stop", 0.0)
    await asyncio.sleep(0.2)
    assert abs(sim.yaw_rate_rps) < 0.01
    assert robot.motion.joystick.rx == 0.0


@pytest.mark.asyncio
async def test_a_turn_does_not_start_by_itself_when_a_pause_ends(sim, robot, yaw_rate_is_read) -> None:
    """A turn that is asked during a stop is refused (test_refusal_while_paused.py): this one is under way when the pause
    begins."""
    await asyncio.sleep(0.6)  # what the robot says in the first moments of a session does not count yet
    turn = asyncio.create_task(robot.motion.turn(720))
    for paused in (True, False):  # with the robot's remote, or the phone app
        sim.paused = paused
        await wait_until(lambda: robot.telemetry.is_paused is paused)
    assert not robot.motion.may_be_paused
    yaw_rate_is_read.set()
    result = await asyncio.wait_for(turn, timeout=1.0)
    assert (result["stopped_reason"], result["estimated_deg"]) == ("emergency_stop", 0.0)
    await asyncio.sleep(0.2)
    assert abs(sim.yaw_rate_rps) < 0.01


@pytest.mark.asyncio
async def test_a_turn_does_not_keep_alive_the_stick_of_a_controller_that_is_gone(sim, robot) -> None:
    robot.motion.set_axes(ly=0.5)  # its last message
    turn = asyncio.create_task(robot.motion.turn(90, speed=1.0))
    while not turn.done():
        await asyncio.sleep(0.02)
        assert (robot.motion.joystick.lx, robot.motion.joystick.ly, robot.motion.joystick.ry) == (0.0, 0.0, 0.0)
    assert (await turn)["stopped_reason"] == "done"


@pytest.mark.asyncio
async def test_the_yaw_rate_is_read_again_after_a_change_of_parameters(sim, robot) -> None:
    assert (await robot.motion.turn(5))["rate_dps"] == 45.0
    await robot.system.set_parameters({"md_function.max_yaw_rate": 180.0})
    assert (await robot.motion.turn(5))["rate_dps"] == 90.0


@pytest.mark.asyncio
async def test_the_stick_of_whoever_takes_over_is_left_as_it_is(sim, robot) -> None:
    turn = asyncio.create_task(robot.motion.turn(720))
    await wait_until(lambda: sim.yaw_rate_rps > 0.3)
    for _ in range(10):
        robot.motion.set_axes(ly=0.3)
        await asyncio.sleep(0.04)
        assert sticks(robot.motion.joystick) == (0.0, 0.3, 0.0, 0.0)
    assert turn.done()


@pytest.mark.asyncio
async def test_centred_sticks_do_not_take_over(sim, robot) -> None:
    """A page that holds a body roll repeats its sticks, all centred, 25 times per second."""
    heading = Heading(sim)
    turn = asyncio.create_task(robot.motion.turn(90, speed=1.0))
    while not turn.done():
        robot.motion.set_axes(lx=0.0, ly=0.0, rx=0.0, ry=0.0, roll=0.2)
        await asyncio.sleep(0.04)
    assert (await turn)["stopped_reason"] == "done"
    robot.motion.neutral()
    assert await heading.settled() == pytest.approx(90, rel=0.25)


@pytest.mark.asyncio
async def test_a_turn_that_nobody_holds_any_more_ends(sim, robot) -> None:
    held = True
    turn = asyncio.create_task(robot.motion.turn(720, keep_going=lambda: held))
    await wait_until(lambda: sim.yaw_rate_rps > 0.3)
    held = False
    assert (await asyncio.wait_for(turn, timeout=1.0))["stopped_reason"] == "stopped"
    assert sticks(robot.motion.joystick) == CENTRED


@pytest.mark.asyncio
async def test_a_cancelled_turn_centres_the_sticks(sim, robot) -> None:
    turn = asyncio.create_task(robot.motion.turn(720))
    await wait_until(lambda: sim.yaw_rate_rps > 0.3)
    turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await turn
    assert sticks(robot.motion.joystick) == CENTRED
    await wait_until(lambda: abs(sim.yaw_rate_rps) < 0.01)


@pytest.mark.asyncio
async def test_a_folded_robot_is_not_turned(sim, robot) -> None:
    await robot.motion.sit()
    await wait_until(lambda: robot.telemetry.posture_name == "FOLDED")
    with pytest.raises(NebiError) as refused:
        await robot.motion.turn_around()
    assert refused.value.code == "TURN_NEEDS_STANDING"
    assert (await robot.motion.turn(10, speed=1.0, force=True))["stopped_reason"] == "done"


@pytest.mark.asyncio
@pytest.mark.parametrize("degrees", [0, -90, 721, math.nan])
async def test_an_angle_that_makes_no_sense_is_refused(robot, degrees) -> None:
    with pytest.raises(ValueError, match="between 0 and 720"):
        await robot.motion.turn(degrees)


@pytest.mark.asyncio
async def test_bit_62_only_travels_with_the_jump_bit(sim, robot) -> None:
    """The bit is the robot's `jump_mode`: with the jump bit, it makes the jump a long one. Alone, it did nothing visible on an
    LZ100 (https://github.com/mmaudet/nebi/issues/10)."""
    frames: list[tuple[bool, bool]] = []
    take = sim.apply_joystick_state

    def watch(state: JoystickState, **kwargs) -> None:
        frames.append((state.turn_around, state.jump_trigger))
        take(state, **kwargs)

    sim.apply_joystick_state = watch
    await robot.motion.turn(45, speed=1.0)
    await robot.motion.jump()
    await asyncio.sleep(0.3)
    await robot.motion.flip(StuntDirection.BACK_FLIP)
    await asyncio.sleep(0.3)
    robot.motion.send_joystick_once(JoystickState(turn_around=True))
    await asyncio.sleep(0.05)
    assert not any(long_jump for long_jump, _jump in frames)

    await robot.motion.jump(long_jump=True)
    await asyncio.sleep(0.3)
    assert (True, True) in frames and (True, False) not in frames


@pytest.mark.asyncio
async def test_the_simulator_ignores_bit_62_alone(sim, robot) -> None:
    heading = Heading(sim)
    for _ in range(10):
        sim.apply_joystick_state(JoystickState(turn_around=True), from_ucp_wire=True)
        await asyncio.sleep(0.03)
    assert await heading.settled() == pytest.approx(0, abs=0.5)
    assert sim.posture_state == RobotPostureState.BALANCING
