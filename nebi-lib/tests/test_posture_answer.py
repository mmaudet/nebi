"""The answer to "is the robot seated or standing?": bit 59 of the first heartbeat is the answer of the person who connected
(https://github.com/mmaudet/nebi/issues/124).

The simulator's address has no latch, so the tests that need one give it one with PYNEBI_LATCH_FORCE_KEY, as the address of a
robot has, and a latch file in the folder of the test: neither the file nor the folder of the user is read or written. A robot
that "something else" changed is one whose posture the test sets and that has seen no joystick word since (`simulate_restart`):
the simulator obeys a word at once, so a robot that an app changed with words would obey the first heartbeat before the first
report reaches the client, and the report would agree with it (see `test_first_heartbeat.py`)."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from nebi.client import AsyncNebiClient
from nebi.first_heartbeat import (
    FirstHeartbeat,
    PauseSource,
    PostureDefault,
    first_heartbeat,
    first_report_warning,
    posture_default,
    unanswered_warning,
    warn_unanswered,
)
from nebi.latch import BIT59, LatchRead, LatchSource, PostureAnswer, answered, latch_file, read_latch
from nebi.simulator import MockNebiRobot
from nebi.transport.ucp import UcpClient
from nebi.types import ConnectionFlow, JoystickState, RobotPostureState, usual_host

KEY = "robot-under-test"
TARGET = "192.0.2.5:9007"  # a documentation address (RFC 5737)
OTHER_ROBOT = "192.0.2.20"
HEARTBEAT_LOG = "nebi.first_heartbeat"
NEW_SESSION = "bit 58 at 0 (not paused), a new session starts with no pause"
SEATED, STANDING = PostureAnswer.SEATED, PostureAnswer.STANDING


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """The latch file is in the folder of the test, and no robot has a latch key unless the test gives it one."""
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))
    monkeypatch.delenv("PYNEBI_LATCH_FORCE_KEY", raising=False)
    return tmp_path / "latch.json"


@pytest.fixture()
async def sim() -> AsyncIterator[MockNebiRobot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        yield sim
    finally:
        await sim.stop()


async def wait_until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


async def next_session(sim: MockNebiRobot, robot: AsyncNebiClient, previous: FirstHeartbeat | None) -> FirstHeartbeat:
    """Drop the link for longer than the heartbeat timeout, wait until the client has reconnected, and return the facts of the
    first heartbeat of that new session (told from `previous` by identity: two sessions can have the same facts)."""

    def is_new() -> bool:
        facts = robot.first_heartbeat
        return robot.connected and facts is not None and facts is not previous

    sim.simulate_link_drop(duration_sec=1.05)
    await wait_until(lambda: not robot.connected)
    await wait_until(is_new, timeout=15.0)
    facts = robot.first_heartbeat
    assert facts is not None
    return facts


def write_latch(path: Path, **entries: tuple[bool, float | None]) -> None:
    """A latch file with one entry per keyword: its bit 59, and the time that it was saved at (None: no time)."""
    robots = {
        key: {"stand_up_fold": fold, **({} if saved is None else {"saved_at": saved})} for key, (fold, saved) in entries.items()
    }
    path.write_text(json.dumps({"robots": robots}))


def text_of(path: Path) -> str:
    return path.read_text()


def is_there(path: Path) -> bool:
    return path.exists()


def entry_of(path: Path, key: str) -> dict[str, Any]:
    entry: dict[str, Any] = json.loads(path.read_text())["robots"][key]
    return entry


def watch_words(sim: MockNebiRobot) -> list[JoystickState]:
    """Every joystick word that the simulator receives from now on (a session with no stream sends only heartbeats)."""
    words: list[JoystickState] = []
    take = sim.apply_joystick_state

    def watched(state: JoystickState, **kwargs: Any) -> None:
        words.append(state)
        take(state, **kwargs)

    sim.apply_joystick_state = watched  # type: ignore[method-assign]
    return words


async def answered_session(sim: MockNebiRobot, answer: PostureAnswer | None, **kwargs: Any) -> AsyncNebiClient:
    """A client that is told the answer and then connected the way `nebi tools status` connects: no joystick stream and no video,
    so it sends heartbeats only."""
    robot = AsyncNebiClient(**sim.client_kwargs(), **{"auto_reconnect": False, **kwargs})
    robot.note_posture_answer(answer)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    return robot


def changed_from_outside(sim: MockNebiRobot, *, folded: bool) -> None:
    """A robot that a button of its own folded or stood up: the simulator is told its posture and has seen no word since."""
    sim.posture_state = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    sim.simulate_restart()


def heartbeat_records(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == HEARTBEAT_LOG and r.levelno == level]


# --- the answer and the facts -----------------------------------------------------------------------------------------------


def test_an_answer_is_bit_59_at_1_for_seated_and_at_0_for_standing_and_a_stored_value_gives_it_back() -> None:
    assert (SEATED.stand_up_fold, STANDING.stand_up_fold) == (True, False)
    assert (PostureAnswer.for_latch(True), PostureAnswer.for_latch(False)) == (SEATED, STANDING)
    assert (PostureAnswer("seated"), PostureAnswer("standing")) == (SEATED, STANDING)
    assert answered(KEY, SEATED) == LatchRead(KEY, LatchSource.ANSWER, True, KEY, None)
    assert answered(KEY, STANDING).apply(BIT59) == 0 and answered(KEY, SEATED).apply(0) == BIT59
    assert answered(None, STANDING) == LatchRead(None, LatchSource.ANSWER, False, None, None)  # nothing to save it under


@pytest.mark.parametrize(
    ("answer", "bit", "meaning"),
    [pytest.param(SEATED, 1, "fold", id="seated"), pytest.param(STANDING, 0, "stand", id="standing")],
)
def test_the_facts_of_an_answer_say_that_bit_59_came_from_the_person_and_that_it_is_saved_as_the_entry(
    answer: PostureAnswer, bit: int, meaning: str
) -> None:
    latch = answered(KEY, answer)

    facts = first_heartbeat(latch.apply(0), latch, target=TARGET, now=1000.0)

    assert facts == FirstHeartbeat(
        target=TARGET,
        bit_59=bit,
        bit_58=0,
        latch_key=KEY,
        latch_source=LatchSource.ANSWER,
        latch_entry=KEY,
        latch_age_s=None,
        pause_source=PauseSource.NEW_SESSION,
        kept_stop=None,
    )
    assert facts.to_dict()["latch_source"] == "answer"
    assert facts.line() == (
        f"First heartbeat to 192.0.2.5:9007: bit 59 at {bit} ({meaning}), the answer of the person who connected ({answer}), "
        f"saved as the entry of robot-under-test; {NEW_SESSION}"
    )


def test_the_facts_of_an_answer_for_an_address_that_keeps_no_latch_say_that_it_is_not_saved() -> None:
    latch = answered(None, SEATED)

    facts = first_heartbeat(latch.apply(0), latch, target="127.0.0.1:9007", now=1000.0)

    assert (facts.latch_key, facts.latch_source, facts.latch_entry, facts.bit_59) == (None, "answer", None, 1)
    assert facts.line() == (
        "First heartbeat to 127.0.0.1:9007: bit 59 at 1 (fold), the answer of the person who connected (seated), not saved: "
        f"no latch is kept for a loopback address or the simulator; {NEW_SESSION}"
    )


@pytest.mark.parametrize(
    ("key", "answer", "state", "bit", "report", "sent", "meaning"),
    [
        pytest.param(KEY, SEATED, RobotPostureState.BALANCING, 1, "BALANCING", "fold", "seated", id="seated, standing robot"),
        pytest.param(KEY, STANDING, RobotPostureState.FOLDED, 0, "FOLDED", "stand", "standing", id="standing, folded robot"),
        pytest.param(None, SEATED, RobotPostureState.BALANCING, 1, "BALANCING", "fold", "seated", id="no key, seated"),
    ],
)
def test_the_warning_of_a_first_report_that_differs_from_an_answer_says_that_the_answer_may_have_been_wrong(
    key: str | None, answer: PostureAnswer, state: RobotPostureState, bit: int, report: str, sent: str, meaning: str
) -> None:
    latch = answered(key, answer)
    facts = first_heartbeat(latch.apply(0), latch, target=TARGET)

    assert first_report_warning(facts, state) == (
        f"The first posture report of this session from 192.0.2.5:9007 says {report}, but the heartbeats carried bit 59 at {bit} "
        f"({sent}). Bit 59 was the answer of the person who connected ({meaning}): the answer may have been wrong, or the robot "
        "may have changed since it was given. This warning changes no bit and sends nothing."
    )


@pytest.mark.parametrize(
    ("answer", "state"),
    [(SEATED, RobotPostureState.FOLDED), (STANDING, RobotPostureState.BALANCING), (SEATED, RobotPostureState.MOTOR_RESET)],
)
def test_a_first_report_that_agrees_with_an_answer_or_says_nothing_of_it_gives_no_warning(
    answer: PostureAnswer, state: RobotPostureState
) -> None:
    latch = answered(KEY, answer)

    assert first_report_warning(first_heartbeat(latch.apply(0), latch, target=TARGET), state) is None


# --- the session that carries it --------------------------------------------------------------------------------------------


async def test_the_first_heartbeat_carries_the_answer_and_not_the_latch_and_the_store_keeps_it(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})  # the latch says standing: the person says seated
    words = watch_words(sim)
    before = time.time()

    robot = await answered_session(sim, SEATED)
    try:
        await wait_until(lambda: len(words) > 3)  # the heartbeats of a session that sends no frame
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    assert facts is not None
    assert (facts.bit_59, facts.latch_key, facts.latch_source, facts.latch_entry, facts.latch_age_s) == (
        1,
        KEY,
        "answer",
        KEY,
        None,
    )
    assert all(word.stand_up_fold is True for word in words)  # from the first one on: nothing of the latch was sent
    saved = entry_of(nothing_of_the_user_is_used, KEY)
    assert saved["stand_up_fold"] is True and before <= saved["saved_at"] <= time.time()  # the last value that nebi sent
    assert read_latch(KEY) == LatchRead(KEY, LatchSource.OWN, True, KEY, saved["saved_at"])


async def test_with_no_answer_the_latch_is_sent_and_the_store_is_left_as_it_was(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (True, 1.0)})
    written = text_of(nothing_of_the_user_is_used)
    words = watch_words(sim)

    robot = await answered_session(sim, None)
    try:
        await wait_until(lambda: len(words) > 3)
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    assert facts is not None and (facts.bit_59, facts.latch_source) == (1, "own")
    assert all(word.stand_up_fold is True for word in words)
    assert text_of(nothing_of_the_user_is_used) == written


async def test_an_answer_for_an_address_that_keeps_no_latch_is_sent_and_written_nowhere(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    words = watch_words(sim)

    robot = await answered_session(sim, SEATED)
    try:
        await wait_until(lambda: len(words) > 3)
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    assert facts is not None and (facts.bit_59, facts.latch_key, facts.latch_source, facts.latch_entry) == (
        1,
        None,
        "answer",
        None,
    )
    assert all(word.stand_up_fold is True for word in words)
    assert not is_there(nothing_of_the_user_is_used)  # no key, no entry
    assert list(home.rglob("*")) == []


async def test_a_session_with_an_answer_writes_the_file_it_was_given_and_nothing_under_a_home_folder(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, tmp_path: Path
) -> None:
    """With a temporary HOME: the entry goes to PYNEBI_LATCH_FILE, and the folder that the user's home would be is empty."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)

    robot = await answered_session(sim, STANDING)
    await robot.close()

    assert entry_of(nothing_of_the_user_is_used, KEY)["stand_up_fold"] is False
    assert list(home.rglob("*")) == []


@pytest.mark.parametrize("keyed", [True, False], ids=["a robot with a key", "an address that keeps no latch"])
async def test_the_joystick_state_starts_from_the_answer_whether_or_not_the_robot_has_a_key(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, keyed: bool
) -> None:
    """The first frame of a joystick stream must carry what the first heartbeat carried: a seated robot that gets bit 59 at 0
    after a heartbeat at 1 is stood up."""
    if keyed:
        monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
        write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})

    robot = await answered_session(sim, SEATED)
    try:
        bit = robot.motion.joystick.stand_up_fold
    finally:
        await robot.close()

    assert bit is True


async def test_the_joystick_state_starts_from_the_latch_when_the_session_has_no_answer(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (True, 1.0)})

    robot = await answered_session(sim, None)
    try:
        bit = robot.motion.joystick.stand_up_fold
    finally:
        await robot.close()

    assert bit is True


async def test_a_reconnect_reads_the_entry_that_the_answer_was_saved_as_and_has_no_answer_of_its_own(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})

    robot = await answered_session(sim, SEATED, auto_reconnect=True, heartbeat_timeout=0.8)
    try:
        first = robot.first_heartbeat
        second = await next_session(sim, robot, first)
    finally:
        await robot.close()

    assert first is not None and (first.latch_source, first.bit_59) == ("answer", 1)
    assert (second.latch_source, second.bit_59, second.latch_entry) == ("own", 1, KEY)  # read from the store, as any reconnect


async def test_a_reconnect_of_a_robot_with_no_key_starts_at_0_as_before_and_does_not_send_the_answer_again(
    sim: MockNebiRobot,
) -> None:
    """With no key there is no entry to start from. The answer was for the session that it was given to: a later one, which the
    person did not answer, must not send a value that may have been overtaken (stood up or folded since) by what nebi did."""
    robot = await answered_session(sim, SEATED, auto_reconnect=True, heartbeat_timeout=0.8)
    try:
        first = robot.first_heartbeat
        second = await next_session(sim, robot, first)
    finally:
        await robot.close()

    assert first is not None and (first.latch_source, first.bit_59) == ("answer", 1)
    assert (second.latch_source, second.bit_59) == ("none", 0)


async def test_an_answer_is_saved_once_the_heartbeat_is_sent_and_not_before(
    monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    """A handshake that fails sent nothing to the robot: the store must not say that it did."""
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("127.0.0.1", 0))
        port = int(free.getsockname()[1])  # nobody listens once this is closed
    client = UcpClient(host="127.0.0.1", port=port)
    client.session.posture_answer = SEATED

    with pytest.raises(TimeoutError):
        await client.connect(timeout=0.4, retries=1)

    assert not is_there(nothing_of_the_user_is_used)
    assert client.session.first_heartbeat is None  # the heartbeat was never announced either


async def test_connect_flow_tells_the_new_client_the_answer_before_it_connects(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})

    robot = await AsyncNebiClient.connect_flow(ConnectionFlow.SIMULATOR, simulator=sim, auto_reconnect=False, posture=SEATED)
    try:
        facts = robot.first_heartbeat
        line = heartbeat_records(caplog, logging.INFO)
    finally:
        await robot.close()

    assert facts is not None and (facts.bit_59, facts.latch_source) == (1, "answer")
    assert line == [
        f"First heartbeat to 127.0.0.1:{robot.ucp_port}: bit 59 at 1 (fold), the answer of the person who connected (seated), "
        f"saved as the entry of robot-under-test; {NEW_SESSION}"
    ]


# --- the four cases of the review of #112, with an answer -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("folded", "latch", "answer"),
    [
        pytest.param(True, False, SEATED, id="A: the app folded it, the latch says standing, seated"),
        pytest.param(False, True, STANDING, id="B: the app stood it, the latch says folded, standing"),
        pytest.param(True, True, SEATED, id="C: folded, the latch agrees, seated"),
        pytest.param(False, False, STANDING, id="D: standing, the latch agrees, standing"),
    ],
)
async def test_the_answer_of_the_person_keeps_a_robot_where_it_is_whatever_the_latch_says(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    folded: bool,
    latch: bool,
    answer: PostureAnswer,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (latch, 1.0)})
    # the app's words: a first one that only sets the baseline, then the fold or the stand that it did
    sim.apply_joystick_state(JoystickState(stand_up_fold=not folded), from_ucp_wire=True)
    sim.apply_joystick_state(JoystickState(stand_up_fold=folded), from_ucp_wire=True)
    posture = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    assert sim.posture_state == posture

    robot = await answered_session(sim, answer)
    try:
        await asyncio.sleep(0.6)
        facts, warning = robot.first_heartbeat, robot.first_report_warning
    finally:
        await robot.close()

    assert sim.posture_state == posture  # not stood up, not folded
    assert facts is not None and (facts.bit_59, facts.latch_source) == (int(folded), "answer")
    assert warning is None


# --- a wrong answer is not refused, and the report says so ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("folded", "answer", "report", "bit", "sent"),
    [
        pytest.param(True, STANDING, "FOLDED", 0, "stand", id="folded, standing"),
        pytest.param(False, SEATED, "BALANCING", 1, "fold", id="standing, seated"),
    ],
)
async def test_a_wrong_answer_is_sent_and_the_first_report_that_differs_is_warned_of_once_and_changes_nothing(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    folded: bool,
    answer: PostureAnswer,
    report: str,
    bit: int,
    sent: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    changed_from_outside(sim, folded=folded)
    posture = sim.posture_state
    words = watch_words(sim)

    robot = await answered_session(sim, answer)
    try:
        await wait_until(lambda: robot.first_report_warning is not None)
        first_warning = robot.first_report_warning
        await asyncio.sleep(0.5)  # a few more reports
    finally:
        await robot.close()

    expected = (
        f"The first posture report of this session from 127.0.0.1:{robot.ucp_port} says {report}, but the heartbeats carried bit "
        f"59 at {bit} ({sent}). Bit 59 was the answer of the person who connected ({answer}): the answer may have been wrong, "
        "or the robot may have changed since it was given. This warning changes no bit and sends nothing."
    )
    assert first_warning == expected == robot.first_report_warning
    assert heartbeat_records(caplog, logging.WARNING) == [expected]
    assert words and all(word.stand_up_fold is bool(bit) for word in words)  # the wrong answer was sent, as it was given
    assert sim.posture_state == posture  # and it moved nothing: the heartbeat was the baseline of this robot
    assert entry_of(nothing_of_the_user_is_used, KEY)["stand_up_fold"] is bool(bit)


# --- what a program that asks the question offers as a default -------------------------------------------------------------


def test_the_default_of_a_robot_with_an_entry_of_its_own_is_that_entry_with_its_age() -> None:
    write = {"192.0.2.10": (True, 1000.0), OTHER_ROBOT: (False, 8000.0)}  # the latest is not the one of this robot

    assert _default("192.0.2.10", write, now=8500.0) == PostureDefault(
        key="192.0.2.10",
        source=LatchSource.OWN,
        entry="192.0.2.10",
        age_s=7500.0,
        answer=SEATED,
        words="the last value nebi sent to 192.0.2.10, saved 2 h 5 min ago",
    )


def test_the_default_of_a_robot_with_no_entry_of_its_own_is_the_latest_entry_and_says_that_it_is_borrowed() -> None:
    write = {OTHER_ROBOT: (False, 910.0), "192.0.2.30": (True, 100.0)}

    assert _default("192.0.2.10", write, now=1000.0) == PostureDefault(
        key="192.0.2.10",
        source=LatchSource.BORROWED,
        entry=OTHER_ROBOT,
        age_s=90.0,
        answer=STANDING,
        words="borrowed from the entry of 192.0.2.20, the latest one, saved 1 min 30 s ago, as there is none for 192.0.2.10",
    )


def test_the_default_of_a_robot_when_the_store_has_no_entry_at_all_offers_nothing() -> None:
    assert _default("192.0.2.10", {}, now=1000.0) == PostureDefault(
        key="192.0.2.10",
        source=LatchSource.NONE,
        entry=None,
        age_s=None,
        answer=None,
        words="the latch has no entry for 192.0.2.10, nor for any other robot, so it starts at 0",
    )


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_the_default_of_an_address_that_keeps_no_latch_offers_nothing_even_if_the_store_has_entries(host: str) -> None:
    assert _default(host, {OTHER_ROBOT: (True, 990.0)}, now=1000.0) == PostureDefault(
        key=None,
        source=LatchSource.NONE,
        entry=None,
        age_s=None,
        answer=None,
        words="no latch is kept for a loopback address or the simulator, so it starts at 0",
    )


@pytest.mark.parametrize("host", [None, "", "  "])
def test_the_default_of_an_address_that_is_not_known_yet_is_the_latest_entry_and_says_that_the_robot_may_be_another(
    host: str | None,
) -> None:
    write = {OTHER_ROBOT: (True, 940.0)}

    assert _default(host, write, now=1000.0) == PostureDefault(
        key=None,
        source=LatchSource.BORROWED,
        entry=OTHER_ROBOT,
        age_s=60.0,
        answer=SEATED,
        words=(
            "borrowed from the entry of 192.0.2.20, the latest one, saved 1 min 0 s ago, "
            "as there is none for the robot that answers"
        ),
    )
    assert _default(host, {}, now=1000.0).answer is None


@pytest.mark.parametrize(
    ("flow", "host"),
    [
        pytest.param("softap", "192.168.7.1", id="the hotspot"),
        pytest.param("ble_bootstrap", "192.168.7.1", id="Bluetooth, which ends on the hotspot"),
        pytest.param(ConnectionFlow.SOFTAP, "192.168.7.1", id="the flow as the enum"),
        pytest.param(" USB_NCM ", "192.168.123.1", id="the USB-C cable, as it is typed"),
        pytest.param("lan_sta", "", id="a search of the network has no address yet"),
        pytest.param("auto", "", id="nor has a search of everything"),
        pytest.param("simulator", "", id="nor has the simulator"),
        pytest.param("", "", id="nor has nothing"),
    ],
)
def test_the_usual_host_of_a_flow_is_where_it_connects_when_its_request_names_no_address(
    flow: str | ConnectionFlow, host: str
) -> None:
    assert usual_host(flow) == host


def test_the_default_reads_the_store_and_nothing_else_and_changes_nothing(
    nothing_of_the_user_is_used: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    write_latch(nothing_of_the_user_is_used, **{"192.0.2.10": (True, 1000.0)})
    written = nothing_of_the_user_is_used.read_text()

    posture_default("192.0.2.10", now=2000.0)
    posture_default(None, now=2000.0)

    assert nothing_of_the_user_is_used.read_text() == written
    assert list(home.rglob("*")) == []


def _default(host: str | None, entries: dict[str, tuple[bool, float]], *, now: float) -> PostureDefault:
    """The default for `host` with a latch file that has `entries` (saved at the second that each one says)."""
    write_latch(latch_file(), **entries)
    return posture_default(host, now=now)


# --- what a program says when nobody answered -------------------------------------------------------------------------------


UNANSWERED = (
    "Nobody said whether the robot is seated or standing, so the first heartbeat to 192.0.2.5:9007 carried bit 59 at {bit} "
    "({meaning}): {latch}. If the robot is not {posture} now, that heartbeat may stand it up or fold it (not checked on an "
    "LZ100, https://github.com/mmaudet/nebi/issues/10). Say it the way this program says it."
)


@pytest.mark.parametrize(
    ("latch", "bit", "meaning", "posture", "words"),
    [
        pytest.param(
            LatchRead(KEY, LatchSource.OWN, True, KEY, 1000.0),
            1,
            "fold",
            "seated",
            "the last value nebi sent to robot-under-test, saved 2 h 5 min ago",
            id="own entry",
        ),
        pytest.param(
            LatchRead(KEY, LatchSource.BORROWED, False, OTHER_ROBOT, 1000.0),
            0,
            "stand",
            "standing",
            "borrowed from the entry of 192.0.2.20, the latest one, saved 2 h 5 min ago, as there is none for robot-under-test",
            id="borrowed",
        ),
        pytest.param(
            LatchRead(KEY, LatchSource.NONE, False),
            0,
            "stand",
            "standing",
            "the latch has no entry for robot-under-test, nor for any other robot, so it starts at 0",
            id="no entry",
        ),
        pytest.param(
            LatchRead(None, LatchSource.NONE, False),
            0,
            "stand",
            "standing",
            "no latch is kept for a loopback address or the simulator, so it starts at 0",
            id="no key",
        ),
    ],
)
def test_the_warning_of_a_session_that_nobody_answered_says_the_value_where_it_came_from_and_what_it_can_do(
    latch: LatchRead, bit: int, meaning: str, posture: str, words: str
) -> None:
    facts = first_heartbeat(latch.apply(0), latch, target=TARGET, now=8500.0)

    assert unanswered_warning(facts, say_it="Say it the way this program says it.") == UNANSWERED.format(
        bit=bit, meaning=meaning, posture=posture, latch=words
    )


def test_warn_unanswered_returns_the_text_and_puts_it_in_the_log_of_the_first_heartbeat_at_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    latch = LatchRead(KEY, LatchSource.NONE, False)
    facts = first_heartbeat(latch.apply(0), latch, target=TARGET)

    text = warn_unanswered(facts, say_it="Answer.")

    assert text == unanswered_warning(facts, say_it="Answer.")
    assert heartbeat_records(caplog, logging.WARNING) == [text]
