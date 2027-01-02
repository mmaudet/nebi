"""`nebi tools tap` records what the robot sends by itself and sends no command of its own (issue 112 of the fork).

The command runs the way `tools.main` runs it, against the simulator, whose bus a probe listens to. Its recorder is also fed
hand-built messages, since the simulator never leaves a field out the way a robot might.

The transport's own heartbeats carry joystick words in every session, `nebi tools status` included, so
`MockNebiRobot.last_joystick_ts` moves for any client. What the tests pin instead is that no frame of nebi's motion layer is
sent (the evidence is a spy on `UcpEndpointSession.send_joystick_word`, since the simulator's bus does not show a joystick
word that goes by UCP), that every word that reaches the simulator is the hold word, and that nothing a frame of the motion
layer carries gets there: a speed gear that the hold word does not have.

The hold word is not harmless: it carries bit 59 from the latch and bit 58 at 0, so a robot that something else changed since
nebi last sent to it is changed again by the first heartbeat. The last section pins that on the simulator, as a known hazard of
the transport (`docs/protocol/joystick-word.md`, `docs/protocol/passive-recording.md`)."""

from __future__ import annotations

import asyncio
import errno
import io
import json
import os
import signal
import socket
import stat
import sys
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from google.protobuf.descriptor import FieldDescriptor
from google.protobuf.message import Message

from nebi.catalog.registry import CATALOG
from nebi.catalog.topics import TOPICS
from nebi.client import AsyncNebiClient
from nebi.exceptions import NebiHandshakeError
from nebi.latch import PostureAnswer
from nebi.md_ts import MdTsIdentityStore
from nebi.simulator import MockNebiRobot
from nebi.transport.ucp import UcpEndpointSession
from nebi.types import JoystickState, RobotPostureState, SpeedGear, StuntDirection
from nebi_cli import cli, tap, tools

CONNECTION_OWN_MESSAGES = {"/cmd/common/get_version_req", "/cmd/robot/sn_req", "/status/hms/query_active"}
LATCH_KEY = "robot-under-test"  # what PYNEBI_LATCH_FORCE_KEY gives the simulator, so that it has a latch like a robot's address


async def wait_until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Neither the identity file nor the stand or fold latch of the user is read or written, whatever a test connects to."""
    monkeypatch.setattr("nebi.client.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setattr(tools, "DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))


@pytest.fixture()
async def sim() -> AsyncIterator[MockNebiRobot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=12)
    await sim.start()
    try:
        yield sim
    finally:
        await sim.stop()


@pytest.fixture()
def on_the_simulator(monkeypatch: pytest.MonkeyPatch, sim: MockNebiRobot) -> MockNebiRobot:
    """`nebi tools tap` connects to the simulator, whatever address and ports it is given (and uses no identity file)."""

    class OnTheSimulator(AsyncNebiClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**{**kwargs, **sim.client_kwargs()})

    monkeypatch.setattr(tools, "AsyncNebiClient", OnTheSimulator)
    return sim


def watch_the_simulator(sim: MockNebiRobot) -> list[str]:
    """The topic of every message that reaches the simulator's bus, as test_agent_raw_topics.py does it.

    It sees what a client publishes on its bus, a command under `/cmd/vt/` for one. It does not see a joystick word that goes
    by UCP channel 0, which is how the motion layer and the transport send theirs: a client that drives with `set_axes` shows no
    `/cmd/rc/joystick` here (`test_the_bus_does_not_show_a_joystick_word_that_goes_by_ucp_and_the_spy_does`). So the absence of
    `/cmd/rc/joystick` on this bus proves nothing, and what the tests claim about joystick frames rests on `watch_motion_frames`.
    """
    topics: list[str] = []
    sim.bus.subscribe_all(lambda topic, _message, _seq: topics.append(topic))
    return topics


def watch_motion_frames(robot: AsyncNebiClient, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Every joystick word that a frame of the motion layer sends from now on: by the UCP session (in any session, since the
    patch is on the class: the only caller of `send_joystick_word` is `MotionController.send_joystick_once`), or by `robot`'s bus
    when it has no session.

    This is the evidence that a session sent no frame of its own. The transport's heartbeats are not frames of the motion layer:
    they build their word in `send_heartbeat_probe`, which this does not see, and `watch_joystick_words` sees what they carry."""
    words: list[int] = []
    hand_over = UcpEndpointSession.send_joystick_word

    def by_the_session(session: UcpEndpointSession, word: int) -> None:
        words.append(word)
        hand_over(session, word)

    def by_the_bus(topic: str, message: Message) -> None:
        if topic == "/cmd/rc/joystick":
            words.append(int(message.data.joystick))  # type: ignore[attr-defined]

    monkeypatch.setattr(UcpEndpointSession, "send_joystick_word", by_the_session)
    robot.add_publish_listener(by_the_bus)
    return words


def watch_joystick_words(sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch) -> list[JoystickState]:
    """Every joystick word that the simulator receives, whichever way it comes (the transport's heartbeats come by UCP)."""
    states: list[JoystickState] = []
    take = sim.apply_joystick_state

    def watched(state: JoystickState, **kwargs: Any) -> None:
        states.append(state)
        take(state, **kwargs)

    monkeypatch.setattr(sim, "apply_joystick_state", watched)
    return states


def is_the_hold_word(state: JoystickState, *, latch: bool = False) -> bool:
    """Sticks centred, nothing triggered, no pause, and the stand or fold bit at the value of the latch.

    The hold word keeps the level bits of the word before it, and the first word of a session comes from the latch of the
    robot's address (`read_latch` in `nebi.latch`). The simulator's address has no latch (`latch_key_for_host` gives
    None for loopback), so bit 59 is 0 there, which is the default. A test that gives the simulator a latch, as a robot's address
    has one, says the value of that latch."""
    return (
        (state.lx, state.ly, state.rx, state.ry, state.roll) == (0.0, 0.0, 0.0, 0.0, 0.0)
        and state.stand_up_fold == latch
        and not (state.jump_trigger or state.estop or state.pitch_input_is_stick)
        and state.stunt == StuntDirection.NONE
    )


class FullDisk(io.StringIO):
    """A file that takes `lines` lines and refuses the next one."""

    def __init__(self, lines: int) -> None:
        super().__init__()
        self.lines = lines

    def write(self, text: str) -> int:
        if self.getvalue().count("\n") >= self.lines:
            raise OSError(errno.ENOSPC, "No space left on device")
        return super().write(text)


def lines_of(path: Path) -> list[dict[str, Any]]:
    """The file, every line of it whole: a line that is cut would not parse, and a file that does not end with a newline
    has lost its last line."""
    text = path.read_text(encoding="utf-8")
    assert text == "" or text.endswith("\n")
    return [json.loads(line) for line in text.splitlines()]


def new_message(topic: str) -> Message:
    message = CATALOG.get_proto_class(topic)()
    message.data.SetInParent()
    return message


def recorded(message: Message, topic: str = "/status/function/status", seq: int = 7) -> dict[str, Any]:
    out = io.StringIO()
    tap.Recorder(out, clock=lambda: 1767175412.3184)(topic, message, seq)
    return json.loads(out.getvalue())


# --- what a line holds ---------------------------------------------------------------------------------------------------


def test_a_line_has_the_arrival_time_the_topic_the_sequence_number_and_the_fields() -> None:
    message = new_message("/status/function/status")
    message.data.is_locked = 0
    out = io.StringIO()
    tap.Recorder(out, clock=lambda: 1767175412.3184)("/status/function/status", message, 7)
    assert out.getvalue() == '{"t":1767175412.318,"topic":"/status/function/status","seq":7,"data":{"is_locked":0}}\n'


def test_a_field_that_a_message_leaves_out_is_not_written_and_one_set_to_zero_is() -> None:
    locked_and_not_paused = new_message("/status/function/status")
    locked_and_not_paused.data.is_locked = 1
    locked_and_not_paused.data.is_paused = 0
    only_the_mode = new_message("/status/function/status")
    only_the_mode.data.ctrl_mode = 2
    nothing = new_message("/status/function/status")

    assert recorded(locked_and_not_paused)["data"] == {"is_locked": 1, "is_paused": 0}  # no ctrl_mode, no speed_gear: not 0
    assert recorded(only_the_mode)["data"] == {"ctrl_mode": 2}
    assert recorded(nothing)["data"] == {}


def test_the_boxes_of_the_targets_keep_what_each_entry_sets() -> None:
    message = new_message("/data/tracking/target_data")
    message.data.target_count = 2
    person = message.data.targets.add()
    person.id = 3
    person.center_pos_x = 0.3
    person.center_pos_y = 0.25
    person.width = 0.1
    person.height = 0.6
    person.target_state = 0  # set to 0: written. reserved_state_flags is not set: not written.
    animal = message.data.targets.add()
    animal.id = 4
    animal.width = 0.2
    animal.reserved_state_flags = 1

    assert recorded(message, "/data/tracking/target_data")["data"] == {
        "target_count": 2,
        "targets": [
            {"id": 3, "center_pos_x": 0.3, "center_pos_y": 0.25, "width": 0.1, "height": 0.6, "target_state": 0},
            {"id": 4, "width": 0.2, "reserved_state_flags": 1},
        ],
    }


def test_repeated_numbers_are_lists_and_a_big_one_stays_a_number() -> None:
    message = new_message("/status/hms/active_snapshot")
    message.data.at_offset = 2**64 - 1
    message.data.count = 2
    message.data.fault_codes.extend([0xF0030402, 0x00010004])
    message.data.severities.extend([3, 1])
    message.data.recovery_state = 0

    assert recorded(message, "/status/hms/active_snapshot")["data"] == {
        "at_offset": 18446744073709551615,
        "count": 2,
        "fault_codes": [4026729474, 65540],
        "severities": [3, 1],
        "recovery_state": 0,
    }


def test_bytes_are_hex_and_a_long_field_is_cut_with_its_length() -> None:
    serial = new_message("/cmd/robot/sn_rsp")
    serial.data.sn = b"TEST0001"
    assert recorded(serial, "/cmd/robot/sn_rsp")["data"] == {"sn": "5445535430303031"}

    echo = new_message("/cmd/common/ping_rsp")
    echo.data.ping_data = b"\xab" * 300
    assert recorded(echo, "/cmd/common/ping_rsp")["data"] == {"ping_data": "ab" * 256 + "...(300 bytes)"}


def test_a_number_that_is_not_finite_is_a_text_so_that_the_line_stays_json() -> None:
    message = new_message("/data/tracking/target_data")
    entry = message.data.targets.add()
    entry.center_pos_x = float("nan")
    entry.width = float("inf")
    entry.height = float("-inf")

    assert recorded(message, "/data/tracking/target_data")["data"] == {
        "targets": [{"center_pos_x": "NaN", "width": "Infinity", "height": "-Infinity"}]
    }


def sample(field: FieldDescriptor) -> Any:
    if field.type == FieldDescriptor.TYPE_FLOAT:
        return 0.5
    if field.type == FieldDescriptor.TYPE_BOOL:
        return True
    if field.type == FieldDescriptor.TYPE_STRING:
        return "x"
    if field.type == FieldDescriptor.TYPE_BYTES:
        return b"\x01\x02"
    return 7


def fill(message: Message) -> None:
    """Set every field of `message`: the nested ones, and two entries of each repeated one."""
    for field in message.DESCRIPTOR.fields:
        value = getattr(message, field.name)
        if field.type == FieldDescriptor.TYPE_MESSAGE:
            for item in [value.add(), value.add()] if field.is_repeated else [value]:
                item.SetInParent()
                fill(item)
        elif field.is_repeated:
            value.extend([sample(field), sample(field)])
        else:
            setattr(message, field.name, sample(field))


@pytest.mark.parametrize("topic", sorted(t.path for t in TOPICS if t.app_receives))
def test_every_message_that_the_robot_can_send_is_written_as_json_with_all_its_fields(topic: str) -> None:
    message = CATALOG.get_proto_class(topic)()
    fill(message.data)
    out = io.StringIO()
    tap.Recorder(out)(topic, message, 1)

    def refuse(constant: str) -> None:
        raise AssertionError(f"{constant} is not JSON")

    line = json.loads(out.getvalue(), parse_constant=refuse)
    assert set(line["data"]) == {field.name for field in message.DESCRIPTOR.fields_by_name["data"].message_type.fields}


def test_a_write_that_fails_ends_what_is_written_and_says_so_once() -> None:
    failures: list[OSError] = []
    out = FullDisk(lines=2)
    recorder = tap.Recorder(out, on_failure=failures.append)
    message = new_message("/status/function/status")
    for _ in range(5):
        recorder("/status/function/status", message, 1)

    assert out.getvalue().count("\n") == 2 and recorder.counts == {"/status/function/status": 2}
    assert [failure.errno for failure in failures] == [errno.ENOSPC]


# --- the file ------------------------------------------------------------------------------------------------------------


def test_the_file_is_new_private_and_never_in_place_of_another(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    with tap.create_file(path) as out:
        out.write("{}\n")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    with pytest.raises(FileExistsError):
        tap.create_file(path)
    assert path.read_text() == "{}\n"

    elsewhere = tmp_path / "elsewhere.txt"
    elsewhere.write_text("keep")
    (tmp_path / "link.jsonl").symlink_to(elsewhere)
    with pytest.raises(FileExistsError):  # a link that was put there is not followed
        tap.create_file(tmp_path / "link.jsonl")
    assert elsewhere.read_text() == "keep"


def test_the_default_file_is_named_after_the_time_in_nebis_cache(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(tap, "CACHE_DIR", tmp_path)
    assert tap.default_output(datetime(2026, 12, 31, 9, 49, 23, tzinfo=UTC)) == tmp_path / "taps" / "tap-20261231T094923Z.jsonl"


# --- against the simulator -----------------------------------------------------------------------------------------------


async def test_it_writes_what_the_simulator_sends_and_ends_on_its_duration(sim: MockNebiRobot, tmp_path: Path) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    path = tmp_path / "rec.jsonl"
    with tap.create_file(path) as out:
        result = await tap.record(robot, out, duration=1.5)

    lines = lines_of(path)
    assert result.stopped == "duration" and result.ok and result.detail == ""
    assert 1.4 <= result.seconds < 3.0
    assert all(set(line) == {"t", "topic", "seq", "data"} for line in lines)
    assert [line["t"] for line in lines] == sorted(line["t"] for line in lines)
    targets = [line["data"] for line in lines if line["topic"] == "/data/tracking/target_data"]
    assert len(targets) >= 5  # the simulator sends them 12 times a second
    assert targets[0]["target_count"] == len(targets[0]["targets"]) > 0
    box_fields = {"id", "center_pos_x", "center_pos_y", "width", "height", "target_state", "reserved_state_flags"}
    assert set(targets[0]["targets"][0]) == box_fields
    assert result.counts == dict(sorted(Counter(line["topic"] for line in lines).items()))
    # the answers to the queries of the connection are there, since the recorder listens before it opens
    assert {"/cmd/common/get_version_rsp", "/cmd/robot/sn_rsp"} <= set(result.counts)


async def test_the_bus_shows_the_three_queries_of_the_connection_and_nothing_under_cmd_vt(sim: MockNebiRobot) -> None:
    """What the bus probe can see of a tap session: its own queries, and no command under `/cmd/vt/`, so no video. It says
    nothing of joystick frames (see `watch_the_simulator`), and its absence only counts because the next test shows that it sees
    a command under `/cmd/vt/` when a client sends one."""
    topics = watch_the_simulator(sim)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)

    result = await tap.record(robot, io.StringIO(), duration=1.0)
    await asyncio.sleep(0.5)  # a message that the end of the session sent would be here by now

    assert set(topics) == CONNECTION_OWN_MESSAGES
    assert result.sent == dict.fromkeys(sorted(CONNECTION_OWN_MESSAGES), 1)  # what the client itself published: the same three


async def test_the_bus_probe_sees_a_command_under_cmd_vt_when_a_client_sends_one(sim: MockNebiRobot) -> None:
    """The control of the probe: a client that connects with the video on is seen sending under `/cmd/vt/`."""
    topics = watch_the_simulator(sim)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    await robot.connect(start_joystick_stream=False, auto_start_video=True)
    try:
        await asyncio.sleep(0.5)
    finally:
        await robot.close()

    assert {"/cmd/vt/set_mode_req", "/cmd/vt/req_iframe"} <= set(topics)


async def test_the_bus_does_not_show_a_joystick_word_that_goes_by_ucp_and_the_spy_does(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control of the spy, and the limit of the probe: the frame of a client that drives reaches the simulator, and the spy
    of the motion layer sees it, but the simulator's bus shows no `/cmd/rc/joystick`."""
    words = watch_joystick_words(sim, monkeypatch)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    frames = watch_motion_frames(robot, monkeypatch)
    await robot.connect(start_joystick_stream=False, auto_start_video=False)
    topics = watch_the_simulator(sim)
    try:
        robot.motion.set_axes(ly=0.4)
        await asyncio.sleep(0.5)
    finally:
        await robot.close()

    assert len(frames) >= 1 and any(word.ly > 0.3 for word in words)
    assert "/cmd/rc/joystick" not in topics


async def test_it_sends_no_frame_of_the_motion_layer_while_it_runs_or_after_it_ends(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The evidence is the spy on the motion layer, since the bus probe would not show a frame (see
    `test_the_bus_does_not_show_a_joystick_word_that_goes_by_ucp_and_the_spy_does`, which shows that the spy sees one). The
    heartbeats of the transport carry the hold word all the same, and the simulator shows that."""
    words = watch_joystick_words(sim, monkeypatch)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    frames = watch_motion_frames(robot, monkeypatch)
    robot.motion.joystick.speed_gear = SpeedGear.SPORT  # set without a frame: only a frame of the motion layer would carry it
    robot.motion.joystick.ly = 0.4
    assert sim.speed_gear == 2  # Standard

    await tap.record(robot, io.StringIO(), duration=1.0)
    await asyncio.sleep(0.5)  # a frame that the end of the session sent would be here by now

    assert frames == []
    assert words, "the heartbeats of the transport carry the hold word, in every session"
    assert all(is_the_hold_word(word) for word in words)
    assert sim.speed_gear == 2


async def test_it_ends_on_what_ctrl_c_sets_with_a_whole_file(sim: MockNebiRobot, tmp_path: Path) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    path = tmp_path / "rec.jsonl"
    stop = asyncio.Event()
    with tap.create_file(path) as out:
        recording = asyncio.create_task(tap.record(robot, out, duration=None, stop=stop))
        await wait_until(lambda: path.stat().st_size > 1000)
        assert lines_of(path)  # whole lines at any moment, so that a recording that is killed has no half line either
        stop.set()
        result = await asyncio.wait_for(recording, timeout=10.0)

    assert result.stopped == "interrupted" and result.ok
    assert len(lines_of(path)) == sum(result.counts.values()) > 0


@pytest.mark.parametrize("auto_reconnect", [False, True], ids=["no reconnection", "a reconnection that would build a new bus"])
async def test_a_lost_link_ends_the_recording_and_says_why(sim: MockNebiRobot, tmp_path: Path, auto_reconnect: bool) -> None:
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=auto_reconnect, heartbeat_timeout=0.8)
    path = tmp_path / "rec.jsonl"
    with tap.create_file(path) as out:
        recording = asyncio.create_task(tap.record(robot, out, duration=None))
        await wait_until(lambda: path.stat().st_size > 1000)
        sim.simulate_link_drop(duration_sec=1.5)
        result = await asyncio.wait_for(recording, timeout=15.0)

    assert result.stopped == "link_lost" and not result.ok
    assert result.detail  # the client's own words for what happened
    assert len(lines_of(path)) == sum(result.counts.values()) > 0


async def test_a_file_that_cannot_be_written_ends_the_recording_and_says_why(sim: MockNebiRobot) -> None:
    out = FullDisk(lines=5)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    result = await asyncio.wait_for(tap.record(robot, out, duration=None), timeout=15.0)

    assert result.stopped == "write_failed" and not result.ok
    assert "No space left on device" in result.detail
    assert sum(result.counts.values()) == 5 == out.getvalue().count("\n")


# --- the command ---------------------------------------------------------------------------------------------------------


def test_the_report_says_the_file_how_it_ended_what_was_received_and_what_was_sent() -> None:
    ended_by_the_link = tap.TapResult(
        tap.Stopped.LINK_LOST, "the link went down", 12.3, 1767175412.0, {"/a": 2, "/b": 1}, {"/cmd/robot/sn_req": 1}
    )
    assert not ended_by_the_link.ok
    assert ended_by_the_link.report(Path("rec.jsonl")) == {
        "ok": False,
        "file": "rec.jsonl",
        "started": "2025-12-31T10:03:32Z",  # 1767175412 in Unix seconds
        "seconds": 12.3,
        "stopped": "link_lost",
        "detail": "the link went down",
        "messages": 3,
        "received": {"/a": 2, "/b": 1},
        "sent": {"/cmd/robot/sn_req": 1},
    }

    done = tap.TapResult(tap.Stopped.DURATION, "", 600.0, 1767175412.0, {}, {})
    assert done.ok and tap.TapResult(tap.Stopped.INTERRUPTED, "", 3.0, 1767175412.0, {}, {}).ok
    assert "detail" not in done.report(Path("rec.jsonl"))  # nothing went wrong: nothing to explain
    assert not tap.TapResult(tap.Stopped.WRITE_FAILED, "OSError: full", 1.0, 1767175412.0, {}, {}).ok


async def tap_command(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[Any, dict[str, Any] | None, str]:
    """`nebi tools tap ...` the way `tools.main` runs it: its exit code, the report on stdout and what it said on stderr."""
    code: Any = 0
    try:
        await asyncio.to_thread(tools.main, ["tap", *argv], prog="nebi tools")
    except SystemExit as exit_:
        code = exit_.code
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out.strip() else None), captured.err


async def test_the_command_writes_the_file_and_prints_the_report(
    on_the_simulator: MockNebiRobot, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "rec.jsonl"
    code, report, said = await tap_command(capsys, "--duration", "1.5", "--output", str(path))

    lines = lines_of(path)
    assert code == 0 and report is not None
    assert (report["ok"], report["file"], report["stopped"]) == (True, str(path), "duration")
    assert report["messages"] == len(lines) == sum(report["received"].values())
    assert "/data/tracking/target_data" in report["received"]
    assert "/data/tracking/target_data" in {line["topic"] for line in lines}
    assert report["sent"] == dict.fromkeys(sorted(CONNECTION_OWN_MESSAGES), 1)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert f"recording to {path} for 1.5 s" in said and tap.FILE_WARNING in said  # when to start, and what to read first


async def test_the_command_does_not_replace_a_file_and_does_not_connect(
    on_the_simulator: MockNebiRobot, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    topics = watch_the_simulator(on_the_simulator)
    path = tmp_path / "rec.jsonl"
    path.write_text("an earlier recording\n")
    code, report, _said = await tap_command(capsys, "--duration", "1", "--output", str(path))

    assert report is None and str(path) in str(code) and "exists already" in str(code)
    assert path.read_text() == "an earlier recording\n"
    await asyncio.sleep(0.3)
    assert topics == []


async def test_without_a_file_the_command_writes_in_the_cache_folder(
    on_the_simulator: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tap, "CACHE_DIR", tmp_path / "cache")
    code, report, _said = await tap_command(capsys, "--duration", "1")

    assert code == 0 and report is not None
    path = Path(report["file"])
    assert path.parent == tmp_path / "cache" / "taps" and path.name.startswith("tap-") and path.suffix == ".jsonl"
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert lines_of(path)


async def test_a_connection_that_fails_leaves_no_empty_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Unreachable(AsyncNebiClient):
        async def connect(self, **_kwargs: Any) -> None:
            raise NebiHandshakeError(
                "UCP_HANDSHAKE_TIMEOUT", "no answer from the robot", stage="ucp_handshaking", recoverable=True
            )

    monkeypatch.setattr(tools, "AsyncNebiClient", Unreachable)
    path = tmp_path / "rec.jsonl"
    code, report, said = await tap_command(capsys, "--output", str(path))

    assert code == 1 and report is None and "UCP_HANDSHAKE_TIMEOUT" in said
    assert not path.exists()


async def test_an_error_after_lines_were_written_keeps_them_and_says_where_they_are(
    on_the_simulator: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class FailsOnceItIsUp(tools.AsyncNebiClient):  # the client that the fixture put there: it connects to the simulator
        async def connect(self, **kwargs: Any) -> None:
            await super().connect(**kwargs)
            await asyncio.sleep(0.5)
            raise NebiHandshakeError("UCP_LINK_DOWN", "the link went down", stage="connected", recoverable=True)

    monkeypatch.setattr(tools, "AsyncNebiClient", FailsOnceItIsUp)
    path = tmp_path / "rec.jsonl"
    code, report, said = await tap_command(capsys, "--output", str(path))

    assert code == 1 and report is None and "UCP_LINK_DOWN" in said
    assert f"what was recorded before the error is in {path}" in said
    assert lines_of(path)


async def test_the_options_reach_the_client_and_the_recording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: dict[str, Any] = {}

    async def record(client: AsyncNebiClient, out: Any, **kwargs: Any) -> tap.TapResult:
        asked.update(client=client, **kwargs)
        return tap.TapResult(tap.Stopped.DURATION, "", 0.0, 1767175412.0, {}, {})

    monkeypatch.setattr(tap, "record", record)
    path = tmp_path / "rec.jsonl"
    argv = ["--robot-ip", "192.0.2.7", "--ucp-port", "9100", "--config-port", "8100", "--media-port", "8200", "-o", str(path)]

    code, report, _said = await tap_command(capsys, *argv)
    assert code == 0 and report is not None
    assert report["started"] == "2025-12-31T10:03:32Z"  # 1767175412 in Unix seconds
    client = asked["client"]
    assert (client.host, client.ucp_port, client.config_port, client.media_port) == ("192.0.2.7", 9100, 8100, 8200)
    assert client.auto_reconnect is False
    assert asked["duration"] == 600.0 and isinstance(asked["stop"], asyncio.Event)

    path.unlink()
    await tap_command(capsys, "--duration", "0", "-o", str(path))
    assert asked["duration"] is None  # no limit: until Ctrl-C


@pytest.mark.parametrize("seconds", ["-1", "abc", "nan", "inf"])
def test_a_duration_that_is_not_a_number_of_seconds_is_refused(seconds: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        tools.build_parser().parse_args(["tap", "--duration", seconds])
    assert refused.value.code == 2
    assert f"{seconds!r} is not a number of seconds" in capsys.readouterr().err


def test_a_duration_of_zero_means_no_limit() -> None:
    assert tools.build_parser().parse_args(["tap", "--duration", "0"]).duration == 0.0
    assert tools.build_parser().parse_args(["tap"]).duration == 600.0


DRIVER = """\
import json, sys
from nebi.client import AsyncNebiClient
from nebi_cli import tools

simulator = json.loads(sys.argv[1])


class OnTheSimulator(AsyncNebiClient):
    def __init__(self, **kwargs):
        super().__init__(**{**kwargs, **simulator})


tools.AsyncNebiClient = OnTheSimulator
tools.main(["tap", *sys.argv[2:]])
"""


async def tap_process(tmp_path: Path, simulator: dict[str, Any], *argv: str) -> asyncio.subprocess.Process:
    """`nebi tools tap` as a process of its own, its client pointed at `simulator`, with a home folder that is `tmp_path`."""
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    return await asyncio.create_subprocess_exec(
        sys.executable,
        str(driver),
        json.dumps(simulator),
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=os.environ | {"HOME": str(tmp_path), "PYNEBI_DISABLE_EXTENSIONS": "1"},
    )


async def test_ctrl_c_ends_the_process_with_a_whole_file_and_the_report(sim: MockNebiRobot, tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    process = await tap_process(tmp_path, sim.client_kwargs(), "--duration", "120", "-o", str(path))
    try:
        assert process.stderr is not None
        async with asyncio.timeout(60):
            while True:  # the line that says that it is recording: from there, Ctrl-C ends the recording
                line = await process.stderr.readline()
                assert line, "the process ended before it said that it was recording"
                if b"recording to" in line:
                    break
        await wait_until(lambda: path.stat().st_size > 2000)
        process.send_signal(signal.SIGINT)
        stdout, _stderr = await asyncio.wait_for(process.communicate(), timeout=60.0)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    report = json.loads(stdout)
    assert process.returncode == 0
    assert (report["ok"], report["stopped"]) == (True, "interrupted")
    assert report["seconds"] < 60
    assert report["messages"] == len(lines_of(path)) > 0


async def test_ctrl_c_before_the_connection_is_up_stops_the_connection_and_leaves_no_file(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as unused:  # a port that nobody listens on
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    nobody = {"host": "127.0.0.1", "ucp_port": port, "config_port": port, "media_port": port, "mode_label": "simulator"}
    path = tmp_path / "rec.jsonl"
    process = await tap_process(tmp_path, nobody, "-o", str(path))
    try:
        await wait_until(path.exists, timeout=60.0)  # the command is about to connect
        await asyncio.sleep(0.3)
        process.send_signal(signal.SIGINT)
        _stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=30.0)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()

    assert process.returncode in (-signal.SIGINT, 130)  # ended by Ctrl-C, not by the timeout of the handshake (exit 1)
    assert b"UCP_HANDSHAKE_TIMEOUT" not in stderr
    assert not path.exists()


# --- what the tool says about itself -------------------------------------------------------------------------------------


def _help_of_tap() -> str:
    """What `nebi tools tap --help` prints, with its lines joined."""
    parser = tools.build_parser()
    subparsers = next(a for a in parser._actions if getattr(a, "choices", None) and "tap" in a.choices)
    return " ".join(subparsers.choices["tap"].format_help().split())


def test_the_tool_is_listed_and_its_help_says_what_it_sends_what_it_settles_and_where_the_protocol_is() -> None:
    assert "tap" in tools.TOOL_NAMES and "tap" not in tools.TOP_LEVEL_TOOLS
    overview = " ".join(cli.overview_text().split())
    assert "nebi tools tap" in overview and "no command of its own" in overview and "stand up, fold or unpause" in overview
    help_text = _help_of_tap()
    for phrase in (
        "no command of its own",
        "nothing under /cmd/vt/",
        "no joystick frame of nebi's motion layer",
        "the stand or fold value that nebi last sent to this robot, and no pause",
        "connecting can stand it up, fold it or release the pause",
        "Seen on the simulator, not checked on an LZ100",
        "Read the protocol, which starts with a precondition, before you run it",
        tap.NOTE_URL,
        # what it says of the first heartbeat (issue 123)
        "It prints the line of that first heartbeat on stderr: bits 59 and 58 as sent",
        "where each comes from (the latch entry of this robot and its age, another robot's entry, or none)",
        "It warns, once, when the first posture report differs from it (FOLDED with bit 59 at 0, BALANCING with it at 1)",
        "the robot may have been changed outside nebi, or bit 59 was a guess that nebi had no entry of its own for. The report "
        "has both. It changes no bit. The warning only helps if a robot reports its posture before it acts on the first "
        "heartbeat, which nobody has checked on an LZ100 (https://github.com/mmaudet/nebi/issues/10).",
        # what it asks (issue 124)
        "--posture seated|standing says where the robot is, and bit 59 of the heartbeats is then your answer (seated 1, standing "
        "0), saved as the last value that nebi sent to this robot. Without it, on a terminal, the command asks, pre-filled from "
        "the latch with its age; without a terminal it keeps the latch and warns, on stderr and as posture_warning in the "
        "report. A wrong answer is not refused: the warning of the first posture report says so. What an LZ100 does with the "
        "first heartbeat is not checked (https://github.com/mmaudet/nebi/issues/10).",
        # the six points of issue 75 that depend on what an LZ100 sends, each with its condition
        "the unit of a box",
        "the kind flag (only with an animal in view)",
        "the function status",
        "the recording version",
        "the severity of a fault (only if a fault is active)",
        "the lost entry (only if the robot keeps one while nothing is selected)",
        "After issue 113",
        # what it cannot settle
        "bit 59",
        "the Detect numbers",
        "cable",
        "Ctrl-C",
    ):
        assert phrase in help_text, phrase
    assert help_text.endswith(tap.FILE_WARNING)


def test_the_docstring_says_what_it_sends_what_it_settles_and_what_it_cannot() -> None:
    text = " ".join((tap.__doc__ or "").split())
    for phrase in (
        "It sends no command of its own, but its session is like any other",
        "It sends no `/cmd/rc/joystick` frame of nebi's motion layer, the end of the session included",
        "What the transport sends all the same",
        "the pause bit at 0",
        "the stand or fold bit at the value that nebi last sent to this robot",
        "connecting can stand it up, fold it or release the pause",
        "Nobody checked it on an LZ100",
        # what it says of the first heartbeat (issue 123)
        "What it says of that first heartbeat.",
        "The report has the same facts, as `first_heartbeat`",
        "BALANCING with it at 1): on stderr, and as `first_report_warning` in the report",
        "The warning names both values and says what the difference can mean for where bit 59 came from: that the robot may have "
        "been changed outside nebi since nebi last sent to it, or that bit 59 was a guess, because nebi had no entry of its own "
        "for this robot.",
        "It changes no bit and sends nothing.",
        "It only helps if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an "
        "LZ100 (https://github.com/mmaudet/nebi/issues/10)",
        "the simulator obeys the first heartbeat before its first report reaches the client",
        # what it asks (issue 124)
        "What it asks. Bit 59 of that first heartbeat is a guess until somebody says where the robot is, so the command asks, "
        "as `nebi up` does (`nebi_cli.posture`): is Nebi seated or standing right now? `--posture seated` or "
        "`--posture standing` answers it.",
        "the line on stderr says `the answer of the person who connected`, and nebi saves the answer as the last value that it "
        "sent to this robot",
        "With a right answer the heartbeats change nothing on the simulator, whatever the latch said and whatever changed the "
        "robot since (`tests/test_tools_tap.py`); what an LZ100 does with the first heartbeat is not checked (issue 10 above)",
        "Without the flag, on a terminal, the command asks on stderr and reads the answer from stdin, pre-filled from the latch "
        "with its age and where it comes from, and Enter keeps it",
        "Without the flag and without a terminal, which is how a script runs it, it keeps the latch as before and warns: on "
        "stderr, and as `posture_warning` in the report",
        "A wrong answer is not refused: the warning of the first posture report says so when it differs",
        "The answer changes bit 59 of the heartbeats and nothing else: the command still sends no frame of the motion layer.",
        "2026-11-16",
        "2026-11-17",
        "bytes` field is in hex (the first 256 bytes of a longer one",
        "https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`",
        # the six points, each with its condition
        "The unit of a box",
        "Only an animal in view",
        "The function status",
        "`record_response_version` (field 27)",
        "Only if a fault is active",
        "Only if the robot keeps an entry while nothing is selected",
        "after https://github.com/mmaudet/nebi/issues/113",
        "`/status/hms/active_snapshot`",
        # what it cannot settle
        "a topic that nebi does not know is dropped",
        "bit 59",
        "the Detect numbers",
        "cable plugged in",
        "`docs/protocol/passive-recording.md`",
    ):
        assert phrase in text, phrase


def test_the_warning_about_the_file_is_one_text_that_the_tool_says_and_the_help_ends_with() -> None:
    assert tap.FILE_WARNING == (
        "The file may hold network names, addresses and the serial number (not checked): read it before you post any part of it."
    )
    assert _help_of_tap().endswith(tap.FILE_WARNING)  # and `test_the_command_writes_the_file_and_prints_the_report` says it


def test_the_readme_lists_every_local_tool_and_says_what_the_tap_sends_what_it_settles_and_where_the_protocol_is() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8").split())
    for name in tools.TOOL_NAMES:
        assert f"`nebi tools {name}`" in readme, name
    for phrase in (
        "[the protocol](../docs/protocol/passive-recording.md)",
        "It sends no command of its own",
        "connecting can stand it up, fold it or release the pause",
        "it is not checked on an LZ100",
        "the unit of a box",
        "the kind flag (only with an animal in view)",
        "the function status",
        "the recording version",
        "the severity of a fault (only if a fault is active)",
        "the lost entry (only if the robot keeps one while nothing is selected)",
        "https://github.com/mmaudet/nebi/issues/113",
        "as the tool says when it ends",  # a pointer to the warning, which the test above pins once
        # what it says of the first heartbeat (issue 123)
        "print on stderr one line that says what it carried: bit 59 (stand or fold) and bit 58 (the pause) as sent",
        "The same facts are in the report, as `first_heartbeat` (`provision.first_heartbeats` for `nebi setup-wifi`)",
        "as `first_report_warning` in its report",
        "or bit 59 was a guess that nebi had no entry of its own for",
        "It only helps if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an "
        "LZ100 ([issue 10](https://github.com/mmaudet/nebi/issues/10))",
        "so it does not replace the precondition",
        # what it asks (issue 124)
        "`nebi up`, `nebi tools status` and `nebi tools tap` take `--posture seated` or `--posture standing`",
    ):
        assert phrase in readme, phrase


# --- known hazards of the transport ----------------------------------------------------------------------------------------
#
# A session that sends no frame of its own still sends joystick words: the heartbeats of the transport carry bit 59 at the value
# of the latch of the robot's address, and bit 58 at 0, from the first one, before any posture report is read (`read_latch` in
# `nebi.latch` and `prepare_new_session` in `nebi.transport.ucp`). A robot that something else changed since nebi last sent to
# it is therefore changed again by connecting, with `nebi tools tap` or with any other tool. The simulator models the three
# cases below (`apply_joystick_state` in `nebi.sim.robot`: a falling edge of bit 59 stands a folded robot up, a rising edge
# folds it, a change of bit 58 toggles the pause). Nobody checked them on an LZ100, where the code records two stand-ups at a
# reconnect (the docstring of `nebi.latch`, a comment in `nebi.transport.ucp`).
#
# These tests pin what the transport does today, so that a later change of the transport turns them over: when a heartbeat no
# longer changes the posture or the pause of a robot, assert the opposite in each, and drop "known_hazard" from its name and from
# the notes `docs/protocol/joystick-word.md` ("A session that does not drive", which says what is known) and
# `docs/protocol/passive-recording.md`.


async def tap_session(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, posture: PostureAnswer | None = None
) -> tuple[list[int], list[JoystickState]]:
    """A recording of 1 s on `sim`: the frames that the motion layer sent (none, for a tap session) and the words that the
    simulator received (those of the transport's heartbeats). `posture` is the answer of the person who connected, if there is
    one (issue 124): bit 59 of the heartbeats is then the answer, and not what the latch says."""
    words = watch_joystick_words(sim, monkeypatch)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    robot.note_posture_answer(posture)
    frames = watch_motion_frames(robot, monkeypatch)
    await tap.record(robot, io.StringIO(), duration=1.0)
    return frames, words


def give_the_simulator_a_latch(monkeypatch: pytest.MonkeyPatch, *, stand_up_fold: bool) -> Path:
    """The simulator's address has no latch. This gives it one, as the address of a robot has: `stand_up_fold` is the last value
    that nebi sent to it. Returns the latch file, which is in the folder of the test."""
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", LATCH_KEY)
    latch_file = Path(os.environ["PYNEBI_LATCH_FILE"])
    latch_file.write_text(json.dumps({"robots": {LATCH_KEY: {"stand_up_fold": stand_up_fold, "saved_at": 1.0}}}))
    return latch_file


@pytest.mark.parametrize("folded", [False, True], ids=["standing, latch 0", "folded, latch 1"])
async def test_a_robot_that_nothing_else_changed_keeps_its_posture_through_a_session_that_sends_no_frame(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, folded: bool
) -> None:
    """The control of the hazards: when the latch is the last value that the robot received, the heartbeats change nothing,
    which is what the latch is for (the docstring of `nebi.latch`)."""
    if folded:
        give_the_simulator_a_latch(monkeypatch, stand_up_fold=True)
    sim.apply_joystick_state(JoystickState(stand_up_fold=False), from_ucp_wire=True)  # first word: no edge yet
    if folded:
        sim.apply_joystick_state(JoystickState(stand_up_fold=True), from_ucp_wire=True)  # the last value that nebi sent: 1
    assert sim.posture_state == (RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING)

    frames, words = await tap_session(sim, monkeypatch)

    assert frames == []
    assert words and all(is_the_hold_word(word, latch=folded) for word in words)
    assert sim.posture_state == (RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING)


async def test_known_hazard_a_robot_that_something_else_folded_is_stood_up_by_a_session_that_sends_no_frame(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The latch of the simulator's address is 0, so the heartbeats carry bit 59 at 0. The app folded the robot (it set the bit
    to 1): the first heartbeat is a 1 -> 0 edge, which is a stand-up."""
    sim.apply_joystick_state(JoystickState(stand_up_fold=False), from_ucp_wire=True)  # the app's first word: no edge yet
    sim.apply_joystick_state(JoystickState(stand_up_fold=True), from_ucp_wire=True)  # the app folds the robot
    assert sim.posture_state == RobotPostureState.FOLDED

    frames, words = await tap_session(sim, monkeypatch)

    assert frames == []  # nothing of the session's own
    assert words and all(is_the_hold_word(word) for word in words)
    assert sim.posture_state == RobotPostureState.BALANCING  # stood up


async def test_known_hazard_a_robot_that_something_else_stood_up_is_folded_by_a_session_that_sends_no_frame(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last value that nebi sent to this robot was 1 (a fold), so its latch is 1 and the heartbeats carry bit 59 at 1. The
    app stood the robot up since (it set the bit to 0): the first heartbeat is a 0 -> 1 edge, which is a fold. The session writes
    nothing to the latch file."""
    latch_file = give_the_simulator_a_latch(monkeypatch, stand_up_fold=True)
    written = latch_file.read_text()
    sim.apply_joystick_state(JoystickState(stand_up_fold=False), from_ucp_wire=True)  # the app's word: standing
    assert sim.posture_state == RobotPostureState.BALANCING

    frames, words = await tap_session(sim, monkeypatch)

    assert frames == []
    assert words and all(is_the_hold_word(word, latch=True) for word in words)
    assert sim.posture_state == RobotPostureState.FOLDED  # folded
    assert latch_file.read_text() == written


async def test_known_hazard_a_pause_that_another_controller_set_is_released_by_a_session_that_sends_no_frame(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bit 58 of the heartbeats is 0. The simulator toggles the pause at each change of that bit, so a client that begins at 0
    releases the pause of another controller, as GLOSSARY says a robot may do (`Pause`: not checked on an LZ100)."""
    sim.apply_joystick_state(JoystickState(), from_ucp_wire=True)  # another controller's first word: no edge yet
    sim.apply_joystick_state(JoystickState(estop=True), from_ucp_wire=True)  # it pauses the robot
    assert sim.paused

    frames, words = await tap_session(sim, monkeypatch)

    assert frames == []
    assert words and not any(word.estop for word in words)
    assert not sim.paused  # released


# --- the answer of the person who connected (issue 124) ------------------------------------------------------------------------
#
# The hazards above come from bit 59 being a guess: the latch says what nebi last sent, not where the robot is. A person who looks
# at the robot says it, and the heartbeats carry the answer whatever the latch says: the robot stays where it is. Cases A and B
# are the hazards with the right answer, and C and D are the control: the latch is right, so the matching answer changes nothing.
# This is the simulator, which takes the first word of a session as a baseline and then obeys each edge of bit 59. What an LZ100
# does with the first heartbeat is not checked (https://github.com/mmaudet/nebi/issues/10).

ANSWERS = [
    pytest.param(True, False, PostureAnswer.SEATED, True, id="A: the app folded the robot, the latch says standing, seated"),
    pytest.param(False, True, PostureAnswer.STANDING, False, id="B: the app stood the robot up, the latch says folded, standing"),
    pytest.param(False, False, PostureAnswer.STANDING, False, id="C: the robot stands, the latch says standing, standing"),
    pytest.param(True, True, PostureAnswer.SEATED, True, id="D: the robot is folded, the latch says folded, seated"),
]


def put_the_robot_where_the_app_left_it(sim: MockNebiRobot, *, folded: bool) -> RobotPostureState:
    """The app's first word is a baseline (standing), and a second one folds the robot, as in the hazards above."""
    sim.apply_joystick_state(JoystickState(stand_up_fold=False), from_ucp_wire=True)
    if folded:
        sim.apply_joystick_state(JoystickState(stand_up_fold=True), from_ucp_wire=True)
    where = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    assert sim.posture_state == where
    return where


@pytest.mark.parametrize(("folded", "latch", "answer", "bit"), ANSWERS)
async def test_the_answer_is_bit_59_of_every_heartbeat_whatever_the_latch_says_and_the_robot_stays_where_it_is(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, folded: bool, latch: bool, answer: PostureAnswer, bit: bool
) -> None:
    latch_file = give_the_simulator_a_latch(monkeypatch, stand_up_fold=latch)
    where = put_the_robot_where_the_app_left_it(sim, folded=folded)

    frames, words = await tap_session(sim, monkeypatch, answer)

    assert frames == []  # the answer is bit 59 of the transport's heartbeats, not a frame of the motion layer
    assert words and all(is_the_hold_word(word, latch=bit) for word in words)
    assert words[0].stand_up_fold is bit  # the first heartbeat
    assert sim.posture_state == where
    assert json.loads(latch_file.read_text())["robots"][LATCH_KEY]["stand_up_fold"] is bit  # the answer is the latch entry now


@pytest.mark.parametrize(("folded", "latch", "answer", "bit"), ANSWERS)
async def test_nebi_tools_tap_with_the_flag_keeps_the_robot_where_it_is_and_says_that_the_answer_was_given(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    folded: bool,
    latch: bool,
    answer: PostureAnswer,
    bit: bool,
) -> None:
    give_the_simulator_a_latch(monkeypatch, stand_up_fold=latch)
    where = put_the_robot_where_the_app_left_it(on_the_simulator, folded=folded)
    words = watch_joystick_words(on_the_simulator, monkeypatch)

    code, report, said = await tap_command(
        capsys, "--duration", "1", "-o", str(tmp_path / "rec.jsonl"), "--posture", answer.value
    )

    assert code == 0 and report is not None
    assert words and all(is_the_hold_word(word, latch=bit) for word in words)
    assert on_the_simulator.posture_state == where
    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (int(bit), "answer")
    assert report["first_report_warning"] is None and report["posture_warning"] is None  # a right answer: nothing to warn of
    assert f"the answer of the person who connected ({answer.value})" in said and "Nobody said" not in said


async def test_known_hazard_without_the_flag_or_a_terminal_the_command_stands_up_a_robot_that_the_app_folded_and_says_so(
    on_the_simulator: MockNebiRobot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Case A without the answer, which is how a script runs the command: it behaves as before (the latch says standing, so the
    heartbeats carry 0 and stand the folded robot up), and the warning says that nobody said where the robot is."""
    give_the_simulator_a_latch(monkeypatch, stand_up_fold=False)
    put_the_robot_where_the_app_left_it(on_the_simulator, folded=True)

    code, report, said = await tap_command(capsys, "--duration", "1", "-o", str(tmp_path / "rec.jsonl"))

    assert code == 0 and report is not None
    assert on_the_simulator.posture_state == RobotPostureState.BALANCING  # stood up, as before
    assert (report["first_heartbeat"]["bit_59"], report["first_heartbeat"]["latch_source"]) == (0, "own")
    assert report["posture_warning"].startswith("Nobody said whether the robot is seated or standing, so the first heartbeat to ")
    assert f"warning: {report['posture_warning']}" in said
