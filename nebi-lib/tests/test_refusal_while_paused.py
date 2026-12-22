"""While an emergency stop holds, nebi-lib refuses every request that moves the robot with `ROBOT_PAUSED`, and sends nothing.

On a real LZ100 (firmware V26.11.19.01, 2026-12-21, https://github.com/mmaudet/nebi/issues/93, recorded in
https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329), Stand up alone stood a folded robot up while its pause was
on, and the pause ended with it, though nobody had resumed. The simulator does the same now (see test_emergency_stop.py), so a
request that got through would show here: the robot would stand up, its pause would end, or it would receive a change of the
stand bit, a stunt, a stick or a command.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import pytest
import pytest_asyncio

import nebi
import nebi.domains.games as games
import nebi.sim.robot as sim_robot
from nebi import AsyncNebiClient
from nebi.exceptions import NebiError, NebiRobotPausedError, NebiRpcTimeoutError
from nebi.simulator import MockNebiRobot
from nebi.types import (
    CameraSubMode,
    GameType,
    JoystickState,
    MissionId,
    PetSubMode,
    PostureCmd,
    RobotPostureState,
    SpeedGear,
    StuntDirection,
)

# What the robot is sent to make it do something by itself, as opposed to the sticks and the stand bit of the joystick word.
COMMANDS = (
    "/cmd/mission/request",
    "/cmd/game/control_req",
    "/cmd/game/player_input",
    "/cmd/camera/relative_trajectory_replay",
    "/cmd/real_rl/control_request",
)


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


class Seen:
    """What the simulator receives: its joystick frames, and the commands that reach it (`COMMANDS`)."""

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

    def assert_nothing_reached_the_robot(self, sim: MockNebiRobot, *, stand_bit: bool, height: float) -> None:
        assert self.frames, "the robot receives no frame: the joystick stream that keeps its dead-man layers alive has stopped"
        for frame in self.frames:
            assert (frame.lx, frame.ly, frame.rx, frame.ry, frame.roll) == (0.0,) * 5, "a stick reached the robot"
            assert not frame.jump_trigger and frame.stunt == StuntDirection.NONE, "a stunt reached the robot"
            assert frame.stand_up_fold == stand_bit, "the stand bit changed"
            assert frame.height == pytest.approx(height), "the height changed"
        assert self.commands == [], "a command reached the robot"
        assert sim.paused, "the pause of the robot has ended"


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


@pytest.fixture()
def seen(sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch) -> Seen:
    return Seen(sim, monkeypatch)


async def asked(robot: AsyncNebiClient, ask: Callable[[AsyncNebiClient], object]) -> None:
    """Make the request. One that the simulator does not answer (it has no answer to every command) still went out."""
    try:
        result = ask(robot)
        if inspect.isawaitable(result):
            await result
    except NebiRpcTimeoutError:
        pass


async def stopped(sim: MockNebiRobot, robot: AsyncNebiClient, seen: Seen, *, folded: bool = False) -> JoystickState:
    """Fold the robot if asked, stop it, and forget what the simulator got until now. Returns the last frame it got."""
    if folded:
        await robot.motion.sit()
        await wait_until(lambda: sim.posture_state == RobotPostureState.FOLDED)
    assert (await robot.motion.emergency_stop())["is_paused"] is True
    await wait_until(lambda: seen.frames)
    last = seen.frames[-1]
    seen.forget()
    return last


@dataclass
class Move:
    name: str
    ask: Callable[[AsyncNebiClient], object]
    went: Callable[[MockNebiRobot, Seen], bool]  # what the simulator shows once the request has gone
    folded: bool = False  # the robot is folded when its stop begins


MOVES = [
    Move(
        "stand up",
        lambda r: r.motion.stand(force=True),
        lambda sim, _: sim.posture_state == RobotPostureState.BALANCING,
        folded=True,
    ),
    Move("fold", lambda r: r.motion.sit(), lambda sim, _: sim.posture_state == RobotPostureState.FOLDED),
    Move("jump", lambda r: r.motion.jump(), lambda _, seen: any(f.jump_trigger for f in seen.frames)),
    Move(
        "flip",
        lambda r: r.motion.flip(StuntDirection.BACK_FLIP),
        lambda _, seen: any(f.stunt == StuntDirection.BACK_FLIP for f in seen.frames),
    ),
    Move("turn", lambda r: r.motion.turn(10, speed=1.0), lambda _, seen: any(f.rx != 0.0 for f in seen.frames)),
    Move("half a turn", lambda r: r.motion.turn_around(), lambda _, seen: any(f.rx != 0.0 for f in seen.frames)),
    Move("a stick", lambda r: r.motion.set_axes(ly=0.5), lambda _, seen: any(f.ly > 0.4 for f in seen.frames)),
    Move("a stick of the camera", lambda r: r.motion.set_axes(ry=0.5), lambda _, seen: any(f.ry > 0.4 for f in seen.frames)),
    Move("the tilt of the body", lambda r: r.motion.set_axes(roll=0.5), lambda _, seen: any(f.roll > 0.4 for f in seen.frames)),
    Move("another height", lambda r: r.motion.set_axes(height=1.0), lambda _, seen: any(f.height > 0.9 for f in seen.frames)),
    Move(
        "a mission",
        lambda r: r.motion.set_mission(MissionId.PET, PetSubMode.COMPANION),
        lambda sim, _: sim.mission_id == int(MissionId.PET),
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("move", MOVES, ids=lambda move: move.name)
async def test_a_request_that_moves_the_robot_is_refused_and_sends_nothing_while_a_stop_holds(sim, robot, seen, move) -> None:
    before = await stopped(sim, robot, seen, folded=move.folded)
    posture = sim.posture_state

    with pytest.raises(NebiRobotPausedError) as refused:
        await asked(robot, move.ask)
    assert refused.value.code == "ROBOT_PAUSED"
    assert "Resume" in refused.value.hint
    await asyncio.sleep(0.3)  # the frames that follow would carry the request, if it had been accepted
    seen.assert_nothing_reached_the_robot(sim, stand_bit=before.stand_up_fold, height=before.height)
    assert sim.posture_state == posture

    await robot.motion.resume()
    assert not sim.paused
    seen.forget()
    await asked(robot, move.ask)
    await wait_until(lambda: move.went(sim, seen))


OTHER_REQUESTS = {
    "pet mode": (lambda r: r.motion.start_ego_mode(force=True, confirm_timeout=0.2), "/cmd/mission/request"),
    "companion mode": (lambda r: r.motion.start_companion_mode(), "/cmd/mission/request"),
    "docking": (lambda r: r.motion.return_to_dock(), "/cmd/mission/request"),
    "undocking": (lambda r: r.motion.undock(), "/cmd/mission/request"),
    "the self-calibration": (lambda r: r.motion.start_self_calibration(), "/cmd/mission/request"),
    "the RL control": (lambda r: r.motion.set_real_rl_control(timeout=0.3), "/cmd/real_rl/control_request"),
    "Spotlight": (lambda r: r.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT), "/cmd/mission/request"),
    "a game": (lambda r: r.games.start_game(GameType.MOTION_SENSE), "/cmd/game/control_req"),
    "a game that was paused": (lambda r: r.games.resume_game(), "/cmd/game/control_req"),
    "a game again": (lambda r: r.games.restart_game(), "/cmd/game/control_req"),
    "a player's input": (lambda r: r.games.send_player_input(pitch_deg=5.0), "/cmd/game/player_input"),
    "a replay of a camera trajectory": (
        lambda r: r.camera.play_trajectory_replay("t1"),
        "/cmd/camera/relative_trajectory_replay",
    ),
}


@pytest.mark.asyncio
async def test_the_other_requests_that_start_a_movement_are_refused_too_and_go_after_resume(sim, robot, seen) -> None:
    before = await stopped(sim, robot, seen)
    mission = (sim.mission_id, sim.sub_mode)

    for name, (ask, _command) in OTHER_REQUESTS.items():
        with pytest.raises(NebiRobotPausedError) as refused:
            await asked(robot, ask)
        assert refused.value.code == "ROBOT_PAUSED", name
        assert "Resume" in refused.value.hint, name
    await asyncio.sleep(0.2)
    seen.assert_nothing_reached_the_robot(sim, stand_bit=before.stand_up_fold, height=before.height)
    assert (sim.mission_id, sim.sub_mode) == mission

    await robot.motion.resume()
    for name, (ask, command) in OTHER_REQUESTS.items():
        seen.forget()
        await asked(robot, ask)
        await wait_until(lambda command=command: command in seen.commands)


ALLOWED = {
    "centring the sticks": lambda r: r.motion.set_axes(lx=0.0, ly=0.0, rx=0.0, ry=0.0, roll=0.0),
    "centring them all": lambda r: r.motion.neutral(),
    "the flags, and the height that the robot has": lambda r: r.motion.set_axes(
        height=r.motion.joystick.height, roll_mode=True, gamepad_source=True
    ),
    "the speed gear": lambda r: r.motion.set_speed_gear(SpeedGear.SOFT),
    "a second stop": lambda r: r.motion.emergency_stop(),
    "manual mode": lambda r: r.motion.start_manual_camera_mode(),
    "manual mode, as a mission": lambda r: r.motion.set_mission(MissionId.CAMERA, CameraSubMode.MANUAL),
    "leaving Spotlight": lambda r: r.tracking.set_follow_mode(CameraSubMode.MANUAL),
    "selecting a point": lambda r: r.tracking.lock_point(0.5, 0.5),
    "releasing the target": lambda r: r.tracking.unlock_target(),
    "pausing a game": lambda r: r.games.pause_game(),
    "ending a game": lambda r: r.games.stop_game(),
    "ending a replay": lambda r: r.camera.stop_trajectory_replay(),
}


@pytest.mark.asyncio
async def test_what_ends_a_movement_or_moves_nothing_goes_on_while_a_stop_holds(sim, robot, seen) -> None:
    await stopped(sim, robot, seen)
    for name, ask in ALLOWED.items():
        try:
            await asked(robot, ask)
        except NebiError as exc:
            pytest.fail(f"{name} was refused: {exc.code}")
        assert sim.paused, f"{name} ended the pause"
    assert robot.motion.may_be_paused

    assert (await robot.motion.resume())["is_paused"] is False


@pytest.mark.asyncio
async def test_a_stick_that_is_refused_again_and_again_leaves_the_stream_and_the_sticks_alone(sim, robot, seen) -> None:
    """The page and a gamepad send the sticks many times a second: each refusal costs nothing, and the dead-man stream goes on."""
    before = await stopped(sim, robot, seen)
    for _ in range(50):
        with pytest.raises(NebiError):
            robot.motion.set_axes(ly=1.0, rx=-1.0, height=1.0)
        robot.motion.set_axes(ly=0.0, rx=0.0)  # and whoever lets go is heard
    await asyncio.sleep(0.4)
    assert len(seen.frames) >= 5
    seen.assert_nothing_reached_the_robot(sim, stand_bit=before.stand_up_fold, height=before.height)
    joystick = robot.motion.joystick
    assert (joystick.ly, joystick.rx, joystick.height) == (0.0, 0.0, pytest.approx(before.height))


@pytest.mark.asyncio
async def test_a_stop_is_named_before_the_posture_that_would_refuse_a_move_as_well(sim, robot, seen) -> None:
    """Folded and stopped, the robot is told what comes first: Resume. A stand-up that comes after it is a request of its own."""
    await stopped(sim, robot, seen, folded=True)
    for ask in (robot.motion.start_ego_mode, robot.motion.turn_around):
        with pytest.raises(NebiError) as refused:
            await ask()
        assert refused.value.code == "ROBOT_PAUSED"


def test_the_refusal_is_one_error_with_one_text_that_the_package_exports() -> None:
    err = NebiRobotPausedError("fold")
    assert isinstance(err, NebiError)
    assert (err.code, err.message) == ("ROBOT_PAUSED", "Refusing to fold: the emergency stop is on.")
    assert "Resume" in err.hint
    assert nebi.NebiRobotPausedError is NebiRobotPausedError
    assert "NebiRobotPausedError" in nebi.__all__


@pytest.mark.asyncio
async def test_a_stop_asked_between_the_two_steps_of_a_stand_up_leaves_the_robot_folded(sim, robot, seen, monkeypatch) -> None:
    """Folded by the remote, a robot has its latch at 0: `stand()` raises bit 59 for a moment, then drops it. A stop that is
    asked in between must not be followed by the drop, the 1 -> 0 edge that stood a paused LZ100 up (issue 93, recorded in
    https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329)."""
    await wait_until(lambda: robot.motion._latch_reconciled)
    sim.posture_state = RobotPostureState.FOLDED  # the remote folded it, and nebi's latch is still 0
    assert not robot.motion.joystick.stand_up_fold
    seen.forget()
    steps: list[bool] = []
    step = robot.motion._set_stand_fold_bit

    async def stop_after_the_first(value: bool, *args: Any, **kwargs: Any) -> int:
        steps.append(value)
        if len(steps) == 2:  # the raised bit has gone out, the drop is next
            assert (await robot.motion.emergency_stop())["is_paused"] is True
        return await step(value, *args, **kwargs)

    monkeypatch.setattr(robot.motion, "_set_stand_fold_bit", stop_after_the_first)
    with pytest.raises(NebiError) as refused:
        await robot.motion.stand(force=True)
    assert refused.value.code == "ROBOT_PAUSED"
    assert steps == [True, False]  # the second one was asked for, and refused
    await asyncio.sleep(0.3)
    raised = next(i for i, frame in enumerate(seen.frames) if frame.stand_up_fold)
    assert all(frame.stand_up_fold for frame in seen.frames[raised:]), "the bit was dropped again: that is a stand-up"
    assert sim.posture_state == RobotPostureState.FOLDED
    assert sim.paused
    assert robot.motion.joystick.posture == PostureCmd.HOLD, "the hint of the first step is still on the wire"


WAIT_FOR_THE_BIT = [
    ("stand up", True, lambda r: r.motion.stand(force=True)),
    ("fold", False, lambda r: r.motion.sit()),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "folded", "ask"), WAIT_FOR_THE_BIT, ids=[name for name, _, _ in WAIT_FOR_THE_BIT])
async def test_a_stop_asked_while_a_request_waits_to_set_the_stand_bit_is_not_followed_by_its_edge(
    sim, robot, seen, name, folded, ask
) -> None:
    if folded:
        await robot.motion.sit()
        await wait_until(lambda: sim.posture_state == RobotPostureState.FOLDED)
    seen.forget()
    async with robot.motion._pulse_lock:  # somebody else is setting the bit
        waiting = asyncio.ensure_future(ask(robot))
        await asyncio.sleep(0.05)  # it has looked at the stop already, and waits for the bit
        before = await stopped(sim, robot, seen)
    with pytest.raises(NebiError) as refused:
        await waiting
    assert refused.value.code == "ROBOT_PAUSED"
    await asyncio.sleep(0.3)
    seen.assert_nothing_reached_the_robot(sim, stand_bit=before.stand_up_fold, height=before.height)
    assert sim.posture_state == (RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING)
    assert robot.motion.joystick.posture == before.posture, "a refused request leaves the posture hint as it found it"


@pytest.mark.asyncio
async def test_a_stop_asked_while_a_game_waits_for_its_mission_is_not_followed_by_its_start(
    sim, robot, seen, monkeypatch
) -> None:
    ask = games.request_mission

    async def stop_while_the_robot_answers(*args: Any, **kwargs: Any) -> dict[str, Any]:
        answer = asyncio.ensure_future(ask(*args, **kwargs))
        await asyncio.sleep(0)  # the request is out, and its answer is awaited
        assert (await robot.motion.emergency_stop())["is_paused"] is True
        return await answer

    monkeypatch.setattr(games, "request_mission", stop_while_the_robot_answers)
    with pytest.raises(NebiError) as refused:
        await robot.games.start_game(GameType.MOTION_SENSE)
    assert refused.value.code == "ROBOT_PAUSED"
    await asyncio.sleep(0.2)
    assert "/cmd/game/control_req" not in seen.commands, "the start of the game reached the robot"


NOT_NUMBERS = [
    {"height": float("nan")},
    {"height": float("inf")},
    {"ly": float("nan")},
    {"roll": float("inf")},
]


@pytest.mark.asyncio
@pytest.mark.parametrize("axes", NOT_NUMBERS, ids=lambda axes: "{}={}".format(*next(iter(axes.items()))))
async def test_a_value_that_is_not_a_number_is_neither_a_centred_stick_nor_the_height_that_the_robot_has(
    sim, robot, seen, axes
) -> None:
    """A height that is NaN packs as 0.0, a crouch."""
    before = await stopped(sim, robot, seen)
    with pytest.raises(NebiError) as refused:
        robot.motion.set_axes(**axes)
    assert refused.value.code == "ROBOT_PAUSED"
    await asyncio.sleep(0.2)
    seen.assert_nothing_reached_the_robot(sim, stand_bit=before.stand_up_fold, height=before.height)
    assert robot.motion.joystick.height == pytest.approx(before.height)


@pytest.mark.asyncio
async def test_a_stop_that_waits_for_the_robot_refuses_too(sim, robot) -> None:
    sim.simulate_link_drop(duration_sec=1.05)
    await wait_until(lambda: not robot.connected)
    assert "as soon as it is connected again" in (await robot.motion.emergency_stop())["hint"]
    assert robot.motion.stop_waits

    for ask in (robot.motion.jump, lambda: robot.motion.stand(force=True)):
        with pytest.raises(NebiError) as refused:
            await ask()
        assert refused.value.code == "ROBOT_PAUSED"

    assert (await robot.motion.resume())["is_paused"] is None  # it takes the stop back
    assert not robot.motion.may_be_paused
    await wait_until(lambda: robot.connected, timeout=15.0)
    await robot.motion.jump()
