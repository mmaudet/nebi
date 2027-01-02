"""`nebi tools tap`: record what the robot sends by itself. It sends no command of its own, but its session is like any other.

    nebi tools tap [--duration SECONDS] [--output FILE] [--posture seated|standing]
                   [the connection options of `nebi tools status`, except --flow]

It connects as `nebi tools status` does, over the direct link, with no joystick stream and no video, and writes one JSON line for
every message that the robot publishes and that nebi lists:

    {"t": 1767175412.318, "topic": "/data/tracking/target_data", "seq": 8812, "data": {"target_count": 1, "targets": [...]}}

`t` is the arrival time in Unix seconds, `seq` the sequence number in the header of the message (0 when it has none), and `data`
the fields that the message sets. A field that a message leaves out is not written, so an optional field that is absent is not
read as 0, and one that is set to 0 is written as 0. A float has its shortest digits, a `bytes` field is in hex (the first 256
bytes of a longer one, then `...` and its length), and a number that is not finite is a text (`"NaN"`, `"Infinity"`). The file is
new, readable by its owner only, and never replaces another. It ends after `--duration` seconds from the connection (600 unless
told otherwise, 0 for no limit) or on Ctrl-C, closed whole and flushed after every line, and the report on stdout gives the file,
how it ended and the count of messages per topic, with the topics that the connection itself published. It also ends, and says
so, when the link is lost: with a new session the bus is a new one, and a recording with a gap in it cannot be trusted.
`--robot-ip` is the address of a robot that this computer can already reach: its hotspot (the default), the USB cable or its
address on the home network. The tool joins no network and uses no Bluetooth (`AsyncNebiClient.connect`, `infer_flow`).

What it sends. The connection publishes `/cmd/common/get_version_req` and `/cmd/robot/sn_req` when it opens, and
`/status/hms/query_active` 0.3 s after it, and again after each HMS event, at most once in 2 s. Their answers are in the file,
since the recorder is listening before the connection opens. It sends no `/cmd/rc/joystick` frame of nebi's motion layer, the
end of the session included (`MotionController.neutral_at_session_end` in nebi-lib), and nothing under `/cmd/vt/`, so it starts
no video. It connects over the direct link only: the other flows connect with the video and the joystick stream on.

What the transport sends all the same. The UCP transport sends joystick words of its own, in this session as in every nebi
session, `nebi tools status` included: every heartbeat, every 200 ms, and every acknowledgement carries the hold word, with the
sticks centred, the pause bit at 0 and the stand or fold bit at the value that nebi last sent to this robot, the first one before
any posture report is read (`send_heartbeat_probe` and `prepare_new_session` in `nebi.transport.ucp`, and `read_latch` in
`nebi.latch`). So on a robot whose posture or pause something else changed since nebi last sent to it, the official app or a
button of the robot or of the remote, connecting can stand it up, fold it or release the pause. The simulator does all three, and
`tests/test_tools_tap.py` pins them as known hazards of the transport. Nobody checked it on an LZ100 with a session that sends no
frame, but the code records two stand-ups of a real robot at a reconnect that began at the wrong value of the bit: the docstring
of `nebi.latch` (seen 2026-11-16) and a comment in `nebi.transport.ucp` (2026-11-17). The docstring of `send_heartbeat_probe`
says that the robot publishes each of these words as `/cmd/rc/joystick`, which nobody checked either, nor what the robot does
with a session that sends no frame of nebi's motion layer. A change of the transport is a ticket of its own:
`docs/protocol/joystick-word.md` says what is known.

What it says of that first heartbeat. When the connection sends it, the command prints one line on stderr with the two level bits
that it carries, bit 59 (stand or fold) and bit 58 (the pause), and where each comes from: for bit 59 the entry of this robot in
the latch file and how old it is, another robot's entry that nebi borrowed because there is none for this one, or none, so 0; for
bit 58 a new session, so 0 (`nebi.first_heartbeat`). The report has the same facts, as `first_heartbeat`. It also warns, once,
when the first posture report that reads FOLDED or BALANCING differs from what the heartbeats carried (FOLDED with bit 59 at 0, or
BALANCING with it at 1): on stderr, and as `first_report_warning` in the report. The warning names both values and says what the
difference can mean for where bit 59 came from: that the robot may have been changed outside nebi since nebi last sent to it, or
that bit 59 was a guess, because nebi had no entry of its own for this robot. It changes no bit and sends nothing. It only helps
if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an LZ100
(https://github.com/mmaudet/nebi/issues/10): the simulator obeys the first heartbeat before its first report reaches the client,
so there the report agrees with it, unless something that sends no joystick word changed the robot.

What it asks. Bit 59 of that first heartbeat is a guess until somebody says where the robot is, so the command asks, as `nebi up`
does (`nebi_cli.posture`): is Nebi seated or standing right now? `--posture seated` or `--posture standing` answers it. The
heartbeats then carry 1 (seated) or 0 (standing) as bit 59, the line on stderr says `the answer of the person who connected`,
and nebi saves the answer as the last value that it sent to this robot, which a reconnect of the same process starts from. With a
right answer the heartbeats change nothing on the simulator, whatever the latch said and whatever changed the robot since
(`tests/test_tools_tap.py`); what an LZ100 does with the first heartbeat is not checked (issue 10 above). Without the flag, on a
terminal, the command asks on stderr and reads the answer from stdin, pre-filled from the latch with its age and where it comes
from, and Enter keeps it; where the latch has no entry to pre-fill, the person has to say it. Without the flag and without a
terminal, which is how a script runs it, it keeps the latch as before and warns: on stderr, and as `posture_warning` in the
report, with the value that the first heartbeat carried, where it came from, and that a robot that is not where that says may be
stood up or folded by it (not checked on an LZ100). A wrong answer is not refused: the warning of the first posture report says
so when it differs, and the report has the same facts. The answer changes bit 59 of the heartbeats and nothing else: the
command still sends no frame of the motion layer.

What the recording can settle, if the protocol is followed: the six points of https://github.com/mmaudet/nebi/issues/75 that
depend on what an LZ100 sends.

- The unit of a box: whether `width` and `height` in `/data/tracking/target_data` are fractions of the image, as Mondo's reference
  says (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`), or something else.
- The kind of a target: bit 0 of `reserved_state_flags` of an entry, which nebi reads as a pet. Only an animal in view shows
  whether a pet sets it.
- The function status: whether `/status/function/status` arrives, and what it says next to `/status/scheduler/status`.
- The recording version: whether `/status/camera/status` carries `record_response_version` (field 27), and what it says.
- The severity of a fault: what the robot sends in `severity` (an event) and `severities` (a snapshot). Only if a fault is
  active: the recording cannot make one.
- The lost entry: what the target list keeps of a person who has left the image. Only if the robot keeps an entry while nothing
  is selected, which is not verified (the entry of 4 s was seen during a Spotlight, https://github.com/mmaudet/nebi/issues/10).

And, after https://github.com/mmaudet/nebi/issues/113, whether a snapshot (`/status/hms/active_snapshot`) answers the query of
the connection, and what its `recovery_state` says. The query goes without a header only after that change, so the answer waits
for it.

What it cannot do. It lists only what nebi lists, so a topic that nebi does not know is dropped, not recorded. It cannot tell
how bit 59 of the joystick word works, since that takes a joystick word of nebi's own, nor what 0, 1 and 2 select on
`/cmd/tracking/model_switch_cmd` (the Detect numbers), since that takes a request, nor whether the robot stands up with the
cable plugged in, since that takes a stand-up. Those checks stay on https://github.com/mmaudet/nebi/issues/10.

The protocol, which starts with a precondition, and what to do with the file are in `docs/protocol/passive-recording.md`
(`NOTE_URL`). Read it before you run the tool on a robot. `FILE_WARNING` is what the tool says about the file when it ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import signal
import struct
import textwrap
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, TextIO

from google.protobuf.descriptor import FieldDescriptor
from google.protobuf.message import Message

from nebi.client import AsyncNebiClient
from nebi.types import ConnectionStage
from nebi_cli import posture
from nebi_cli.settings import CACHE_DIR

DEFAULT_DURATION_S = 600.0
MAX_BYTES = 256  # of one `bytes` field that the file keeps: audio and images would fill a disk

NOTE_URL = "https://github.com/mmaudet/nebi/blob/main/docs/protocol/passive-recording.md"
# What the tool says about its file, once: on stderr when it ends, and at the end of `--help`. It is the warning of issue 112 of
# the fork, and what a robot's file holds was not checked: the other texts only point to this one.
FILE_WARNING = (
    "The file may hold network names, addresses and the serial number (not checked): read it before you post any part of it."
)


class Stopped(StrEnum):
    """How a recording ended. The first two are what was asked for, the others are faults."""

    DURATION = "duration"
    INTERRUPTED = "interrupted"
    LINK_LOST = "link_lost"
    WRITE_FAILED = "write_failed"


# What `nebi tools tap --help` says. The module's docstring is the full text, and the note at NOTE_URL has the protocol.
HELP = f"""\
Record what the robot sends by itself: one JSON line for each message, with
its arrival time, its topic, its sequence number and the fields that it sets.
It sends no command of its own: no joystick stream, no video, no joystick
frame of nebi's motion layer (none at its end either), nothing under /cmd/vt/.
Its only messages are the three queries of the connection.

But the heartbeats of the transport carry, as in every nebi session, the
stand or fold value that nebi last sent to this robot, and no pause. On a
robot that something else folded, stood up or paused since nebi last sent to
it (the official app, a button), connecting can stand it up, fold it or
release the pause. Seen on the simulator, not checked on an LZ100. Read the
protocol, which starts with a precondition, before you run it:
{NOTE_URL}

--posture seated|standing says where the robot is, and bit 59 of the
heartbeats is then your answer (seated 1, standing 0), saved as the last value
that nebi sent to this robot. Without it, on a terminal, the command asks,
pre-filled from the latch with its age; without a terminal it keeps the latch
and warns, on stderr and as posture_warning in the report. A wrong answer is
not refused: the warning of the first posture report says so. What an LZ100
does with the first heartbeat is not checked
(https://github.com/mmaudet/nebi/issues/10).

It prints the line of that first heartbeat on stderr: bits 59 and 58 as sent,
and where each comes from (the latch entry of this robot and its age, another
robot's entry, or none). It warns, once, when the first posture report differs
from it (FOLDED with bit 59 at 0, BALANCING with it at 1): the robot may have
been changed outside nebi, or bit 59 was a guess that nebi had no entry of its
own for. The report has both. It changes no bit. The warning only helps if a
robot reports its posture before it acts on the first heartbeat, which nobody
has checked on an LZ100 (https://github.com/mmaudet/nebi/issues/10).

It ends after --duration seconds, on Ctrl-C, or when the link is lost, and
prints the file, how it ended and the count of messages per topic."""

EPILOG = """\
The recording settles the six points of github.com/mmaudet/nebi/issues/75
that depend on what an LZ100 sends: the unit of a box, the kind flag (only
with an animal in view), the function status, the recording version, the
severity of a fault (only if a fault is active) and the lost entry (only if
the robot keeps one while nothing is selected). After issue 113, it also says
whether a snapshot answers the query of the connection.

It cannot check topics that nebi does not list, bit 59, the Detect numbers, or
standing up with the cable plugged in.

""" + textwrap.fill(FILE_WARNING, 78)


def message_fields(message: Message) -> dict[str, Any]:
    """The fields that `message` sets, by name, as values that JSON holds. A field that it leaves out is not there, and one
    that it sets to 0 is. A repeated field is a list, a nested message a dict, a `bytes` field a string of hex."""
    return {field.name: _value(field, value) for field, value in message.ListFields()}


def _value(field: FieldDescriptor, value: Any) -> Any:
    if field.is_repeated:
        return [_single(field, item) for item in value]
    return _single(field, value)


def _single(field: FieldDescriptor, value: Any) -> Any:
    """One value of `field`, which is an item when the field is repeated."""
    if field.type == FieldDescriptor.TYPE_MESSAGE:
        return message_fields(value)
    if field.type == FieldDescriptor.TYPE_BYTES:
        return _hex(bytes(value))
    if field.type in (FieldDescriptor.TYPE_FLOAT, FieldDescriptor.TYPE_DOUBLE):
        return _real(value, float32=field.type == FieldDescriptor.TYPE_FLOAT)
    return value


def _hex(raw: bytes) -> str:
    if len(raw) <= MAX_BYTES:
        return raw.hex()
    return f"{raw[:MAX_BYTES].hex()}...({len(raw)} bytes)"


def _real(value: float, *, float32: bool) -> float | str:
    """`value` as JSON holds it. A 32-bit float has the fewest digits that read back as the same 32-bit float, so that 0.3 is not
    written as 0.30000001192092896. A number that is not finite is a text, as in the JSON of protobuf."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if float32:
        for digits in range(1, 10):
            short = float(f"{value:.{digits}g}")
            with contextlib.suppress(OverflowError):
                if struct.unpack("<f", struct.pack("<f", short))[0] == value:
                    return short
    return value


class Recorder:
    """The listener for `bus.subscribe_all`: one JSON line in `out` for each message that arrives, flushed at once.

    The bus calls it on the event loop, so it never races the close of the file. After a write fails it writes nothing more, and
    `on_failure` is called once with the error, since a recording that lost a line is not a recording."""

    def __init__(
        self,
        out: TextIO,
        *,
        clock: Callable[[], float] = time.time,
        on_failure: Callable[[OSError], None] | None = None,
    ) -> None:
        self._out = out
        self._clock = clock
        self._on_failure = on_failure
        self.counts: Counter[str] = Counter()
        self.failure: OSError | None = None

    def __call__(self, topic: str, message: Message, seq: int) -> None:
        if self.failure is not None:
            return
        data = getattr(message, "data", None)
        record = {
            "t": round(self._clock(), 3),
            "topic": topic,
            "seq": seq,
            "data": message_fields(data) if data is not None else {},
        }
        try:
            self._out.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")
            self._out.flush()
        except OSError as exc:
            self.failure = exc
            if self._on_failure is not None:
                self._on_failure(exc)
            return
        self.counts[topic] += 1


@dataclass(frozen=True)
class TapResult:
    """How a recording went. `stopped` says how it ended (`detail` says which fault, when one did), `seconds` is the time from
    the connection to the end, `counts` the messages written per topic and `sent` the messages that the connection published."""

    stopped: Stopped
    detail: str
    seconds: float
    started: float
    counts: dict[str, int]
    sent: dict[str, int]
    # The facts of the first heartbeat of the session (`nebi.first_heartbeat.FirstHeartbeat.to_dict`), and the warning that its
    # first posture report gave rise to, if it did. None when no heartbeat was sent.
    first_heartbeat: dict[str, Any] | None = None
    first_report_warning: str | None = None
    # The warning of a session that opened with no answer to "is Nebi seated or standing?" (`nebi_cli.posture.warn`): the latch
    # gave bit 59, and this says which value and where it came from. None when the command had an answer.
    posture_warning: str | None = None

    @property
    def ok(self) -> bool:
        return self.stopped in (Stopped.DURATION, Stopped.INTERRUPTED)

    def report(self, path: Path) -> dict[str, Any]:
        """What the command prints on stdout when a recording that went to `path` ends."""
        return {
            "ok": self.ok,
            "file": str(path),
            "started": datetime.fromtimestamp(self.started, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "seconds": self.seconds,
            "stopped": self.stopped.value,
            **({"detail": self.detail} if self.detail else {}),
            "messages": sum(self.counts.values()),
            "received": self.counts,
            "sent": self.sent,
            **(
                {
                    "first_heartbeat": self.first_heartbeat,
                    "first_report_warning": self.first_report_warning,
                    "posture_warning": self.posture_warning,
                }
                if self.first_heartbeat is not None
                else {}
            ),
        }


async def record(
    client: AsyncNebiClient,
    out: TextIO,
    *,
    duration: float | None,
    stop: asyncio.Event | None = None,
    on_ready: Callable[[], None] | None = None,
) -> TapResult:
    """Connect `client` without the joystick stream and without video, write what its bus receives to `out`, close the client, and
    say how it ended.

    It ends after `duration` seconds from the connection (None: no limit), when `stop` is set, when the link is lost, or when
    `out` cannot be written, whichever is first. The recorder listens before the connection opens, so the answers to the queries
    of the connection are in `out`. Build the client with `auto_reconnect=False`: a reconnection builds a new bus, which the
    recorder does not listen to, so the recording ends at the first sign of one. `on_ready` is called once the connection is
    up."""
    ended = asyncio.Event()
    outcome: list[tuple[Stopped, str]] = []

    def end(stopped: Stopped, detail: str = "") -> None:
        if not outcome:
            outcome.append((stopped, detail))
        ended.set()

    recorder = Recorder(out, on_failure=lambda exc: end(Stopped.WRITE_FAILED, f"{type(exc).__name__}: {exc}"))
    sent: Counter[str] = Counter()
    started = time.time()
    forget = [
        client.bus.subscribe_all(recorder),  # before the connection: its own queries are answered within it
        client.add_publish_listener(lambda topic, _message: sent.update([topic])),
    ]
    waiting: list[asyncio.Future[Any]] = []
    unanswered: str | None = None
    try:
        await client.connect(start_joystick_stream=False, auto_start_video=False)
        connected = time.monotonic()
        unanswered = posture.warn(client.first_heartbeat)  # said at once: the first heartbeat is sent, and the recording starts
        forget.append(client.add_stage_listener(lambda stage, detail, _error: _on_stage(stage, detail, end)))
        if not client.connected:
            end(Stopped.LINK_LOST, "the link was lost as the connection was made")
        if on_ready is not None:
            on_ready()

        waiting = [asyncio.ensure_future(ended.wait())]
        if stop is not None:
            waiting.append(asyncio.ensure_future(stop.wait()))
        done, _pending = await asyncio.wait(waiting, timeout=duration, return_when=asyncio.FIRST_COMPLETED)
        end(
            Stopped.INTERRUPTED if done else Stopped.DURATION
        )  # the first ending stays: a fault that came first is not turned into this
        seconds = time.monotonic() - connected
    finally:
        for future in waiting:
            future.cancel()
        for unsubscribe in forget:
            unsubscribe()
        await client.close()
    stopped, detail = outcome[0]
    facts = client.first_heartbeat  # still there when the client is closed
    return TapResult(
        stopped,
        detail,
        round(seconds, 1),
        started,
        dict(sorted(recorder.counts.items())),
        dict(sorted(sent.items())),
        facts.to_dict() if facts is not None else None,
        client.first_report_warning,
        unanswered,
    )


def _on_stage(stage: ConnectionStage, detail: str, end: Callable[[Stopped, str], None]) -> None:
    if stage in (ConnectionStage.ERROR, ConnectionStage.RECONNECTING):
        end(Stopped.LINK_LOST, detail)


def create_file(path: Path) -> TextIO:
    """`path` opened for writing: new, readable by its owner only (see `FILE_WARNING`), and never in place of another file or a
    link. `FileExistsError` says that something is there."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        return os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise


def default_output(now: datetime | None = None) -> Path:
    """Where a recording goes when no file is given: `taps/` in nebi's cache folder, named after the time, in UTC."""
    return CACHE_DIR / "taps" / f"tap-{(now or datetime.now(UTC)):%Y%m%dT%H%M%SZ}.jsonl"


def stop_on_signals(stop: asyncio.Event) -> Callable[[], None]:
    """Ctrl-C and SIGTERM set `stop`, so that the recording ends and its file is whole, instead of the process dying with a line
    half written. A second one, while the robot is still being closed, ends the process. Returns the function that puts the
    signals back as they were. Nothing is changed outside the main thread, or where the loop takes no signal handler."""
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []

    def on_signal() -> None:
        if stop.is_set():
            raise KeyboardInterrupt
        stop.set()

    if threading.current_thread() is threading.main_thread():
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.add_signal_handler(sig, on_signal)
                installed.append(sig)

    def restore() -> None:
        for sig in installed:
            loop.remove_signal_handler(sig)

    return restore
