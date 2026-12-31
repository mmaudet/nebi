"""`nebi tools tap` records what the robot sends by itself and sends nothing that moves it (issue 112 of the fork).

The command runs the way `tools.main` runs it, against the simulator, whose bus a probe listens to. Its recorder is also fed
hand-built messages, since the simulator never leaves a field out the way a robot might.

The transport's own heartbeats carry joystick words in every session, `nebi tools status` included, so
`MockNebiRobot.last_joystick_ts` moves for any client. What the tests pin instead is that every word that reaches the
simulator is the hold word (no stick, no trigger, no stand or fold, no pause), and that nothing a frame of nebi's motion
layer carries gets there: a speed gear that the hold word does not have."""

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
from nebi.md_ts import MdTsIdentityStore
from nebi.simulator import MockNebiRobot
from nebi.types import JoystickState, SpeedGear, StuntDirection
from nebi_cli import cli, tap, tools

CONNECTION_OWN_MESSAGES = {"/cmd/common/get_version_req", "/cmd/robot/sn_req", "/status/hms/query_active"}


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
    """The topic of every message that reaches the simulator's bus, as test_agent_raw_topics.py does it."""
    topics: list[str] = []
    sim.bus.subscribe_all(lambda topic, _message, _seq: topics.append(topic))
    return topics


def watch_joystick_words(sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch) -> list[JoystickState]:
    """Every joystick word that the simulator receives, whichever way it comes (the transport's heartbeats come by UCP)."""
    states: list[JoystickState] = []
    take = sim.apply_joystick_state

    def watched(state: JoystickState, **kwargs: Any) -> None:
        states.append(state)
        take(state, **kwargs)

    monkeypatch.setattr(sim, "apply_joystick_state", watched)
    return states


def is_the_hold_word(state: JoystickState) -> bool:
    """Sticks centred, nothing triggered, no stand or fold, no pause."""
    return (
        (state.lx, state.ly, state.rx, state.ry, state.roll) == (0.0, 0.0, 0.0, 0.0, 0.0)
        and not (state.jump_trigger or state.stand_up_fold or state.estop or state.action_button)
        and state.stunt == StuntDirection.NONE
    )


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
    class FullDisk(io.StringIO):
        def write(self, text: str) -> int:
            if self.getvalue().count("\n") >= 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            return super().write(text)

    failures: list[OSError] = []
    out = FullDisk()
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


async def test_it_sends_nothing_that_moves_the_robot_while_it_runs_or_after_it_ends(
    sim: MockNebiRobot, monkeypatch: pytest.MonkeyPatch
) -> None:
    topics = watch_the_simulator(sim)
    words = watch_joystick_words(sim, monkeypatch)
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    robot.motion.joystick.speed_gear = SpeedGear.SPORT  # set without a frame: only a frame of the motion layer would carry it
    robot.motion.joystick.ly = 0.4
    assert sim.speed_gear == 2  # Standard

    result = await tap.record(robot, io.StringIO(), duration=1.0)
    await asyncio.sleep(0.5)  # a frame that the end of the session sent would be here by now

    assert set(topics) == CONNECTION_OWN_MESSAGES
    assert not [topic for topic in topics if topic == "/cmd/rc/joystick" or topic.startswith("/cmd/vt/")]
    assert result.sent == dict.fromkeys(sorted(CONNECTION_OWN_MESSAGES), 1)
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
    class FullDisk(io.StringIO):
        def write(self, text: str) -> int:
            if self.getvalue().count("\n") >= 5:
                raise OSError(errno.ENOSPC, "No space left on device")
            return super().write(text)

    out = FullDisk()
    robot = AsyncNebiClient(**sim.client_kwargs(), auto_reconnect=False)
    result = await asyncio.wait_for(tap.record(robot, out, duration=None), timeout=15.0)

    assert result.stopped == "write_failed" and not result.ok
    assert "No space left on device" in result.detail
    assert sum(result.counts.values()) == 5 == out.getvalue().count("\n")


# --- the command ---------------------------------------------------------------------------------------------------------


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
    assert f"recording to {path} for 1.5 s" in said and "serial number" in said  # when to start, and what to read first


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
        return tap.TapResult("duration", "", 0.0, 1767175412.0, {}, {})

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


def test_the_tool_is_listed_and_its_help_says_what_it_sends_and_what_to_do() -> None:
    assert "tap" in tools.TOOL_NAMES and "tap" not in tools.TOP_LEVEL_TOOLS
    assert "tap" in cli.overview_text()
    help_text = _help_of_tap()
    for phrase in (
        "nothing under /cmd/vt/",
        "no joystick frame",
        "10 s",
        "before anyone is in view",
        "an animal",
        "Ctrl-C",
        "0xF0030402",
        "bit 59",
        "Detect numbers",
        "cable",
        "serial number",
        "read it before you post any part of it",
    ):
        assert phrase in help_text, phrase


def test_the_docstring_says_which_questions_it_settles_and_which_it_cannot() -> None:
    text = " ".join((tap.__doc__ or "").split())
    for phrase in (
        "box",
        "reserved_state_flags",
        "Only an animal in view",
        "/status/function/status",
        "record_response_version",
        "/status/hms/active_snapshot",
        "that nebi does not know is dropped",
        "bit 59",
        "the Detect numbers",
        "cable plugged in",
        "start the command before anyone is in view",
        "stays out of view for 10 s",
        "Stop 10 s after the last one left",
        "may hold the names of networks, addresses and the serial number",
        "not checked",
    ):
        assert phrase.lower() in text.lower(), phrase


def test_the_readme_lists_every_local_tool_and_says_what_to_read_before_posting_a_recording() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8").split())
    for name in tools.TOOL_NAMES:
        assert f"`nebi tools {name}`" in readme, name
    assert (
        "may hold network names, addresses and the serial number (not checked): read it before you post any part of it" in readme
    )
