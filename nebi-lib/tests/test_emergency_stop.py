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

from nebi import AsyncNebiClient, NebiError, NebiWifiProvisionError
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message
from nebi.types import ConnectionStage, JoystickState, RobotPostureState, RobotTelemetrySnapshot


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
    with pytest.raises(NebiError):  # somebody still pushes the stick: refused, see test_refusal_while_paused.py
        robot.motion.set_axes(ly=0.7)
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
    await asyncio.sleep(0.6)  # what the robot says in the first moments of a session does not count yet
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


async def drop_link(sim: MockNebiRobot, robot: AsyncNebiClient) -> None:
    """For longer than the heartbeat timeout: the client notices it, then reconnects."""
    sim.simulate_link_drop(duration_sec=1.05)
    await wait_until(lambda: not robot.connected)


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
        result = await robot.motion.emergency_stop(confirm_timeout=0.5)
        assert result["is_paused"] is None
        assert "may still move" in result["hint"]
    assert sim.paused and robot.motion.stop_unconfirmed and not robot.motion.stop_waits

    result = await robot.motion.resume(confirm_timeout=0.3)
    assert result["is_paused"] is None and "does not report" in result["hint"]
    assert not sim.paused
    assert sum(now != before for before, now in itertools.pairwise(bits)) == 2


@pytest.mark.asyncio
async def test_a_dropped_and_restored_link_leaves_the_robot_paused(sim, robot) -> None:
    await robot.motion.emergency_stop()
    was_paused = [sim.paused]
    watch_joystick(sim, lambda _state: was_paused.append(sim.paused))
    await drop_link(sim, robot)
    assert robot.motion.stop_unconfirmed, "nobody can see the robot now: what shows the pause has to go on showing it"
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused is not None, timeout=15.0)
    await asyncio.sleep(0.5)
    assert all(was_paused), "a frame of the new session released the pause"
    assert robot.telemetry.is_paused is True

    assert (await robot.motion.emergency_stop())["is_paused"] is True  # still no second change
    assert (await robot.motion.resume())["is_paused"] is False


@pytest.mark.asyncio
async def test_a_robot_that_comes_back_without_the_pause_is_stopped_again(sim, robot) -> None:
    await robot.motion.emergency_stop()
    await drop_link(sim, robot)
    sim.simulate_restart()
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
    assert sim.paused and not robot.motion.stop_unconfirmed


@pytest.mark.asyncio
async def test_a_stop_asked_while_the_robot_is_out_of_reach_goes_out_when_its_link_is_back(sim, robot) -> None:
    await drop_link(sim, robot)
    asked = time.monotonic()
    result = await robot.motion.emergency_stop()
    assert time.monotonic() - asked < 0.5, "there is nothing to wait for"
    assert result["is_paused"] is None and "as soon as it is connected again" in result["hint"]
    assert robot.motion.may_be_paused and robot.motion.stop_unconfirmed and not sim.paused

    sim.simulate_restart()
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
    assert sim.paused and not robot.motion.stop_unconfirmed
    assert (await robot.motion.resume())["is_paused"] is False


@pytest.fixture()
def quick_attempts(monkeypatch) -> None:
    monkeypatch.setattr("nebi.client.RECONNECT_DELAYS_S", (0.05,))
    monkeypatch.setattr("nebi.client.RECONNECT_TIMEOUT_S", 0.5)


@pytest.mark.asyncio
@pytest.mark.parametrize("pressed", ["during the attempts to reconnect", "after them"])
async def test_a_client_goes_on_trying_to_reconnect_while_a_stop_waits(sim, quick_attempts, pressed) -> None:
    """However long the outage lasts: nobody may be there to connect again."""
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8, max_reconnect_attempts=1) as robot:
        sim.simulate_link_drop(duration_sec=60.0)
        await wait_until(lambda: not robot.connected)
        if pressed == "after them":
            await wait_until(lambda: robot.stage == ConnectionStage.ERROR)
        await robot.motion.emergency_stop()
        await wait_until(lambda: robot.telemetry.link.reconnect_attempt == 3, timeout=15.0)

        sim.simulate_restart()
        sim.simulate_link_drop(duration_sec=0.0)
        await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
        assert sim.paused


@pytest.mark.asyncio
async def test_a_client_gives_up_as_usual_once_the_stop_is_taken_back(sim, quick_attempts) -> None:
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8, max_reconnect_attempts=1) as robot:
        sim.simulate_link_drop(duration_sec=60.0)
        await wait_until(lambda: not robot.connected)
        await robot.motion.emergency_stop()
        await wait_until(lambda: robot.telemetry.link.reconnect_attempt == 2, timeout=15.0)
        await robot.motion.resume()
        await wait_until(lambda: robot.stage == ConnectionStage.ERROR)
        assert robot.last_error.code == "RECONNECT_EXHAUSTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("pressed", ["meanwhile", "afterwards"])
async def test_a_stop_finds_a_robot_that_was_lost_on_its_way_to_another_network(sim, robot, monkeypatch, pressed) -> None:
    async def lose_the_robot(**kwargs: object) -> dict[str, object]:
        await drop_link(sim, robot)
        if pressed == "meanwhile":
            await robot.motion.emergency_stop()
        await asyncio.sleep(0.1)
        assert robot.stage == ConnectionStage.ERROR, "only the change of network may connect now"
        raise NebiWifiProvisionError("WIFI_JOIN_FAILED", "The robot has joined no network.")

    monkeypatch.setattr(robot.system, "provision_home_wifi", lose_the_robot)
    with pytest.raises(NebiWifiProvisionError):
        await robot.provision_home_wifi_and_handoff("home")
    if pressed == "afterwards":
        await robot.motion.emergency_stop()
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
    assert sim.paused


@pytest.mark.asyncio
@pytest.mark.parametrize("pressed", ["meanwhile", "afterwards"])
async def test_a_stop_goes_out_although_a_change_of_network_was_cancelled_half_way(sim, robot, monkeypatch, pressed) -> None:
    """The robot is connected on its new network then, but no joystick stream has begun."""
    view_asked_for = asyncio.Event()

    async def join(**kwargs: object) -> dict[str, object]:
        return {"ipv4": robot.host, "status": "succeeded"}

    async def wait_for_the_view(timeout: float = 1.5) -> None:
        view_asked_for.set()
        await asyncio.sleep(60.0)

    robot.bind_interface = "lo0"  # as through a second Wi-Fi adapter: the robot is then found anew on its own address too
    monkeypatch.setattr(robot.system, "provision_home_wifi", join)
    monkeypatch.setattr(robot.camera, "start_live_stream", wait_for_the_view)
    moving = asyncio.create_task(robot.provision_home_wifi_and_handoff("home"))
    await asyncio.wait_for(view_asked_for.wait(), timeout=10.0)
    if pressed == "meanwhile":
        await robot.motion.emergency_stop()
    moving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await moving
    monkeypatch.undo()
    if pressed == "afterwards":
        await robot.motion.emergency_stop()
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
    assert sim.paused


@pytest.mark.asyncio
async def test_a_stop_asked_after_the_link_was_lost_as_the_session_began_waits_for_the_next_one(sim, monkeypatch) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8)

    async def lose_the_link(timeout: float = 1.5) -> None:
        monkeypatch.undo()  # only once
        await drop_link(sim, robot)

    monkeypatch.setattr(robot.camera, "start_live_stream", lose_the_link)
    try:
        await robot.connect()
        assert "as soon as it is connected again" in (await robot.motion.emergency_stop())["hint"]
        await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
        assert sim.paused
    finally:
        await robot.close()


@pytest.mark.asyncio
async def test_a_stop_that_was_lost_with_the_link_goes_out_again(sim, robot) -> None:
    """The link is dead, and nebi has not noticed yet: that is when somebody who sees the robot go on presses the button."""
    sim.simulate_link_drop(duration_sec=1.05)
    result = await robot.motion.emergency_stop()
    assert not robot.connected and result["is_paused"] is None
    assert "as soon as it is connected again" in result["hint"]

    sim.simulate_restart()
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=15.0)
    assert sim.paused


@pytest.mark.asyncio
async def test_resume_takes_back_a_stop_that_waits_for_the_link(sim, robot) -> None:
    await drop_link(sim, robot)
    await robot.motion.emergency_stop()
    result = await robot.motion.resume()
    assert result["is_paused"] is None and "out of reach" in result["hint"]
    assert not robot.motion.may_be_paused and not robot.motion.stop_unconfirmed

    seen = []
    watch_joystick(sim, lambda _state: seen.append(sim.paused))
    await wait_until(lambda: robot.connected and robot.telemetry.is_paused is not None, timeout=15.0)
    await asyncio.sleep(1.5)
    assert seen and not any(seen)


@pytest.mark.asyncio
async def test_resume_does_not_release_later_a_robot_that_is_out_of_reach(sim, robot) -> None:
    """It would set off when the link is back, and nobody expects it then."""
    await robot.motion.emergency_stop()
    await drop_link(sim, robot)
    await robot.motion.resume()
    assert not robot.motion.may_be_paused

    seen = []
    watch_joystick(sim, lambda _state: seen.append(sim.paused))
    await wait_until(lambda: robot.connected and robot.motion.may_be_paused, timeout=15.0)  # what shows the pause shows it again
    assert all(seen) and robot.telemetry.is_paused
    assert (await robot.motion.resume())["is_paused"] is False
    assert not sim.paused


@pytest.mark.asyncio
@pytest.mark.parametrize("pressed", ["before connect()", "during connect()"])
async def test_a_stop_asked_before_the_first_session_goes_out_with_it(sim, pressed) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs())
    stages: list[ConnectionStage] = []
    robot.add_stage_listener(lambda stage, _msg, _err: stages.append(stage))
    connecting = None
    if pressed == "during connect()":
        connecting = asyncio.create_task(robot.connect())
        await wait_until(lambda: stages)
    try:
        assert "as soon as it is connected again" in (await robot.motion.emergency_stop())["hint"]
        await asyncio.sleep(0.05)
        await (connecting or robot.connect())
        await wait_until(lambda: robot.telemetry.is_paused)
    finally:
        await robot.close()
    assert sim.paused and ConnectionStage.RECONNECTING not in stages, "the stop leaves the first connection to connect()"


@pytest.mark.asyncio
async def test_a_stop_that_waits_goes_out_although_the_client_was_asked_for_no_joystick_stream(sim) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8)
    await robot.connect(start_joystick_stream=False)
    try:
        await drop_link(sim, robot)
        await robot.motion.emergency_stop()
        await wait_until(lambda: robot.connected and robot.telemetry.is_paused, timeout=8.0)
        assert sim.paused
    finally:
        await robot.close()


@pytest.mark.asyncio
async def test_a_stop_is_kept_before_anything_can_interrupt_it(sim) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs())
    await robot.connect(start_joystick_stream=False)  # no frame has left yet: the stop has to send one before its own
    try:
        asked = asyncio.create_task(robot.motion.emergency_stop())
        await asyncio.sleep(0)
        asked.cancel()
        assert robot.motion.stop_asked
    finally:
        await robot.close()


@pytest.mark.asyncio
async def test_a_paused_robot_stays_up_and_ignores_the_frames_that_would_move_it(sim, robot) -> None:
    """Whoever sends the robot such frames, since nebi-lib no longer does while a stop holds (test_refusal_while_paused.py)."""
    await wait_until(lambda: robot.telemetry.posture_name == "BALANCING")
    height = sim.body_height_cm
    await robot.motion.emergency_stop()
    where = (sim.pos_x, sim.pos_y, sim.yaw_rad)
    stop = robot.motion.joystick.estop  # the frames hold the bit as it is, or they would end the pause

    for _ in range(10):
        moving = JoystickState(ly=1.0, rx=1.0, height=1.0, estop=stop, jump_trigger=True)
        sim.apply_joystick_state(moving, from_ucp_wire=True)
        await asyncio.sleep(0.05)
    assert sim.paused
    assert sim.posture_state == RobotPostureState.BALANCING
    assert (sim.pos_x, sim.pos_y, sim.yaw_rad) == pytest.approx(where, abs=1e-6)
    assert sim.body_height_cm == pytest.approx(height)

    await robot.motion.resume()
    robot.motion.set_axes(ly=1.0)
    await wait_until(lambda: abs(sim.vx_mps) > 0.1)


def send_frames(sim: MockNebiRobot, *frames: tuple[bool, bool]) -> None:
    """The robot gets these joystick frames on its UCP link, each as (bit 59: stand/fold, bit 58: emergency stop). The first frame
    is only a baseline: the robot never acts on it."""
    for fold, stop in frames:
        sim.apply_joystick_state(JoystickState(stand_up_fold=fold, estop=stop), from_ucp_wire=True)


@pytest.mark.asyncio
async def test_a_stand_up_that_reaches_a_paused_robot_stands_it_up_and_ends_the_pause(sim) -> None:
    """What an LZ100 did on 2026-12-21 (https://github.com/mmaudet/nebi/issues/93, recorded in
    https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329): folded and paused, it was given a stand-up, stood up,
    and was no longer paused, though nobody had resumed it."""
    send_frames(sim, (False, False), (True, False))
    assert sim.posture_state == RobotPostureState.FOLDED
    send_frames(sim, (True, True))
    assert sim.paused

    send_frames(sim, (False, True))
    assert sim.posture_state == RobotPostureState.BALANCING
    assert not sim.paused


@pytest.mark.asyncio
async def test_a_stick_held_since_before_the_stop_does_not_drive_the_robot_after_resume(sim, robot) -> None:
    robot.motion.set_axes(ly=1.0)
    await robot.motion.emergency_stop()
    with pytest.raises(NebiError):  # still held: refused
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
