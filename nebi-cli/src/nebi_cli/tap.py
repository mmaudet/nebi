"""`nebi tools tap`: record what the robot sends by itself, and send nothing that moves it.

    nebi tools tap [--duration SECONDS] [--output FILE] [the connection options of `nebi tools status`, except --flow]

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

What it sends. The connection publishes `/cmd/common/get_version_req` and `/cmd/robot/sn_req` when it opens, and
`/status/hms/query_active` 0.3 s after it, and again after each HMS event, at most once in 2 s. Their answers are in the file,
since the recorder is listening before the connection opens. It sends no `/cmd/rc/joystick` frame of nebi's motion layer, the
end of the session included (`MotionController.neutral_at_session_end` in nebi-lib), and nothing under `/cmd/vt/`, so it starts
no video. It connects over the direct link only: the other flows connect with the video and the joystick stream on.

The UCP transport sends joystick words of its own. From the moment a session opens, its heartbeats and acknowledgements carry the
hold word: the sticks centred, the latched bits as they were. So this session sends joystick words too, as `nebi tools status`
does. Upstream's comment in `ucp.py` says that the robot publishes each of them as `/cmd/rc/joystick`, and nobody checked it on an
LZ100. What the robot does with them is not checked, nor whether it streams video to a session that asked for none, since every
word that nebi sends keeps the live view on (`docs/protocol/joystick-word.md`).

What the recording can settle on https://github.com/mmaudet/nebi/issues/75, if the protocol below is followed:

- The unit of a box: whether `width` and `height` in `/data/tracking/target_data` are fractions of the image, as Mondo's
  reference says (its `protocol-reference.en.md`), or something else.
- The kind of a target: bit 0 of `reserved_state_flags` of an entry. Only an animal in view shows whether a pet sets it.
- Whether `/status/function/status` arrives, and what it says next to `/status/scheduler/status`.
- The recording version: whether `/status/camera/status` carries `record_response_version` (field 27), and what it says.
- What the target list holds with nobody in view, and what it keeps of a person who has left the image.
- Whether `/status/hms/active_snapshot` answers the query of the connection, and what its severities and `recovery_state` say.
  The query goes without a header only after https://github.com/mmaudet/nebi/issues/113, so the answer waits for it.

What it cannot do. It lists only what nebi lists, so a topic that nebi does not know is dropped, not recorded. It cannot tell
how bit 59 of the joystick word works, since that takes a joystick word of nebi's own, nor what 0, 1 and 2 select on
`/cmd/tracking/model_switch_cmd` (the Detect numbers), since that takes a request, nor whether the robot stands up with the
cable plugged in, since that takes a stand-up. Those checks stay on https://github.com/mmaudet/nebi/issues/10.

The protocol. The robot has no other controller during the recording: no cockpit, no phone app, no `nebi up`. Note its posture
(standing, seated or folded) and whether the cable is plugged in. Start the command before anyone is in view, and wait for the
line on stderr that says that it is recording. One person stands still in view for 10 s, then leaves and stays out of view for
10 s. With an animal, the same, alone, afterwards. Stop 10 s after the last one left. Note any fault that the robot reports,
`0xF0030402` (control lost) above all: what it does with a session that sends no frame of nebi's motion layer is not checked.

The file stays on this computer. It may hold the names of networks, addresses and the serial number of the robot (the answers to
the queries of the connection, and the Wi-Fi and the network status): nobody checked what an LZ100 sends, so read it before you
post any part of it, and post numbers only.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import signal
import struct
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TextIO

from google.protobuf.descriptor import FieldDescriptor
from google.protobuf.message import Message

from nebi.client import AsyncNebiClient
from nebi.types import ConnectionStage
from nebi_cli.settings import CACHE_DIR

DEFAULT_DURATION_S = 600.0
MAX_BYTES = 256  # of one `bytes` field that the file keeps: audio and images would fill a disk

# How a recording ended. The first two are what was asked for, the others are faults.
DURATION, INTERRUPTED, LINK_LOST, WRITE_FAILED = "duration", "interrupted", "link_lost", "write_failed"

# What `nebi tools tap --help` says. The module's docstring is the full text, and README.md of nebi-cli gives the short form.
HELP = """\
Record what the robot sends by itself: one JSON line for each message, with
its arrival time, its topic, its sequence number and the fields that it sets.
It connects over the direct link with no joystick stream and no video, and
sends nothing that moves the robot: no joystick frame of nebi's motion layer
(none at its end either) and nothing under /cmd/vt/. The heartbeats of the
transport still carry their hold word, as in `nebi tools status`. It ends
after --duration seconds, on Ctrl-C, or when the link is lost, and prints the
file, how it ended and the count of messages per topic."""

PROTOCOL_HELP = """\
protocol, for the recording that github.com/mmaudet/nebi/issues/75 waits for:
  1. No other controller on the robot: no cockpit, no phone app, no
     `nebi up`. Note its posture, and whether the cable is plugged in.
  2. Start this command before anyone is in view, and wait for the line that
     says that it is recording.
  3. One person stands still in view for 10 s, then leaves and stays out of
     view for 10 s.
  4. With an animal: the same, alone, afterwards.
  5. Press Ctrl-C 10 s after the last one left.
  6. Note any fault that the robot reports, 0xF0030402 (control lost) above
     all.

It cannot check topics that nebi does not list, bit 59, the Detect numbers,
or standing up with the cable plugged in.

The file stays on this computer. It may hold network names, addresses and the
serial number (not checked): read it before you post any part of it, and post
numbers only."""


def message_fields(message: Message) -> dict[str, Any]:
    """The fields that `message` sets, by name, as values that JSON holds. A field that it leaves out is not there, and one
    that it sets to 0 is. A repeated field is a list, a nested message a dict, a `bytes` field a string of hex."""
    return {field.name: _value(field, value) for field, value in message.ListFields()}


def _value(field: FieldDescriptor, value: Any) -> Any:
    if field.is_repeated:
        return [_single(field, item) for item in value]
    return _single(field, value)


def _single(field: FieldDescriptor, value: Any) -> Any:
    if field.type == FieldDescriptor.TYPE_MESSAGE:
        return message_fields(value)
    if field.type == FieldDescriptor.TYPE_BYTES:
        return _hex(bytes(value))
    if field.type in (FieldDescriptor.TYPE_FLOAT, FieldDescriptor.TYPE_DOUBLE):
        return _real(value, single=field.type == FieldDescriptor.TYPE_FLOAT)
    return value


def _hex(raw: bytes) -> str:
    if len(raw) <= MAX_BYTES:
        return raw.hex()
    return f"{raw[:MAX_BYTES].hex()}...({len(raw)} bytes)"


def _real(value: float, *, single: bool) -> float | str:
    """`value` as JSON holds it. A 32-bit float has the fewest digits that read back as the same 32-bit float, so that 0.3 is not
    written as 0.30000001192092896. A number that is not finite is a text, as in the JSON of protobuf."""
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    if single:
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
    """How a recording went. `stopped` is DURATION or INTERRUPTED when it ended as asked, LINK_LOST or WRITE_FAILED when a fault
    ended it (`detail` says which), and `seconds` is the time from the connection to the end."""

    stopped: str
    detail: str
    seconds: float
    started: float
    counts: dict[str, int]
    sent: dict[str, int]

    @property
    def ok(self) -> bool:
        return self.stopped in (DURATION, INTERRUPTED)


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
    outcome: list[tuple[str, str]] = []

    def end(stopped: str, detail: str = "") -> None:
        if not outcome:
            outcome.append((stopped, detail))
        ended.set()

    recorder = Recorder(out, on_failure=lambda exc: end(WRITE_FAILED, f"{type(exc).__name__}: {exc}"))
    sent: Counter[str] = Counter()
    started = time.time()
    forget = [
        client.bus.subscribe_all(recorder),  # before the connection: its own queries are answered within it
        client.add_publish_listener(lambda topic, _message: sent.update([topic])),
    ]
    waiting: list[asyncio.Future[Any]] = []
    try:
        await client.connect(start_joystick_stream=False, auto_start_video=False)
        connected = time.monotonic()
        forget.append(client.add_stage_listener(lambda stage, detail, _error: _on_stage(stage, detail, end)))
        if not client.connected:
            end(LINK_LOST, "the link was lost as the connection was made")
        if on_ready is not None:
            on_ready()

        waiting = [asyncio.ensure_future(ended.wait())]
        if stop is not None:
            waiting.append(asyncio.ensure_future(stop.wait()))
        done, _pending = await asyncio.wait(waiting, timeout=duration, return_when=asyncio.FIRST_COMPLETED)
        end(INTERRUPTED if done else DURATION)  # the first ending stays: a fault that came first is not turned into this
        seconds = time.monotonic() - connected
    finally:
        for future in waiting:
            future.cancel()
        for unsubscribe in forget:
            unsubscribe()
        await client.close()
    stopped, detail = outcome[0]
    return TapResult(
        stopped, detail, round(seconds, 1), started, dict(sorted(recorder.counts.items())), dict(sorted(sent.items()))
    )


def _on_stage(stage: ConnectionStage, detail: str, end: Callable[[str, str], None]) -> None:
    if stage in (ConnectionStage.ERROR, ConnectionStage.RECONNECTING):
        end(LINK_LOST, detail)


def create_file(path: Path) -> TextIO:
    """`path` opened for writing: new, readable by its owner only (it may hold network names and the serial number), and never
    in place of another file or a link. `FileExistsError` says that something is there."""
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
