"""What the first heartbeat of a session sends and where it comes from, and the check of the first posture report against it.

Every UCP session of nebi opens with a heartbeat that carries a joystick word (`nebi.transport.ucp`), before nebi has read any
posture report of the robot. Two of its bits are level bits, and nebi has to choose them without knowing the robot's state:

- Bit 59, stand or fold: the answer of the person who connected, when a program asked them whether the robot is seated or
  standing and told its client (`AsyncNebiClient.note_posture_answer`). Without an answer it is the last value that nebi sent to
  this robot, from the latch store (`nebi.latch`): with no entry for the robot's key it is the entry saved last, which may be
  another robot's, and with no entry at all it is 0. Nothing infers the answer.
- Bit 58, the pause: 0 in a session of a new client, or 1 when the same client reconnects with its pause on.

`first_heartbeat` gives these facts for one session, and `FirstHeartbeat.line` says them in one sentence: the UCP transport logs
it on the logger of this module, at INFO, each time it sends the first heartbeat, and `shown_on_stderr` prints that logger for
a program that sets no logging of its own. A program that keeps an emergency stop for a robot out of reach and sends it once the
session is up tells its client (`AsyncNebiClient.note_kept_stop`), so that the same line says it. Nothing here changes a bit or
sends a byte.

A program that asks the question offers a default from the store (`posture_default`, with the words that say where it comes
from and how old it is), and one whose session opened without an answer warns of it (`warn_unanswered`): the first heartbeat
carried what the latch gave, and a robot that is not where the latch says may be stood up or folded by it (not checked on an
LZ100, see below).

What the robot does with this heartbeat is not checked on an LZ100 (https://github.com/mmaudet/nebi/issues/10): the simulator
stands, folds or releases the pause as the bits say, and the record of two stand-ups of a real robot is in `nebi.latch`.
`first_report_warning` is the check that goes with it: the first posture report that reads FOLDED or BALANCING, against bit 59.
It only helps if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an LZ100 (#10):
a simulator that an app changed with joystick words obeys the first heartbeat before its first report, so the report agrees.
`docs/protocol/joystick-word.md` and `docs/protocol/passive-recording.md` say what is known and what is not.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

from nebi.latch import LatchRead, LatchSource, PostureAnswer, latch_for_posture, latch_key_for_host, read_latch
from nebi.types import JOY_ESTOP_BIT, JOY_STAND_FOLD_BIT

logger = logging.getLogger(__name__)

ISSUE_10 = "https://github.com/mmaudet/nebi/issues/10"  # what an LZ100 does with the first heartbeat is recorded there


class PauseSource(StrEnum):
    """Where bit 58 of the first heartbeat came from. Like `LatchSource` for bit 59, a new one is one more member here and one
    more case in `FirstHeartbeat`."""

    NEW_SESSION = "new_session"  # a session of a new client: no pause, the bit is 0
    KEPT_BY_CLIENT = "kept_by_client"  # the same client reconnects with its pause on: the bit stays at 1


class KeptStop(StrEnum):
    """The emergency stop that a program keeps for a robot out of reach and sends once the session is up, as it tells its client
    (`AsyncNebiClient.note_kept_stop`). It is told before the connection, when the program does not know yet whether the robot
    that answers is the one that the stop is meant for, and again after the stop went out."""

    WAITING = "waiting"  # kept: it goes out once the session is up, if it is meant for this robot
    SENT = "sent"  # it went out after the first heartbeat of this session


@dataclass(frozen=True)
class FirstHeartbeat:
    """The facts of the first heartbeat of one session."""

    # "host:port" of the robot that it went to.
    target: str
    # Stand or fold, as sent: 0 stand, 1 fold.
    bit_59: int
    # The pause, as sent: 0 none, 1 paused.
    bit_58: int
    # The key of this robot in the latch store. None: no latch is kept for this host (loopback, simulator).
    latch_key: str | None
    # Where bit 59 came from.
    latch_source: LatchSource
    # The key of the entry that bit 59 was read from (another robot's when it was borrowed). None without one.
    latch_entry: str | None
    # Now minus `saved_at` of that entry. None without an entry, or when it has no time.
    latch_age_s: float | None
    # Where bit 58 came from.
    pause_source: PauseSource
    # The stop that the program keeps for this robot, which goes out after this heartbeat (the cockpit's kept stops). None: none.
    kept_stop: KeptStop | None = None

    def to_dict(self) -> dict[str, Any]:
        """The facts and their sentence, as JSON holds them."""
        return {**asdict(self), "line": self.line()}

    def line(self) -> str:
        """The sentence that every entry point shows at a connection."""
        return f"First heartbeat to {self.target}: {self.describe()}"

    def describe(self) -> str:
        """The two bits and where each comes from, and the stop that the program keeps for this robot, if it does."""
        fold = "fold" if self.bit_59 else "stand"
        pause = "paused" if self.bit_58 else "not paused"
        text = (
            f"bit 59 at {self.bit_59} ({fold}), {self._latch_words()}; bit 58 at {self.bit_58} ({pause}), {self._pause_words()}"
        )
        if self.kept_stop is not None:
            text += f"; {_stop_words(self.kept_stop)}"
        return text

    def _latch_words(self) -> str:
        match self.latch_source:
            case LatchSource.ANSWER:
                # what it is saved as is `latch_entry`, and there is none for an address that keeps no latch
                answer = PostureAnswer.for_latch(bool(self.bit_59))
                if self.latch_entry is None:
                    return (
                        f"the answer of the person who connected ({answer}), not saved: no latch is kept for a loopback address "
                        "or the simulator"
                    )
                return f"the answer of the person who connected ({answer}), saved as the entry of {self.latch_entry}"
            case _ if self.latch_key is None:
                return "no latch is kept for a loopback address or the simulator, so it starts at 0"
            case LatchSource.OWN:
                return f"the last value nebi sent to {self.latch_key}{self._saved()}"
            case LatchSource.BORROWED:
                return (
                    f"borrowed from the entry of {self.latch_entry}, the latest one{self._saved()}, "
                    f"as there is none for {self.latch_key}"
                )
            case LatchSource.NONE:
                return f"the latch has no entry for {self.latch_key}, nor for any other robot, so it starts at 0"

    def _saved(self) -> str:
        return ", saved at an unknown time" if self.latch_age_s is None else f", saved {_ago(self.latch_age_s)}"

    def _pause_words(self) -> str:
        match self.pause_source:
            case PauseSource.NEW_SESSION:
                return "a new session starts with no pause"
            case PauseSource.KEPT_BY_CLIENT:
                return "the pause of this client, which it keeps when it reconnects"


def _stop_words(kept_stop: KeptStop) -> str:
    match kept_stop:
        case KeptStop.WAITING:
            return "a stop that this program keeps goes out once the session is up, if it is meant for this robot"
        case KeptStop.SENT:
            return "a stop that this program kept for this robot went out after this heartbeat"


def _ago(seconds: float) -> str:
    whole = int(seconds)
    if whole < 60:
        return f"{whole} s ago"
    if whole < 3600:
        return f"{whole // 60} min {whole % 60} s ago"
    if whole < 86400:
        return f"{whole // 3600} h {whole % 3600 // 60} min ago"
    return f"{whole // 86400} d {whole % 86400 // 3600} h ago"


def first_heartbeat(
    word: int,
    latch: LatchRead,
    *,
    target: str,
    pause_source: PauseSource = PauseSource.NEW_SESSION,
    kept_stop: KeptStop | None = None,
    now: float | None = None,
) -> FirstHeartbeat:
    """The facts of the first heartbeat of a session.

    `word` is the joystick word that it carries, and the two bits are read from it, so they are what is sent. `latch` is what
    the store gave for bit 59 when the word was made, and says where it came from, and `pause_source` says where bit 58 did.
    `kept_stop` is for a program that keeps a stop for this robot, which goes out after the heartbeat. The age of the entry is
    `now` (the time by default) minus the time that it was saved, and is 0 for an entry saved in the future."""
    at = time.time() if now is None else now
    return FirstHeartbeat(
        target=target,
        bit_59=(word >> JOY_STAND_FOLD_BIT) & 1,
        bit_58=(word >> JOY_ESTOP_BIT) & 1,
        latch_key=latch.key,
        latch_source=latch.source,
        latch_entry=latch.entry_key,
        latch_age_s=None if latch.saved_at is None else round(max(0.0, at - latch.saved_at), 1),
        pause_source=pause_source,
        kept_stop=kept_stop,
    )


def first_report_warning(facts: FirstHeartbeat, robot_state: int) -> str | None:
    """The warning for the first posture report of a session, or None when it agrees with the heartbeats.

    It differs in the pair that `MotionController._reconcile_latch` reads the same report for (`nebi.latch.latch_for_posture`):
    FOLDED with bit 59 at 0 (stand), or BALANCING with it at 1 (fold). Any other state says nothing here. The text names both
    values, and says what the difference can mean for where bit 59 came from: a value that nebi sent to this robot can be out of
    date, and a value that nebi had no entry for was a guess. It is a message only: no bit changes and nothing is sent."""
    fold_reported = latch_for_posture(robot_state)
    if fold_reported is None or fold_reported == bool(facts.bit_59):
        return None
    report = "FOLDED" if fold_reported else "BALANCING"
    sent = "fold" if facts.bit_59 else "stand"
    return (
        f"The first posture report of this session from {facts.target} says {report}, but the heartbeats carried bit 59 at "
        f"{facts.bit_59} ({sent}). {_what_it_can_mean(facts)} This warning changes no bit and sends nothing."
    )


def _what_it_can_mean(facts: FirstHeartbeat) -> str:
    match facts.latch_source:
        case LatchSource.ANSWER:
            return (
                "Bit 59 was the answer of the person who connected "
                f"({PostureAnswer.for_latch(bool(facts.bit_59))}): the answer may have been wrong, or the robot may have changed "
                "since it was given."
            )
        case _ if facts.latch_key is None:
            return (
                "Nebi keeps no latch for a loopback address or the simulator, so bit 59 started at 0: a guess, not a value that "
                "nebi sent to this robot."
            )
        case LatchSource.OWN:
            return (
                "The robot may have been changed outside nebi since nebi last sent to it (the official app, a button of the "
                "robot or of the remote)."
            )
        case LatchSource.BORROWED:
            return (
                f"Nebi had no entry of its own for this robot, so bit 59 was borrowed from the entry of {facts.latch_entry}: "
                "a guess, not a value that nebi sent to this robot."
            )
        case LatchSource.NONE:
            return (
                "Nebi had no entry for this robot, nor for any other, so bit 59 started at 0: a guess, not a value that nebi "
                "sent to this robot."
            )


NOT_KNOWN_YET = "the robot that answers"
"""The key that `posture_default` asks the store for when a program does not know the address of the robot yet: one that has no
entry, so that the store gives what it gives a robot that is new to it, and `words` name it as what it is."""


@dataclass(frozen=True)
class PostureDefault:
    """What the latch store says of the robot at one address, for a program that asks the person whether it is seated or
    standing: the answer to offer as a default, and the words that say where it comes from and how old it is."""

    # The key of the robot in the store. None: no latch is kept for this address (loopback, the simulator), or it is not known
    # yet.
    key: str | None
    # Where `answer` comes from: OWN, BORROWED or NONE. Never ANSWER: it is not a session.
    source: LatchSource
    # The key of the entry that it was read from (another robot's when borrowed). None without one.
    entry: str | None
    # Now minus the time that the entry was saved. None without an entry, or when it has no time.
    age_s: float | None
    # What to offer. None when the store has no entry to say it: nothing is guessed, and the person has to say.
    answer: PostureAnswer | None
    # `source`, `entry` and `age_s` in the words of the line of a first heartbeat.
    words: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def posture_default(host: str | None, *, now: float | None = None) -> PostureDefault:
    """What the store says of the robot at `host`, for a program that asks whether it is seated or standing.

    It reads the entry that the first heartbeat of a session to `host` would carry when nobody answers (`nebi.latch.read_latch`
    under the key of `latch_key_for_host`), and says where it comes from in the words of the line of that heartbeat. A host that
    is None or blank is an address that is not known yet (a search of the network, Bluetooth): the entry saved last is offered,
    as for a robot that is new to the store, and the words say that the robot may be another one. A host that keeps no latch
    (loopback, the simulator) and a store without entries offer nothing. Nothing is read from the robot."""
    address = (host or "").strip()
    read = read_latch(latch_key_for_host(address or NOT_KNOWN_YET))
    facts = first_heartbeat(read.apply(0), read, target=address, now=now)
    return PostureDefault(
        key=None if read.key == NOT_KNOWN_YET else read.key,
        source=read.source,
        entry=read.entry_key,
        age_s=facts.latch_age_s,
        answer=None if read.source is LatchSource.NONE else PostureAnswer.for_latch(read.stand_up_fold),
        words=facts._latch_words(),
    )


def unanswered_warning(facts: FirstHeartbeat, *, say_it: str) -> str:
    """The warning for a session that opened without an answer to "is the robot seated or standing?", and with no answer to give:
    bit 59 of its first heartbeat is what the latch gave (`facts` say which value, and where it came from), and a robot that is
    not where that says may be stood up or folded by it, which is not checked on an LZ100. `say_it` is how this program takes
    an answer (its own words). The text changes no bit and sends nothing."""
    fold = "fold" if facts.bit_59 else "stand"
    posture = PostureAnswer.for_latch(bool(facts.bit_59))
    return (
        f"Nobody said whether the robot is seated or standing, so the first heartbeat to {facts.target} carried bit 59 at "
        f"{facts.bit_59} ({fold}): {facts._latch_words()}. If the robot is not {posture} now, that heartbeat may stand it up or "
        f"fold it (not checked on an LZ100, {ISSUE_10}). {say_it}"
    )


def warn_unanswered(facts: FirstHeartbeat, *, say_it: str) -> str:
    """`unanswered_warning`, put in the log of this module at WARNING (where `shown_on_stderr` prints it, and a server's log
    has it), and returned for the reply of the program."""
    text = unanswered_warning(facts, say_it=say_it)
    logger.warning("%s", text)
    return text


class _StderrHandler(logging.Handler):
    """Prints each record on whatever `sys.stderr` is when it arrives, after `prefix`, a warning marked as one."""

    def __init__(self, prefix: str) -> None:
        super().__init__()
        self.prefix = prefix

    def emit(self, record: logging.LogRecord) -> None:
        try:
            mark = "warning: " if record.levelno >= logging.WARNING else ""
            print(f"{self.prefix}{mark}{record.getMessage()}", file=sys.stderr, flush=True)
        except Exception:
            self.handleError(record)


@contextlib.contextmanager
def shown_on_stderr(prefix: str) -> Iterator[None]:
    """For the length of the block, print the lines of this module's logger on stderr, each after `prefix`.

    For a program that sets no logging of its own (`nebi tools`, `nebi-cockpit serve`): without it, the line of a connection,
    which is at INFO, is not shown, and a warning is shown bare. A program that sets its own logging (the daemon's) needs none."""
    handler = _StderrHandler(prefix)
    level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        yield
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
