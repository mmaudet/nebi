"""`emergency_stop()` and `resume()` against the simulator, where each change of joystick bit 58 flips the pause.

That is one of the two readings that fit what an LZ100 showed (https://github.com/mmaudet/nebi/issues/10). The other one, where
the bit is the pause, is covered with this one in test_pause_switch.py."""

from __future__ import annotations

import asyncio
import itertools
import time
from collections.abc import AsyncIterator, Callable

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient, StuntDirection
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message
from nebi.types import JoystickState, RobotPostureState, RobotTelemetrySnapshot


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
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8) as robot:
        yield robot


@pytest.mark.asyncio
@pytest.mark.parametrize("apart", [0.05, 5.0])
async def test_a_second_stop_leaves_the_robot_paused_and_only_resume_releases_it(sim, robot, apart) -> None:
    first = asyncio.create_task(robot.motion.emergency_stop())
    await asyncio.sleep(apart)
    second = await robot.motion.emergency_stop()
    assert (await first)["is_paused"] is True and second["is_paused"] is True
    assert "hint" not in second
    assert sim.paused and robot.telemetry.is_paused is True

    released = await robot.motion.resume()
    assert released["is_paused"] is False and "hint" not in released
    assert not sim.paused and robot.telemetry.is_paused is False


@pytest.mark.asyncio
async def test_a_stop_while_driving_is_confirmed_and_holds_the_robot(sim, robot) -> None:
    robot.motion.set_axes(ly=0.7)
    await wait_until(lambda: sim.vx_mps > 0.1)
    assert (await robot.motion.emergency_stop())["is_paused"] is True
    where = sim.pos_x, sim.pos_y
    robot.motion.set_axes(ly=0.7)  # somebody still pushes the stick
    await asyncio.sleep(0.5)
    assert (sim.pos_x, sim.pos_y) == where


@pytest.mark.asyncio
async def test_resume_does_nothing_to_a_robot_that_is_not_paused(sim, robot) -> None:
    await wait_until(lambda: robot.telemetry.is_paused is False)
    assert (await robot.motion.resume())["is_paused"] is False
    assert not sim.paused


@pytest.mark.asyncio
async def test_a_stop_that_the_robot_does_not_confirm_says_so(sim, robot, monkeypatch) -> None:
    monkeypatch.setattr(type(sim), "paused", property(lambda self: False, lambda self, value: None), raising=False)
    result = await robot.motion.emergency_stop()
    assert result["is_paused"] is False
    assert "may still move" in result["hint"]
    assert robot.motion.stop_unconfirmed

    assert (await robot.motion.resume())["is_paused"] is False
    assert not robot.motion.stop_unconfirmed


@pytest.fixture()
def silent(sim, monkeypatch) -> None:
    """The simulator does not say whether it is paused."""
    publish = sim.bus.publish
    monkeypatch.setattr(
        sim.bus, "publish", lambda topic, **data: publish(topic, **{k: v for k, v in data.items() if k != "is_paused"})
    )


def watch_joystick(sim: MockNebiRobot, see: Callable[[JoystickState], None]) -> None:
    """Call `see` after every joystick frame that the simulator receives."""
    take = sim.apply_joystick_state

    def watched(state, **kwargs):
        take(state, **kwargs)
        see(state)

    sim.apply_joystick_state = watched


@pytest.mark.asyncio
async def test_a_robot_that_never_reports_the_pause_gets_one_change_of_the_bit(sim, silent, robot) -> None:
    bits = [robot.motion.pause_bit]
    watch_joystick(sim, lambda state: bits.append(state.estop))
    for _ in range(3):
        result = await robot.motion.emergency_stop(confirm_timeout=0.3)
        assert result["is_paused"] is None
        assert "may still move" in result["hint"]
    assert sim.paused and robot.motion.stop_unconfirmed

    result = await robot.motion.resume(confirm_timeout=0.3)
    assert result["is_paused"] is None and "does not report" in result["hint"]
    assert not sim.paused
    assert sum(now != before for before, now in itertools.pairwise(bits)) == 2


@pytest.mark.asyncio
async def test_a_dropped_and_restored_link_leaves_the_robot_paused(sim, robot) -> None:
    await robot.motion.emergency_stop()
    was_paused = [sim.paused]
    watch_joystick(sim, lambda _state: was_paused.append(sim.paused))
    sim.simulate_link_drop(duration_sec=1.05)  # longer than the heartbeat timeout: the client reconnects
    await wait_until(lambda: not robot.connected and robot.telemetry.is_paused is None)
    assert robot.motion.stop_unconfirmed, "nobody can see the robot now: what shows the pause has to go on showing it"
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused is not None, timeout=15.0)
    await asyncio.sleep(0.5)
    assert all(was_paused), "a frame of the new session released the pause"
    assert robot.telemetry.is_paused is True

    assert (await robot.motion.emergency_stop())["is_paused"] is True  # still no second change
    assert (await robot.motion.resume())["is_paused"] is False


@pytest.mark.asyncio
async def test_a_robot_that_comes_back_without_the_pause_can_be_stopped_again(sim, robot, monkeypatch) -> None:
    with monkeypatch.context() as deaf:
        deaf.setattr(sim, "apply_joystick_state", lambda state, **kwargs: None)
        await robot.motion.emergency_stop(confirm_timeout=0.2)
        sim.simulate_link_drop(duration_sec=1.05)
        await wait_until(lambda: not robot.connected)
    sim._joy_edge_initialized = False  # it has restarted: the first frame that it receives is only a starting point
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused is False, timeout=15.0)
    await wait_until(lambda: not robot.motion.may_be_paused)

    assert (await robot.motion.emergency_stop())["is_paused"] is True
    assert sim.paused


@pytest.mark.asyncio
async def test_a_paused_robot_stays_up_and_ignores_what_would_move_it(sim, robot) -> None:
    await wait_until(lambda: robot.telemetry.posture_name == "BALANCING")
    height = sim.body_height_cm
    await robot.motion.emergency_stop()
    where = (sim.pos_x, sim.pos_y, sim.yaw_rad)

    await robot.motion.jump()
    await robot.motion.flip(StuntDirection.BACK_FLIP)
    assert (await robot.motion.turn_around())["stopped_reason"] == "emergency_stop"
    for _ in range(10):
        robot.motion.set_axes(ly=1.0, rx=1.0, height=1.0)
        await asyncio.sleep(0.05)
    assert sim.posture_state == RobotPostureState.BALANCING
    assert (sim.pos_x, sim.pos_y, sim.yaw_rad) == pytest.approx(where, abs=1e-6)
    assert sim.body_height_cm == pytest.approx(height)

    await robot.motion.resume()
    robot.motion.set_axes(ly=1.0)
    await wait_until(lambda: abs(sim.vx_mps) > 0.1)


@pytest.mark.asyncio
async def test_a_robot_paused_while_folded_does_not_stand_up(sim, robot) -> None:
    await robot.motion.sit()
    await wait_until(lambda: sim.posture_state == RobotPostureState.FOLDED)
    await robot.motion.emergency_stop()
    await robot.motion.stand(force=True)
    await asyncio.sleep(0.2)
    assert sim.posture_state == RobotPostureState.FOLDED


@pytest.mark.asyncio
async def test_a_stick_held_since_before_the_stop_does_not_drive_the_robot_after_resume(sim, robot) -> None:
    await robot.motion.emergency_stop()
    robot.motion.set_axes(ly=1.0)
    await robot.motion.resume()
    assert sim.joystick.ly == 0.0


@pytest.mark.asyncio
async def test_the_simulator_is_locked_whenever_it_is_not_standing(sim, robot) -> None:
    await wait_until(lambda: robot.telemetry.posture_name == "BALANCING" and not robot.telemetry.is_locked)
    await robot.motion.sit()
    await wait_until(lambda: robot.telemetry.is_locked)


def test_a_pause_that_was_never_reported_is_unknown() -> None:
    from nebi.catalog.registry import CATALOG

    telemetry = RobotTelemetrySnapshot()
    assert telemetry.to_dict()["is_paused"] is None
    cls = CATALOG.get_proto_class("/status/scheduler/status")
    assert cls is not None
    message = cls()
    message.data.current_mode = 1  # a firmware that does not report the pause
    apply_topic_message(telemetry, "/status/scheduler/status", message.data)
    assert telemetry.is_paused is None
    message.data.is_paused = 0
    apply_topic_message(telemetry, "/status/scheduler/status", message.data)
    assert telemetry.is_paused is False
