"""Soft, Sport, docking and undocking are refused until a robot checks them, and nothing is sent to the robot.

Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`) calls bits 56 and 57 of the
joystick word `nav_flag`, a navigation level, where nebi put its speed gear: Soft 0, Standard 1, Sport 2. It lists two
sub-modes of the Pet mission, 0 and 2 (docking), where nebi sent 1 to dock and 2 to undock. None of it was checked on an
LZ100 (https://github.com/mmaudet/nebi/issues/10), so `set_speed_gear`, `return_to_dock` and `undock` refuse
(https://github.com/mmaudet/nebi/issues/122). The tests look at what the robot is sent: the joystick words that the
motion layer hands over, the commands that the client publishes, and the commands that reach the simulator.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
import pytest_asyncio

import nebi.sim.robot as sim_robot
from nebi import AsyncNebiClient, NebiError, SpeedGear
from nebi.domains.motion import DOCK_REFUSAL_REASON, REFUSED_GEARS, SPEED_GEAR_REFUSAL_REASON
from nebi.simulator import MockNebiRobot

STANDARD_OF_THE_SIMULATOR = 2  # the simulator counts Soft 1, Standard 2, Sport 3; on the wire they are 0, 1 and 2


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


class Seen:
    """What leaves the client and what reaches the simulator, from the moment that it is made."""

    def __init__(self, robot: AsyncNebiClient, monkeypatch: pytest.MonkeyPatch) -> None:
        self.words: list[int] = []  # the joystick words that the motion layer hands over: the heartbeats are not among them
        self.commands: list[str] = []  # the commands (`/cmd/...`) that the client publishes on the bus
        self.received: list[str] = []  # the commands that the simulator receives
        session = robot.ucp.session
        hand_over = session.send_joystick_word

        def by_the_session(word: int) -> None:
            self.words.append(word)
            hand_over(word)

        def published(topic: str, _msg: Any) -> None:
            if topic.startswith("/cmd/"):  # the client also asks for the faults by itself: that is a query, not a command
                self.commands.append(topic)

        monkeypatch.setattr(session, "send_joystick_word", by_the_session)
        robot.add_publish_listener(published)
        dispatch = sim_robot.dispatch_app_topic

        def recording(sim: MockNebiRobot, topic: str, msg: Any, seq: int) -> None:
            if topic.startswith("/cmd/"):
                self.received.append(topic)
            dispatch(sim, topic, msg, seq)

        monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)

    def gears(self) -> list[int]:
        """The two bits of the gear in each word, as they are on the wire: Soft 0, Standard 1, Sport 2."""
        return [(word >> 56) & 0b11 for word in self.words]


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
    """A client without the joystick stream: the only word that the motion layer sends is the one that a call sends."""
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    try:
        yield robot
    finally:
        await robot.close()


@pytest.fixture()
def seen(robot: AsyncNebiClient, monkeypatch: pytest.MonkeyPatch) -> Seen:
    return Seen(robot, monkeypatch)


def test_the_reasons_are_in_nebis_words_and_name_mondos_reference() -> None:
    assert SPEED_GEAR_REFUSAL_REASON == (
        "nebi sets the speed gear on two bits of the joystick word that Mondo's reference calls nav_flag, a navigation "
        "level: 0 is off, 1 obstacle avoidance, 2 automatic jumping. Soft would send 0 and Sport 2, and nobody has checked "
        "what an LZ100 does with either, so nebi keeps to Standard, which it sends as 1."
    )
    assert DOCK_REFUSAL_REASON == (
        "Mondo's reference lists two sub-modes of the Pet mission, 0 (idle) and 2 (docking), with no 1, and says nothing of "
        "leaving a dock. nebi's dock would send 1 and its undock 2, which the reference calls docking, and nobody has checked "
        "either on an LZ100 with a base, so nebi sends neither."
    )
    assert {SpeedGear.SOFT, SpeedGear.SPORT} == REFUSED_GEARS


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("gear", "name"),
    [(SpeedGear.SOFT, "soft"), (SpeedGear.SPORT, "sport"), (1, "soft"), (3, "sport")],
    ids=["soft", "sport", "1", "3"],
)
async def test_soft_and_sport_are_refused_with_that_reason_and_nothing_is_sent(sim, robot, seen, gear, name) -> None:
    with pytest.raises(NebiError) as refused:
        await robot.motion.set_speed_gear(gear)

    err = refused.value
    assert err.code == "SPEED_GEAR_UNSUPPORTED"
    assert err.message == SPEED_GEAR_REFUSAL_REASON
    assert (err.stage, err.recoverable, err.details) == ("motion", False, {"gear": name})
    assert "nebi gear standard" in err.hint
    await asyncio.sleep(0.3)  # a word that the call had sent would have arrived by now
    assert seen.words == []
    assert seen.commands == []
    assert robot.motion.joystick.speed_gear == SpeedGear.DEFAULT  # what nebi keeps, and sends in every later word, is untouched
    assert sim.speed_gear == STANDARD_OF_THE_SIMULATOR


@pytest.mark.asyncio
async def test_a_refused_gear_leaves_the_gear_that_was_set(sim, robot, seen) -> None:
    await robot.motion.set_speed_gear(SpeedGear.STANDARD)
    await wait_until(lambda: seen.words)
    seen.words.clear()

    for gear in (SpeedGear.SPORT, SpeedGear.SOFT):
        with pytest.raises(NebiError):
            await robot.motion.set_speed_gear(gear)
    await asyncio.sleep(0.3)
    assert seen.words == []
    assert robot.motion.joystick.speed_gear == SpeedGear.STANDARD
    assert sim.speed_gear == STANDARD_OF_THE_SIMULATOR


@pytest.mark.asyncio
@pytest.mark.parametrize("gear", [SpeedGear.STANDARD, SpeedGear.DEFAULT, 2, 0], ids=["standard", "default", "2", "0"])
async def test_standard_and_default_still_go_out_as_the_standard_gear(sim, robot, seen, gear) -> None:
    await robot.motion.set_speed_gear(gear)

    await wait_until(lambda: seen.words)
    assert set(seen.gears()) == {1}  # Standard on the wire; Default is sent as Standard
    assert robot.motion.joystick.speed_gear == SpeedGear(gear)
    assert sim.speed_gear == STANDARD_OF_THE_SIMULATOR


@pytest.mark.asyncio
async def test_a_number_that_is_no_gear_is_still_a_value_error_and_not_a_refusal(robot) -> None:
    with pytest.raises(ValueError):
        await robot.motion.set_speed_gear(7)


DOCKING: dict[str, Callable[[AsyncNebiClient], Any]] = {
    "dock": lambda robot: robot.motion.return_to_dock(),
    "undock": lambda robot: robot.motion.undock(),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("request_name", ["dock", "undock"])
async def test_docking_and_undocking_are_refused_with_that_reason_and_no_request_is_sent(sim, robot, seen, request_name) -> None:
    mission = (sim.mission_id, sim.sub_mode)

    with pytest.raises(NebiError) as refused:
        await DOCKING[request_name](robot)

    err = refused.value
    assert err.code == "DOCK_UNSUPPORTED"
    assert err.message == DOCK_REFUSAL_REASON
    assert (err.stage, err.recoverable, err.details) == ("motion", False, {"request": request_name})
    assert "charging cable" in err.hint
    await asyncio.sleep(0.3)  # a request that had gone out would have reached the simulator by now
    assert seen.commands == []
    assert seen.received == []
    assert (sim.mission_id, sim.sub_mode) == mission
    assert seen.words == []


@pytest.mark.asyncio
@pytest.mark.parametrize("request_name", ["dock", "undock"])
async def test_a_dock_is_refused_with_its_own_code_while_a_stop_holds_and_the_stop_goes_on(
    sim, robot, seen, request_name
) -> None:
    """Resume would not make the request go out, so the refusal of the dock is the answer, not ROBOT_PAUSED."""
    assert (await robot.motion.emergency_stop())["is_paused"] is True
    seen.commands.clear()
    seen.received.clear()

    with pytest.raises(NebiError) as refused:
        await DOCKING[request_name](robot)

    assert refused.value.code == "DOCK_UNSUPPORTED"
    await asyncio.sleep(0.3)
    assert seen.commands == []
    assert seen.received == []
    assert sim.paused
