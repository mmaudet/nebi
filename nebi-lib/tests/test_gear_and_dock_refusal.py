"""Soft, Sport, docking and undocking are refused until a robot checks them, and nothing is sent to the robot.

Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`) names bits 56 and 57 of the
joystick word `nav_flag`, where nebi put its speed gear: Soft 0, Standard 1, Sport 2. It lists no sub-mode 1 for the Pet
mission and gives 2 to the docking, where nebi sent 1 to dock and 2 to undock. None of it was checked on an LZ100
(https://github.com/mmaudet/nebi/issues/10), so `set_speed_gear` refuses Soft and Sport, and the mission request refuses
the Pet sub-modes 1 and 2, whoever asks: `return_to_dock`, `undock`, `set_mission` and `request_mission`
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
from nebi import AsyncNebiClient, MissionId, NebiError, PetSubMode, SpeedGear
from nebi.domains._mission import request_mission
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


def test_the_reasons_say_what_nebi_sends_and_name_mondos_reference() -> None:
    assert SPEED_GEAR_REFUSAL_REASON == (
        "nebi puts its speed gear on bits 56 and 57 of the joystick word: Soft would send 0 there and Sport 2. Mondo's "
        "reference names those two bits nav_flag and puts the speed gear on bits 54 and 55, so the robot may read a 0 or a 2 "
        "as a navigation setting and not as a gear, and nobody has checked on an LZ100 what it does with either. nebi keeps "
        "to Standard, which it sends as 1."
    )
    assert DOCK_REFUSAL_REASON == (
        "A dock would send the Pet mission with sub-mode 1 and an undock with sub-mode 2. Mondo's reference lists no "
        "sub-mode 1 for that mission and gives 2 to the docking, so an undock could send a robot that is off its base back "
        "to it, and the reference does not say how to leave a base. Nobody has checked either request on an LZ100 with a "
        "base."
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


PET = int(MissionId.PET)
DOCKING_SUB_MODES = {"dock": 1, "undock": 2}  # the Pet sub-modes that nebi's dock and undock would send

# Every way that the library offers to send the Pet mission with sub-mode 1 or 2: what it asks for, and how it is asked.
DOCKING: dict[str, tuple[str, Callable[[AsyncNebiClient], Any]]] = {
    "return_to_dock": ("dock", lambda robot: robot.motion.return_to_dock()),
    "undock": ("undock", lambda robot: robot.motion.undock()),
    "set_mission with the name of the dock": ("dock", lambda robot: robot.motion.set_mission(MissionId.PET, PetSubMode.DOCK)),
    "set_mission with the number 2": ("undock", lambda robot: robot.motion.set_mission(3, 2)),
    "request_mission with the number 1": ("dock", lambda robot: request_mission(robot.bus, PET, 1)),
    "request_mission with the name of the undock": (
        "undock",
        lambda robot: request_mission(robot.bus, PET, PetSubMode.UNDOCK),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize(("request_name", "ask"), list(DOCKING.values()), ids=list(DOCKING))
async def test_docking_and_undocking_are_refused_with_that_reason_and_no_request_is_sent(
    sim, robot, seen, request_name, ask
) -> None:
    mission = (sim.mission_id, sim.sub_mode)

    with pytest.raises(NebiError) as refused:
        await ask(robot)

    err = refused.value
    assert err.code == "DOCK_UNSUPPORTED"
    assert err.message == DOCK_REFUSAL_REASON
    assert (err.stage, err.recoverable) == ("motion", False)
    assert err.details == {"request": request_name, "mission_id": 3, "sub_mode": DOCKING_SUB_MODES[request_name]}
    assert "charging cable" in err.hint and "`--force`" in err.hint
    await asyncio.sleep(0.3)  # a request that had gone out would have reached the simulator by now
    assert seen.commands == []
    assert seen.received == []
    assert (sim.mission_id, sim.sub_mode) == mission
    assert seen.words == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("request_name", "ask"), list(DOCKING.values()), ids=list(DOCKING))
async def test_a_dock_is_refused_with_its_own_code_while_a_stop_holds_and_the_stop_goes_on(
    sim, robot, seen, request_name, ask
) -> None:
    """Resume would not make the request go out, so the refusal of the dock is the answer, not ROBOT_PAUSED."""
    assert (await robot.motion.emergency_stop())["is_paused"] is True
    seen.commands.clear()
    seen.received.clear()

    with pytest.raises(NebiError) as refused:
        await ask(robot)

    assert refused.value.code == "DOCK_UNSUPPORTED"
    assert refused.value.details["request"] == request_name
    await asyncio.sleep(0.3)
    assert seen.commands == []
    assert seen.received == []
    assert sim.paused


@pytest.mark.asyncio
async def test_the_pet_mission_with_sub_mode_0_still_goes_out_and_is_the_only_pet_request_that_does(sim, robot, seen) -> None:
    await robot.motion.start_companion_mode()
    await robot.motion.set_mission(MissionId.PET, PetSubMode.COMPANION)
    await request_mission(robot.bus, PET, 0)

    assert seen.received == ["/cmd/mission/request"] * 3
    assert (sim.mission_id, sim.sub_mode) == (3, 0)


@pytest.mark.asyncio
@pytest.mark.parametrize("sub_mode", [1, 2])
async def test_a_sub_mode_of_another_mission_is_not_taken_for_a_dock(sim, robot, seen, sub_mode) -> None:
    """1 and 2 are game numbers too: only the Pet mission is refused."""
    await request_mission(robot.bus, int(MissionId.GAME), sub_mode)

    assert seen.received == ["/cmd/mission/request"]
    assert (sim.mission_id, sim.sub_mode) == (int(MissionId.GAME), sub_mode)
