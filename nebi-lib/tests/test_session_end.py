"""What the motion layer sends as a session ends: a neutral frame if the session sent a frame, nothing if it sent none.

`nebi tools status` and `nebi tools tap` connect without the joystick stream and without video, and must send no frame of the
motion layer of their own (issue #112). Their session still sends joystick words, because the transport's heartbeats carry a
hold word from the moment the session opens (`UcpEndpointSession.send_heartbeat_probe`), so `MockNebiRobot.last_joystick_ts`
moves for any client, and the hold word is not harmless: it carries bit 59 from the latch and bit 58 at 0
(`docs/protocol/joystick-word.md`). What these tests look at instead is the words that the motion layer hands over
(`send_joystick_word`, or `/cmd/rc/joystick` on the bus when there is no UCP session), and a state that only such a word
carries: a speed gear, which the hold word does not have."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable

import pytest
import pytest_asyncio
from google.protobuf.message import Message

from nebi import AsyncNebiClient
from nebi.domains.motion import MotionController
from nebi.simulator import MockNebiRobot
from nebi.types import ConnectionStage, SpeedGear

NEUTRAL_WORD = 0x0102_0FBE_FA1F_43E8  # sticks centred, Standard gear, no latch, no pause: test_ucp_neutral.py
STANDARD_GEAR_OF_THE_SIMULATOR = 2  # what the hold word of the heartbeats makes it keep; Sport is 3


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


def watch_motion_frames(robot: AsyncNebiClient, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Every joystick word that the motion layer sends from now on, by the UCP session or by the bus. The heartbeats are not."""
    words: list[int] = []
    session = robot.ucp.session
    hand_over = session.send_joystick_word

    def by_the_session(word: int) -> None:
        words.append(word)
        hand_over(word)

    def by_the_bus(topic: str, msg: Message) -> None:
        if topic == "/cmd/rc/joystick":
            words.append(int(msg.data.joystick))  # type: ignore[attr-defined]

    monkeypatch.setattr(session, "send_joystick_word", by_the_session)
    robot.add_publish_listener(by_the_bus)
    return words


@pytest.mark.asyncio
async def test_a_session_that_sent_no_frame_ends_without_one(sim, monkeypatch) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    frames = watch_motion_frames(robot, monkeypatch)
    await asyncio.sleep(0.3)  # the heartbeats go on meanwhile
    assert sim.speed_gear == STANDARD_GEAR_OF_THE_SIMULATOR

    robot.motion.joystick.speed_gear = SpeedGear.SPORT  # set without a frame: only a frame of the motion layer would carry it
    robot.motion.joystick.ly = 0.4
    await robot.close()
    await asyncio.sleep(0.4)  # long enough for a frame sent by close() to arrive

    assert frames == []
    assert sim.speed_gear == STANDARD_GEAR_OF_THE_SIMULATOR
    assert robot.motion.joystick.ly == 0.0  # nothing stale resumes on the next session, frame or not


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [True, False], ids=["with the stream", "with one command"])
async def test_a_session_that_sent_a_frame_ends_with_a_neutral_one(sim, monkeypatch, stream) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    await robot.connect(start_joystick_stream=stream, auto_start_video=False)
    frames = watch_motion_frames(robot, monkeypatch)
    robot.motion.set_axes(ly=0.6)
    await wait_until(lambda: sim.joystick.ly == pytest.approx(0.6, abs=0.05))

    await robot.close()  # at once: the last word that the robot has is the one with the stick pushed, unless close() ends it
    await wait_until(lambda: sim.joystick.ly == 0.0)
    assert frames[-1] == NEUTRAL_WORD


@pytest.mark.asyncio
async def test_a_lost_link_sends_no_frame_when_the_session_sent_none(sim, monkeypatch) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False, heartbeat_timeout=0.8)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    frames = watch_motion_frames(robot, monkeypatch)
    try:
        robot.motion.joystick.ly = 0.4
        sim.simulate_link_drop(duration_sec=1.05)
        await wait_until(lambda: robot.stage == ConnectionStage.ERROR)
        assert frames == []
        assert robot.motion.joystick.ly == 0.0
    finally:
        await robot.close()
    assert frames == []


@pytest.mark.asyncio
async def test_a_lost_link_still_sends_the_neutral_frame_when_the_session_sent_one(sim, monkeypatch) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False, heartbeat_timeout=0.8)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    frames = watch_motion_frames(robot, monkeypatch)
    try:
        robot.motion.set_axes(ly=0.6)
        sim.simulate_link_drop(duration_sec=1.05)
        await wait_until(lambda: robot.stage == ConnectionStage.ERROR)
        assert frames[-1] == NEUTRAL_WORD
    finally:
        await robot.close()


class _Transport:
    """What the motion layer sees of the UCP session: it hands its words over, and that is all."""

    def __init__(self) -> None:
        self.words: list[int] = []

    def send_joystick_word(self, word: int) -> None:
        self.words.append(word)


class _ClosedBus:
    is_open = False

    def subscribe_topic(self, topic, callback):
        return lambda: None


def _motion_layer() -> tuple[MotionController, _Transport]:
    transport = _Transport()
    return MotionController(_ClosedBus(), get_ucp_session=lambda: transport), transport


def test_the_end_of_a_session_sends_a_neutral_frame_only_after_a_frame() -> None:
    motion, transport = _motion_layer()
    motion.joystick.ly = 0.4

    assert motion.neutral_at_session_end() == 0
    assert transport.words == [] and motion.joystick.ly == 0.0

    assert motion.send_joystick_once() > 0  # a frame has been sent: this session has driven, or at least spoken to the robot
    sent = len(transport.words)
    motion.joystick.ly = 0.4
    assert motion.neutral_at_session_end() > 0
    assert len(transport.words) == sent + 1 and transport.words[-1] == NEUTRAL_WORD
    assert motion.joystick.ly == 0.0


def test_the_next_session_starts_again_without_a_frame() -> None:
    motion, transport = _motion_layer()
    motion.send_joystick_once()
    motion.neutral_at_session_end()
    sent = len(transport.words)

    motion.reset_session_state()  # a new session: the client does this as it connects
    assert motion.neutral_at_session_end() == 0
    assert len(transport.words) == sent
