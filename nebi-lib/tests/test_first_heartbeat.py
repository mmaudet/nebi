"""What the first heartbeat of a session sends and where it comes from (https://github.com/mmaudet/nebi/issues/123).

The simulator's address has no latch, so the tests that need one give it one with PYNEBI_LATCH_FORCE_KEY, as the address of a
robot has, and a latch file in the folder of the test: neither the file nor the folder of the user is read or written. The
simulator obeys a joystick word at once: the robot that a test changes "from outside" is told its posture and has seen no word
(`simulate_restart`), so that the first word of the session, which is a baseline, moves nothing. A robot that an app changed by
words would obey the first heartbeat before the client reads its first report, and the report would agree with it
(`test_an_app_that_changed_the_robot_by_words...`)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from nebi.client import AsyncNebiClient
from nebi.first_heartbeat import (
    FirstHeartbeat,
    KeptStop,
    PauseSource,
    first_heartbeat,
    first_report_warning,
    shown_on_stderr,
)
from nebi.latch import BIT59, LatchRead, LatchSource, latch_for_posture, load_latch, read_latch
from nebi.simulator import MockNebiRobot
from nebi.types import ConnectionFlow, JoystickState, RobotPostureState

KEY = "robot-under-test"
TARGET = "192.0.2.5:9007"  # a documentation address (RFC 5737)
OTHER_ROBOT = "192.0.2.20"
HEARTBEAT_LOG = "nebi.first_heartbeat"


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
    first heartbeat of that new session. Two sessions can have the same facts, so the new one is told from `previous` by
    identity."""

    def is_new() -> bool:
        facts = robot.first_heartbeat
        return robot.connected and facts is not None and facts is not previous

    sim.simulate_link_drop(duration_sec=1.05)
    await wait_until(lambda: not robot.connected)
    await wait_until(is_new, timeout=15.0)
    facts = robot.first_heartbeat
    assert facts is not None
    return facts


def text_of(path: Path) -> str:
    return path.read_text()


def write_latch(path: Path, **entries: tuple[bool, float | None]) -> None:
    """A latch file with one entry per keyword: its bit 59, and the time that it was saved at (None: no time)."""
    robots = {
        key: {"stand_up_fold": fold, **({} if saved is None else {"saved_at": saved})} for key, (fold, saved) in entries.items()
    }
    path.write_text(json.dumps({"robots": robots}))


def watch_words(sim: MockNebiRobot) -> list[JoystickState]:
    """Every joystick word that the simulator receives from now on (a session with no stream sends only heartbeats)."""
    words: list[JoystickState] = []
    take = sim.apply_joystick_state

    def watched(state: JoystickState, **kwargs: Any) -> None:
        words.append(state)
        take(state, **kwargs)

    sim.apply_joystick_state = watched  # type: ignore[method-assign]
    return words


async def session(sim: MockNebiRobot, **kwargs: Any) -> AsyncNebiClient:
    """A client connected the way `nebi tools status` connects: no joystick stream and no video, so it sends heartbeats only."""
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False, **kwargs)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    return robot


def heartbeat_records(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == HEARTBEAT_LOG and r.levelno == level]


# --- the facts, for each source of bit 59 ----------------------------------------------------------------------------------


def test_the_facts_of_an_entry_of_the_robots_own_with_its_age_and_the_two_bits() -> None:
    latch = LatchRead(KEY, LatchSource.OWN, True, KEY, 1000.0)

    facts = first_heartbeat(BIT59, latch, target=TARGET, now=8500.0)

    assert facts == FirstHeartbeat(
        target=TARGET,
        bit_59=1,
        bit_58=0,
        latch_key=KEY,
        latch_source=LatchSource.OWN,
        latch_entry=KEY,
        latch_age_s=7500.0,
        pause_source=PauseSource.NEW_SESSION,
        kept_stop=None,
    )
    assert facts.line() == (
        "First heartbeat to 192.0.2.5:9007: bit 59 at 1 (fold), the last value nebi sent to robot-under-test, saved 2 h 5 min "
        "ago; bit 58 at 0 (not paused), a new session starts with no pause"
    )


def test_the_facts_of_an_entry_borrowed_from_another_robot() -> None:
    latch = LatchRead(KEY, LatchSource.BORROWED, True, OTHER_ROBOT, 910.0)

    facts = first_heartbeat(BIT59, latch, target=TARGET, now=1000.0)

    assert (facts.bit_59, facts.latch_key, facts.latch_source, facts.latch_entry, facts.latch_age_s) == (
        1,
        KEY,
        "borrowed",
        "192.0.2.20",
        90.0,
    )
    assert facts.describe() == (
        "bit 59 at 1 (fold), borrowed from the entry of 192.0.2.20, the latest one, saved 1 min 30 s ago, "
        "as there is none for robot-under-test; bit 58 at 0 (not paused), a new session starts with no pause"
    )


def test_the_facts_of_a_robot_with_no_entry_at_all_start_at_0() -> None:
    facts = first_heartbeat(0, LatchRead(KEY, LatchSource.NONE, False), target=TARGET, now=1000.0)

    assert (facts.bit_59, facts.latch_source, facts.latch_entry, facts.latch_age_s) == (0, "none", None, None)
    assert facts.describe() == (
        "bit 59 at 0 (stand), the latch has no entry for robot-under-test, nor for any other robot, so it starts at 0; "
        "bit 58 at 0 (not paused), a new session starts with no pause"
    )


def test_the_facts_of_an_address_that_keeps_no_latch() -> None:
    facts = first_heartbeat(0, LatchRead(None, LatchSource.NONE, False), target="127.0.0.1:9007", now=1000.0)

    assert (facts.latch_key, facts.latch_source, facts.bit_59) == (None, "none", 0)
    assert facts.describe() == (
        "bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, so it starts at 0; "
        "bit 58 at 0 (not paused), a new session starts with no pause"
    )


def test_the_two_bits_are_read_from_the_word_that_is_sent_and_a_pause_kept_by_the_client_is_said_so() -> None:
    word = BIT59 | (1 << 58)
    latch = LatchRead(KEY, LatchSource.OWN, True, KEY, 10.0)

    facts = first_heartbeat(word, latch, target=TARGET, pause_source=PauseSource.KEPT_BY_CLIENT, now=10.0)

    assert (facts.bit_59, facts.bit_58, facts.pause_source) == (1, 1, "kept_by_client")
    assert facts.describe().endswith("bit 58 at 1 (paused), the pause of this client, which it keeps when it reconnects")


def test_a_stop_that_the_program_keeps_is_said_after_the_two_bits_as_waiting_and_then_as_sent() -> None:
    latch = LatchRead(None, LatchSource.NONE, False)
    bits = "bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, so it starts at 0; bit 58 at 0"

    waiting = first_heartbeat(0, latch, target=TARGET, kept_stop=KeptStop.WAITING)
    sent = first_heartbeat(0, latch, target=TARGET, kept_stop=KeptStop.SENT)
    none = first_heartbeat(0, latch, target=TARGET)

    assert (waiting.kept_stop, sent.kept_stop, none.kept_stop) == ("waiting", "sent", None)
    assert waiting.describe() == (
        f"{bits} (not paused), a new session starts with no pause; "
        "a stop that this program keeps goes out once the session is up, if it is meant for this robot"
    )
    assert sent.describe() == (
        f"{bits} (not paused), a new session starts with no pause; "
        "a stop that this program kept for this robot went out after this heartbeat"
    )
    assert "stop" not in none.describe()


@pytest.mark.parametrize(
    ("seconds", "said"),
    [
        (0.0, "0 s ago"),
        (59.9, "59 s ago"),
        (90.0, "1 min 30 s ago"),
        (7500.0, "2 h 5 min ago"),
        (200000.0, "2 d 7 h ago"),
    ],
)
def test_the_age_of_an_entry_is_said_in_the_unit_that_fits(seconds: float, said: str) -> None:
    facts = first_heartbeat(0, LatchRead(KEY, LatchSource.OWN, False, KEY, 100.0), target=TARGET, now=100.0 + seconds)

    assert facts.latch_age_s == round(seconds, 1)
    assert f"saved {said};" in facts.describe()


def test_an_entry_with_no_time_or_a_time_in_the_future_has_no_age_or_an_age_of_0() -> None:
    no_time = first_heartbeat(0, LatchRead(KEY, LatchSource.OWN, False, KEY, None), target=TARGET, now=100.0)
    future = first_heartbeat(0, LatchRead(KEY, LatchSource.OWN, False, KEY, 500.0), target=TARGET, now=100.0)

    assert no_time.latch_age_s is None and ", saved at an unknown time;" in no_time.describe()
    assert future.latch_age_s == 0.0


def test_the_facts_are_json_with_the_sentence_and_the_sources_are_plain_words() -> None:
    latch = LatchRead(KEY, LatchSource.OWN, True, KEY, 1000.0)

    facts = first_heartbeat(BIT59, latch, target=TARGET, now=1090.0)
    with_stop = first_heartbeat(BIT59, latch, target=TARGET, now=1090.0, kept_stop=KeptStop.SENT)

    assert json.loads(json.dumps(facts.to_dict())) == {
        "target": "192.0.2.5:9007",
        "bit_59": 1,
        "bit_58": 0,
        "latch_key": "robot-under-test",
        "latch_source": "own",
        "latch_entry": "robot-under-test",
        "latch_age_s": 90.0,
        "pause_source": "new_session",
        "kept_stop": None,
        "line": facts.line(),
    }
    assert json.loads(json.dumps(with_stop.to_dict()))["kept_stop"] == "sent"


# --- what the latch gives, and where the value comes from ------------------------------------------------------------------


def test_read_latch_says_own_for_the_key_that_has_an_entry_borrowed_for_one_that_has_not_and_none_without_entries(
    nothing_of_the_user_is_used: Path,
) -> None:
    latch_file = nothing_of_the_user_is_used
    assert read_latch(KEY) == LatchRead(KEY, LatchSource.NONE, False)  # no file at all

    write_latch(latch_file, older=(True, 100.0), latest=(False, 300.0), **{KEY: (True, 200.0)})
    assert read_latch(KEY) == LatchRead(KEY, LatchSource.OWN, True, KEY, 200.0)
    assert read_latch("someone-else") == LatchRead("someone-else", LatchSource.BORROWED, False, "latest", 300.0)

    assert read_latch(None) == LatchRead(None, LatchSource.NONE, False)  # no key: no latch, whatever the file holds


def test_the_sources_of_a_latch_read_are_the_words_that_the_facts_and_the_json_have() -> None:
    assert [source.value for source in LatchSource] == ["own", "borrowed", "none", "answer"]
    assert [source.value for source in PauseSource] == ["new_session", "kept_by_client"]
    assert [state.value for state in KeptStop] == ["waiting", "sent"]


def test_an_entry_without_a_usable_time_has_none_and_still_gives_its_value(nothing_of_the_user_is_used: Path) -> None:
    latch_file = nothing_of_the_user_is_used
    write_latch(latch_file, **{KEY: (True, None)})
    assert read_latch(KEY) == LatchRead(KEY, LatchSource.OWN, True, KEY, None)

    latch_file.write_text(json.dumps({"robots": {KEY: {"stand_up_fold": True, "saved_at": "yesterday"}}}))
    assert read_latch(KEY) == LatchRead(KEY, LatchSource.OWN, True, KEY, None)


def test_load_latch_gives_the_value_of_the_read_and_the_read_puts_it_into_a_word(nothing_of_the_user_is_used: Path) -> None:
    write_latch(nothing_of_the_user_is_used, **{KEY: (True, 200.0)}, latest=(False, 300.0))

    assert load_latch(KEY) is True
    assert load_latch("someone-else") is False  # borrowed from the entry that was saved last
    assert load_latch(None) is False
    assert read_latch(KEY).apply(0) == BIT59
    assert read_latch("someone-else").apply(BIT59) == 0
    assert read_latch(None).apply(BIT59) == 0


@pytest.mark.parametrize(
    ("state", "latch"),
    [
        pytest.param(RobotPostureState.FOLDED, True, id="folded is a fold"),
        pytest.param(RobotPostureState.BALANCING, False, id="balancing is a stand"),
        pytest.param(RobotPostureState.MOTOR_RESET, None, id="motor reset says nothing"),
        pytest.param(RobotPostureState.JOINT_POS_CTRL, None, id="joint position control says nothing"),
        pytest.param(RobotPostureState.JUMPING, None, id="jumping says nothing"),
        pytest.param(-1, None, id="a state that nebi does not know says nothing"),
    ],
)
def test_a_posture_report_agrees_with_fold_for_folded_with_stand_for_balancing_and_with_nothing_else(
    state: int, latch: bool | None
) -> None:
    assert latch_for_posture(state) is latch


# --- the client says them at each connection -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param({KEY: (True, -7500.0)}, (1, "own", KEY, 7500.0), id="own entry, fold, saved 2 h ago"),
        pytest.param({KEY: (False, -30.0)}, (0, "own", KEY, 30.0), id="own entry, stand"),
        pytest.param({"another-robot": (True, -600.0)}, (1, "borrowed", "another-robot", 600.0), id="borrowed"),
        pytest.param({}, (0, "none", None, None), id="none"),
    ],
)
async def test_a_client_has_the_facts_of_its_first_heartbeat_and_they_are_what_the_robot_received(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    entries: dict[str, tuple[bool, float]],
    expected: tuple[int, str, str | None, float | None],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    now = time.time()
    write_latch(nothing_of_the_user_is_used, **{key: (fold, now + ago) for key, (fold, ago) in entries.items()})
    words = watch_words(sim)

    robot = await session(sim)
    try:
        await asyncio.sleep(0.4)
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    bit_59, source, entry, age = expected
    assert facts is not None
    assert (facts.bit_59, facts.bit_58, facts.latch_key, facts.latch_source, facts.latch_entry) == (bit_59, 0, KEY, source, entry)
    assert facts.pause_source == "new_session" and facts.kept_stop is None
    assert facts.target == f"127.0.0.1:{robot.ucp_port}"
    if age is None:
        assert facts.latch_age_s is None
    else:
        assert facts.latch_age_s is not None and age <= facts.latch_age_s < age + 30.0  # the time that the test took, at most
    assert words and all(
        word.stand_up_fold is bool(bit_59) and word.estop is False for word in words
    )  # what it says is what was sent
    assert facts.line().startswith(f"First heartbeat to {facts.target}: bit 59 at {bit_59} (")


async def test_a_client_on_an_address_that_keeps_no_latch_says_so(sim: MockNebiRobot) -> None:
    robot = await session(sim)
    try:
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    assert facts is not None
    assert (facts.latch_key, facts.latch_source, facts.bit_59, facts.bit_58) == (None, "none", 0, 0)
    assert "no latch is kept for a loopback address or the simulator, so it starts at 0" in facts.line()


async def test_the_facts_stay_after_the_client_is_closed_and_are_none_before_the_first_heartbeat(sim: MockNebiRobot) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    assert robot.first_heartbeat is None

    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    facts = robot.first_heartbeat
    await robot.close()

    assert facts is not None and robot.first_heartbeat == facts


async def test_the_line_is_logged_at_each_connection_and_names_the_robot(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)

    robot = await session(sim)
    await robot.close()
    again = await session(sim)
    await again.close()

    line = (
        f"First heartbeat to 127.0.0.1:{robot.ucp_port}: bit 59 at 0 (stand), no latch is kept for a loopback address or the "
        "simulator, so it starts at 0; bit 58 at 0 (not paused), a new session starts with no pause"
    )
    assert heartbeat_records(caplog, logging.INFO) == [line, line]


async def test_a_client_that_reconnects_with_its_pause_on_says_that_the_pause_is_its_own(sim: MockNebiRobot) -> None:
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8) as robot:
        first = robot.first_heartbeat
        assert first is not None and (first.bit_58, first.pause_source) == (0, "new_session")
        await robot.motion.emergency_stop()

        again = await next_session(sim, robot, first)

        assert (again.bit_58, again.pause_source) == (1, "kept_by_client")
        assert "bit 58 at 1 (paused), the pause of this client, which it keeps when it reconnects" in again.line()
        assert (await robot.motion.resume())["is_paused"] is False


def plain_line(port: int) -> str:
    """The line of a first heartbeat to the simulator when nothing is kept: no latch, and a new session."""
    return (
        f"First heartbeat to 127.0.0.1:{port}: bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, "
        "so it starts at 0; bit 58 at 0 (not paused), a new session starts with no pause"
    )


WAITING_WORDS = "a stop that this program keeps goes out once the session is up, if it is meant for this robot"
SENT_WORDS = "a stop that this program kept for this robot went out after this heartbeat"


async def test_a_stop_that_the_program_keeps_is_in_the_one_line_that_the_first_heartbeat_logs_when_it_is_told_before_connecting(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    assert robot.first_heartbeat is None

    robot.note_kept_stop(KeptStop.WAITING)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    try:
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    line = f"{plain_line(robot.ucp_port)}; {WAITING_WORDS}"
    assert facts is not None and facts.kept_stop is KeptStop.WAITING
    assert facts.line() == line
    assert heartbeat_records(caplog, logging.INFO) == [line]  # one line, and it says so


async def test_a_stop_that_went_out_is_said_by_the_facts_that_were_told_and_a_stop_taken_back_is_not_said_at_all(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    robot.note_kept_stop(KeptStop.WAITING)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    try:
        first = robot.first_heartbeat
        assert first is not None

        robot.note_kept_stop(KeptStop.SENT)
        sent = robot.first_heartbeat
        assert sent is not None and sent.kept_stop is KeptStop.SENT
        assert sent.line() == f"{plain_line(robot.ucp_port)}; {SENT_WORDS}"
        assert sent.to_dict()["kept_stop"] == "sent"
        assert sent == FirstHeartbeat(**{**first.__dict__, "kept_stop": KeptStop.SENT})  # nothing else changed

        robot.note_kept_stop(None)
        assert robot.first_heartbeat is not None
        assert robot.first_heartbeat.line() == plain_line(robot.ucp_port)
        assert robot.first_heartbeat.to_dict()["kept_stop"] is None
    finally:
        await robot.close()

    assert len(heartbeat_records(caplog, logging.INFO)) == 1  # what was told later is not a line of its own


async def test_a_stop_told_after_the_connection_is_in_the_facts_and_in_no_line_and_a_reconnect_forgets_it(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    async with AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8) as robot:
        first = robot.first_heartbeat
        assert first is not None and first.kept_stop is None

        robot.note_kept_stop(KeptStop.SENT)
        assert robot.first_heartbeat is not None and robot.first_heartbeat.kept_stop is KeptStop.SENT

        after = await next_session(sim, robot, first)

        assert after.kept_stop is None and after.line() == plain_line(robot.ucp_port)
        assert robot.first_heartbeat is after
    assert [SENT_WORDS in line or WAITING_WORDS in line for line in heartbeat_records(caplog, logging.INFO)] == [False, False]


async def test_the_flow_that_is_told_of_a_kept_stop_tells_its_client_before_it_connects(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)

    robot = await AsyncNebiClient.connect_flow(
        ConnectionFlow.SIMULATOR, simulator=sim, auto_reconnect=False, kept_stop=KeptStop.WAITING
    )
    await robot.close()
    plain = await AsyncNebiClient.connect_flow(ConnectionFlow.SIMULATOR, simulator=sim, auto_reconnect=False)
    await plain.close()

    lines = heartbeat_records(caplog, logging.INFO)
    assert lines == [f"{plain_line(robot.ucp_port)}; {WAITING_WORDS}", plain_line(plain.ucp_port)]
    assert robot.first_heartbeat is not None and robot.first_heartbeat.kept_stop is KeptStop.WAITING
    assert plain.first_heartbeat is not None and plain.first_heartbeat.kept_stop is None


async def test_nothing_is_written_under_a_home_folder_that_a_session_reads_the_latch_from(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no PYNEBI_LATCH_FILE, the latch file is in the user's home folder. Here that is an empty folder of the test: the
    session reads it (no entry, so the facts say none) and writes nothing in it, neither the file nor its folders."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PYNEBI_LATCH_FILE")
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)

    robot = await session(sim)
    try:
        await asyncio.sleep(0.4)
        facts = robot.first_heartbeat
    finally:
        await robot.close()

    assert facts is not None and (facts.latch_key, facts.latch_source, facts.bit_59) == (KEY, "none", 0)
    assert list(home.rglob("*")) == []


# --- the warning about the first posture report ----------------------------------------------------------------------------


def changed_from_outside(sim: MockNebiRobot, *, folded: bool) -> None:
    """A robot that a button of its own or of its remote folded or stood up: its posture is told to the simulator, which has seen
    no joystick word since, so the first word of the session is a baseline and moves nothing."""
    sim.posture_state = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    sim.simulate_restart()


# The warning for each place that bit 59 can come from: the two values are named, then what the difference can mean. Only a value
# that nebi sent to this robot can have been overtaken by a change outside nebi, so that is all that the first one says.
WARNING_OWN = (
    "The first posture report of this session from {target} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). The robot may have been changed outside nebi since nebi last sent to it (the official app, a button of the "
    "robot or of the remote). This warning changes no bit and sends nothing."
)
WARNING_BORROWED = (
    "The first posture report of this session from {target} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). Nebi had no entry of its own for this robot, so bit 59 was borrowed from the entry of {entry}: a guess, not a "
    "value that nebi sent to this robot. This warning changes no bit and sends nothing."
)
WARNING_NONE = (
    "The first posture report of this session from {target} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). Nebi had no entry for this robot, nor for any other, so bit 59 started at 0: a guess, not a value that nebi "
    "sent to this robot. This warning changes no bit and sends nothing."
)
WARNING_KEYLESS = (
    "The first posture report of this session from {target} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). Nebi keeps no latch for a loopback address or the simulator, so bit 59 started at 0: a guess, not a value "
    "that nebi sent to this robot. This warning changes no bit and sends nothing."
)


@pytest.mark.parametrize(
    ("folded", "latch", "report", "meaning"),
    [
        pytest.param(True, False, "FOLDED", "stand", id="folded, latch 0"),
        pytest.param(False, True, "BALANCING", "fold", id="standing, latch 1"),
    ],
)
async def test_the_first_posture_report_that_differs_from_the_heartbeats_is_warned_of_once_and_changes_nothing(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    folded: bool,
    latch: bool,
    report: str,
    meaning: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (latch, 1.0)})
    written = text_of(nothing_of_the_user_is_used)
    changed_from_outside(sim, folded=folded)
    posture = sim.posture_state
    words = watch_words(sim)

    robot = await session(sim)
    try:
        await wait_until(lambda: robot.first_report_warning is not None)
        first_warning = robot.first_report_warning
        sim.posture_state = RobotPostureState.BALANCING if folded else RobotPostureState.FOLDED  # a later change is not news
        await asyncio.sleep(1.0)  # a dozen more reports
    finally:
        await robot.close()

    expected = WARNING_OWN.format(target=f"127.0.0.1:{robot.ucp_port}", report=report, bit=int(latch), meaning=meaning)
    assert first_warning == expected == robot.first_report_warning
    assert heartbeat_records(caplog, logging.WARNING) == [expected]  # once, and in the log
    assert words and all(word.stand_up_fold is latch and word.estop is False for word in words)  # no bit changed
    assert posture == (RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING)  # and nothing was sent that moves it
    assert text_of(nothing_of_the_user_is_used) == written


@pytest.mark.parametrize(
    ("folded", "latch"),
    [pytest.param(True, True, id="folded, latch 1"), pytest.param(False, False, id="standing, latch 0")],
)
async def test_a_first_posture_report_that_agrees_with_the_heartbeats_gives_no_warning(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    folded: bool,
    latch: bool,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (latch, 1.0)})
    changed_from_outside(sim, folded=folded)

    robot = await session(sim)
    try:
        await wait_until(lambda: robot.telemetry.robot_state_ts > 0)
        await asyncio.sleep(0.5)
        # it differs later on: that is not the first report
        sim.posture_state = RobotPostureState.BALANCING if folded else RobotPostureState.FOLDED
        await asyncio.sleep(0.5)
    finally:
        await robot.close()

    assert robot.first_report_warning is None
    assert heartbeat_records(caplog, logging.WARNING) == []


@pytest.mark.parametrize(
    ("entries", "force_key", "template", "entry"),
    [
        pytest.param({OTHER_ROBOT: (False, 1.0)}, KEY, WARNING_BORROWED, OTHER_ROBOT, id="borrowed from another robot's entry"),
        pytest.param({}, KEY, WARNING_NONE, None, id="no entry at all"),
        pytest.param({}, None, WARNING_KEYLESS, None, id="an address that keeps no latch"),
    ],
)
async def test_the_warning_of_a_value_that_nebi_did_not_send_to_this_robot_says_that_it_was_a_guess(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    entries: dict[str, tuple[bool, float]],
    force_key: str | None,
    template: str,
    entry: str | None,
) -> None:
    """Bit 59 at 0 was not sent to this robot before, in these three cases: a folded robot is not where nebi left it, and the
    text must not say that it is."""
    if force_key is not None:
        monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", force_key)
    if entries:
        write_latch(nothing_of_the_user_is_used, **entries)
    changed_from_outside(sim, folded=True)

    robot = await session(sim)
    try:
        await wait_until(lambda: robot.first_report_warning is not None)
    finally:
        await robot.close()

    expected = template.format(target=f"127.0.0.1:{robot.ucp_port}", report="FOLDED", bit=0, meaning="stand", entry=entry)
    assert robot.first_report_warning == expected
    assert "since nebi last sent to it" not in expected  # what only a value of its own can say
    assert heartbeat_records(caplog, logging.WARNING) == [expected]


async def test_a_report_that_reads_neither_folded_nor_balancing_is_not_compared_and_the_next_one_that_does_is(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})
    sim.posture_state = RobotPostureState.MOTOR_RESET
    sim.simulate_restart()

    robot = await session(sim)
    try:
        await wait_until(lambda: robot.telemetry.robot_state_ts > 0)
        assert robot.telemetry.robot_state == RobotPostureState.MOTOR_RESET
        await asyncio.sleep(0.3)
        assert robot.first_report_warning is None  # nothing to compare yet

        sim.posture_state = RobotPostureState.FOLDED
        await wait_until(lambda: robot.first_report_warning is not None)
    finally:
        await robot.close()

    assert "says FOLDED, but the heartbeats carried bit 59 at 0 (stand)" in str(robot.first_report_warning)


async def test_each_session_has_its_own_warning(
    sim: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    write_latch(nothing_of_the_user_is_used, **{KEY: (False, 1.0)})
    changed_from_outside(sim, folded=True)

    # no joystick stream: the motion layer would save the posture of the robot as the latch at its first frame, so that the
    # second session would start from what the first one found
    robot = AsyncNebiClient(**sim.client_kwargs(), heartbeat_timeout=0.8)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    try:
        await wait_until(lambda: robot.first_report_warning is not None)
        first = robot.first_heartbeat

        await next_session(sim, robot, first)
        await wait_until(lambda: len(heartbeat_records(caplog, logging.WARNING)) == 2)  # the new session warns again
        await asyncio.sleep(0.5)
    finally:
        await robot.close()

    assert len(heartbeat_records(caplog, logging.WARNING)) == 2  # and only once each


async def test_an_app_that_changed_the_robot_by_words_is_obeyed_before_the_first_report_so_the_report_agrees(
    sim: MockNebiRobot, caplog: pytest.LogCaptureFixture
) -> None:
    """The known limit of the warning on the simulator: the app folded the robot with joystick words, and the latch of this
    address is 0. The first heartbeat is the 1 -> 0 edge that stands it up, at once, so the first report that reaches the
    client says that it stands, as the heartbeats do. Whether an LZ100 acts on the first heartbeat before its first status
    arrives is not checked (https://github.com/mmaudet/nebi/issues/10)."""
    sim.apply_joystick_state(JoystickState(stand_up_fold=False), from_ucp_wire=True)  # the app's first word: no edge yet
    sim.apply_joystick_state(JoystickState(stand_up_fold=True), from_ucp_wire=True)  # the app folds the robot
    assert sim.posture_state == RobotPostureState.FOLDED

    robot = await session(sim)
    try:
        await wait_until(lambda: robot.telemetry.robot_state_ts > 0)
        await asyncio.sleep(0.5)
    finally:
        await robot.close()

    assert sim.posture_state == RobotPostureState.BALANCING  # stood up by the heartbeat
    assert robot.first_report_warning is None
    assert heartbeat_records(caplog, logging.WARNING) == []


def test_the_warning_is_for_folded_with_bit_59_at_0_and_balancing_with_it_at_1_and_nothing_else() -> None:
    at_0 = first_heartbeat(0, LatchRead(KEY, LatchSource.OWN, False, KEY, 1.0), target=TARGET)
    at_1 = first_heartbeat(BIT59, LatchRead(KEY, LatchSource.OWN, True, KEY, 1.0), target=TARGET)

    assert first_report_warning(at_0, RobotPostureState.FOLDED) is not None
    assert first_report_warning(at_1, RobotPostureState.BALANCING) is not None
    assert first_report_warning(at_0, RobotPostureState.BALANCING) is None
    assert first_report_warning(at_1, RobotPostureState.FOLDED) is None
    for state in (RobotPostureState.MOTOR_RESET, RobotPostureState.JOINT_POS_CTRL, RobotPostureState.JUMPING, -1):
        assert first_report_warning(at_0, state) is None and first_report_warning(at_1, state) is None


@pytest.mark.parametrize(
    ("latch", "word", "state", "template"),
    [
        pytest.param(
            LatchRead(KEY, LatchSource.OWN, False, KEY, 1.0), 0, RobotPostureState.FOLDED, WARNING_OWN, id="own entry, stand"
        ),
        pytest.param(
            LatchRead(KEY, LatchSource.OWN, True, KEY, 1.0), BIT59, RobotPostureState.BALANCING, WARNING_OWN, id="own entry, fold"
        ),
        pytest.param(
            LatchRead(KEY, LatchSource.BORROWED, True, OTHER_ROBOT, 1.0),
            BIT59,
            RobotPostureState.BALANCING,
            WARNING_BORROWED,
            id="borrowed, fold",
        ),
        pytest.param(
            LatchRead(KEY, LatchSource.BORROWED, False, OTHER_ROBOT, 1.0),
            0,
            RobotPostureState.FOLDED,
            WARNING_BORROWED,
            id="borrowed, stand",
        ),
        pytest.param(LatchRead(KEY, LatchSource.NONE, False), 0, RobotPostureState.FOLDED, WARNING_NONE, id="no entry"),
        pytest.param(LatchRead(None, LatchSource.NONE, False), 0, RobotPostureState.FOLDED, WARNING_KEYLESS, id="no key"),
    ],
)
def test_the_warning_says_what_the_difference_can_mean_for_where_bit_59_came_from(
    latch: LatchRead, word: int, state: RobotPostureState, template: str
) -> None:
    facts = first_heartbeat(word, latch, target=TARGET)
    report, bit, meaning = ("FOLDED", 0, "stand") if state == RobotPostureState.FOLDED else ("BALANCING", 1, "fold")

    assert first_report_warning(facts, state) == template.format(
        target=TARGET, report=report, bit=bit, meaning=meaning, entry=OTHER_ROBOT
    )


# --- a program that sets no logging of its own -----------------------------------------------------------------------------


def test_shown_on_stderr_prints_the_line_and_the_warning_after_the_prefix_and_only_for_the_length_of_the_block(
    capsys: pytest.CaptureFixture[str],
) -> None:
    logger = logging.getLogger(HEARTBEAT_LOG)
    level = logger.level
    logger.info("not shown: nothing asked for it")

    with shown_on_stderr("[nebi] "):
        logger.info("First heartbeat to somewhere")
        logger.warning("Something is off")
    logger.warning("after the block")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == ["[nebi] First heartbeat to somewhere", "[nebi] warning: Something is off"]
    assert logger.level == level and logger.handlers == []
