"""Persisted bit-59 (stand_up_fold) latch, per robot.

The robot remembers the last bit-59 value it received ACROSS client sessions (0->1 = fold, 1->0 = stand).
Every frame we send, including the UCP transport's own heartbeats from the moment a session opens, must
carry the last value we sent to THAT robot, or a reconnect can stand a folded robot up (seen 2026-11-16).

Keyed by robot host. key=None (simulator / loopback) means: no persistence, latch starts at 0. A shared
unkeyed file let the auto-started simulator overwrite the real robot's latch, which stood it up.

A person who connects can say whether the robot is seated or standing (`PostureAnswer`): that answer is bit 59 of the session's
first heartbeat instead of what the store gives (`answered`, `LatchSource.ANSWER`), and it is saved under the key once it is sent,
so the store still holds the last value that nebi sent to the robot. Nothing here or elsewhere infers an answer.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from nebi.types import RobotPostureState

logger = logging.getLogger(__name__)

BIT59 = 1 << 59  # RcJoystick stand_up_fold bit
_LOOPBACK = {"127.0.0.1", "localhost", "::1", ""}


class LatchSource(StrEnum):
    """Where the value of `read_latch` came from. `nebi.first_heartbeat` says it to the user, so a new source (a value that the
    robot gave at connection, a key that is its serial number) is one more member here and one more case there."""

    OWN = "own"  # the entry of the key that was asked for: the last value nebi sent to this robot
    BORROWED = "borrowed"  # no entry for the key: the entry saved last, another robot's or another address of this one
    NONE = "none"  # no entry at all, or no key: 0
    ANSWER = "answer"  # the person who connected said whether the robot is seated or standing (`PostureAnswer`)


class PostureAnswer(StrEnum):
    """What the person who connects says of the robot in front of them: seated (folded, legs down) or standing (balancing).

    The answer is the one source of bit 59 that a person gives: `seated` is bit 59 at 1 (fold) and `standing` is 0 (stand).
    Nothing in nebi infers it, from the latch, from a report or from the simulator: a program that has no answer leaves bit 59 to
    the store (`LatchSource.OWN`, `BORROWED` or `NONE`), and says so."""

    SEATED = "seated"
    STANDING = "standing"

    @property
    def stand_up_fold(self) -> bool:
        """The bit-59 value of the answer: True (fold) for seated, False (stand) for standing."""
        return self is PostureAnswer.SEATED

    @classmethod
    def for_latch(cls, stand_up_fold: bool) -> PostureAnswer:
        """The answer that a stored bit-59 value says: seated for True (fold), standing for False (stand)."""
        return cls.SEATED if stand_up_fold else cls.STANDING


def latch_for_posture(robot_state: int) -> bool | None:
    """The bit-59 value that a posture report agrees with: True (fold) for FOLDED, False (stand) for BALANCING, and None for any
    other state, which says nothing about it."""
    if robot_state == RobotPostureState.FOLDED:
        return True
    if robot_state == RobotPostureState.BALANCING:
        return False
    return None


def latch_key_for_host(host: str | None) -> str | None:
    """Persistence key for `host`'s latch; `None` (no persistence) for loopback / the simulator."""
    forced = os.environ.get("PYNEBI_LATCH_FORCE_KEY")       # tests: persist even for the loopback simulator
    if forced:
        return forced
    return None if host is None or host in _LOOPBACK or host.startswith("127.") else host


def latch_file() -> Path:
    """Latch store path (`PYNEBI_LATCH_FILE` overrides `~/.config/pynebi/stand_fold_latch.json`)."""
    return Path(os.environ.get("PYNEBI_LATCH_FILE", Path.home() / ".config" / "pynebi" / "stand_fold_latch.json"))


def _read() -> dict[str, Any]:
    try:
        d = json.loads(latch_file().read_text())
        return d if isinstance(d, dict) and isinstance(d.get("robots"), dict) else {"robots": {}}
    except (OSError, ValueError):
        return {"robots": {}}


@dataclass(frozen=True)
class LatchRead:
    """What the store gave for one key: the value of bit 59 to send, and where it came from (`LatchSource`)."""

    key: str | None  # the key that was asked for; None: no latch is kept for this host (loopback, the simulator)
    source: LatchSource
    stand_up_fold: bool
    entry_key: str | None = None  # the key of the entry that the value was read from: `key`, or another one when it was borrowed
    saved_at: float | None = None  # when that entry was saved, in Unix seconds; None without an entry, or when it has no time

    def apply(self, word: int) -> int:
        """`word` with bit 59 at the value that was read."""
        return (word | BIT59) if self.stand_up_fold else (word & ~BIT59)


def answered(key: str | None, answer: PostureAnswer) -> LatchRead:
    """The read of a session whose bit 59 is the answer of the person who connected, not a value of the store.

    Nothing is read: `entry_key` is the key that the answer is saved under once it is sent (`save_latch`), which is `key`, and
    None for a host that keeps no latch. It has no time: the answer is new."""
    return LatchRead(key, LatchSource.ANSWER, answer.stand_up_fold, key)


def read_latch(key: str | None) -> LatchRead:
    """Last bit-59 value sent to the robot `key` (or, for an unknown key, the most recently saved one), with its source."""
    if key is None:
        return LatchRead(None, LatchSource.NONE, False)
    robots = _read()["robots"]
    if key in robots:
        return _entry(key, LatchSource.OWN, key, robots[key])
    # Unknown host (e.g. the SoftAP 192.168.7.1 during setup-wifi, or a new DHCP address): it is almost always the
    # same robot, so start from the most recently saved value rather than 0. Starting at 0 after the official app
    # left the bit at 1 is a 1 -> 0 edge = stand up (2026-11-17: setup-wifi after using the app).
    if robots:
        latest_key, latest = max(robots.items(), key=lambda item: item[1].get("saved_at", 0))
        return _entry(key, LatchSource.BORROWED, latest_key, latest)
    return LatchRead(key, LatchSource.NONE, False)


def _entry(key: str, source: LatchSource, entry_key: str, entry: dict[str, Any]) -> LatchRead:
    saved_at = entry.get("saved_at")
    saved = float(saved_at) if isinstance(saved_at, int | float) and not isinstance(saved_at, bool) else None
    return LatchRead(key, source, bool(entry.get("stand_up_fold", False)), entry_key, saved)


def load_latch(key: str | None) -> bool:
    """Last bit-59 value sent to the robot `key` (or, for an unknown key, the most recently saved one)."""
    return read_latch(key).stand_up_fold


def save_latch(key: str | None, value: bool) -> None:
    """Persist the bit-59 value just sent to robot `key` (best effort: an unwritable store is logged, not raised)."""
    if key is None:
        return
    try:
        d = _read()
        d["robots"][key] = {"stand_up_fold": bool(value), "saved_at": time.time()}
        f = latch_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")  # per-process temp: concurrent savers can't clash
        tmp.write_text(json.dumps(d, indent=1))
        tmp.replace(f)
    except OSError as exc:
        logger.warning("Could not persist stand/fold latch for %s: %s", key, exc)
