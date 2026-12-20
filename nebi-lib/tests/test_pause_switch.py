"""`PauseSwitch`: an emergency stop holds until a release, whichever way the robot reads joystick bit 58."""

from __future__ import annotations

import itertools
from collections import deque
from types import SimpleNamespace

import pytest

from nebi.domains import _pause
from nebi.domains._pause import PauseSwitch

TICK_S = 0.05
SHOWN_WITHIN_S = 0.2  # an LZ100 shows a change of the bit in its status within this time


class World:
    """A `PauseSwitch` and a robot that receives its bit at every tick, on a clock of their own.

    `reading` is how the robot takes the bit: "level" (1 = paused), "change" (each change flips the pause) or "deaf" (it takes
    no notice). Its status comes every 0.1 s and arrives 0.1 s late, so that a status sent before a change arrives after it.
    `silent`: it never reports."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, reading: str = "change", *, silent: bool = False) -> None:
        self.now = 100.0
        monkeypatch.setattr(_pause, "time", SimpleNamespace(monotonic=lambda: self.now))
        self.switch = PauseSwitch()
        self.reading = reading
        self.silent = silent
        self.paused = False
        self.changes = 0
        self._last_bit = self.switch.bit
        self._on_the_way: deque[tuple[float, bool]] = deque()
        self._ticks = 0

    def run(self, seconds: float) -> None:
        for _ in range(round(seconds / TICK_S)):
            self._tick()

    def _tick(self) -> None:
        bit = self.switch.bit
        if bit != self._last_bit:
            self.changes += 1
            self.paused = {"level": bit, "change": not self.paused, "deaf": self.paused}[self.reading]
        self._last_bit = bit
        if self._ticks % 2 == 0 and not self.silent:
            self._on_the_way.append((self.now + 0.1, self.paused))
        self._ticks += 1
        self.now += TICK_S
        while self._on_the_way and self._on_the_way[0][0] <= self.now:
            self.switch.report(self._on_the_way.popleft()[1])

    def new_session(self) -> None:
        self._on_the_way.clear()
        self.switch.new_session()


@pytest.mark.parametrize("silent", [False, True], ids=["reports", "silent"])
@pytest.mark.parametrize("reading", ["level", "change"])
def test_the_robot_is_paused_exactly_when_the_last_thing_asked_was_a_stop(monkeypatch, reading, silent) -> None:
    """Every run of four presses, 50 ms to 5 s apart: none of them makes a stop let go, not even for a moment."""
    for presses in itertools.product(("stop", "release"), repeat=4):
        for gaps in itertools.product((0.05, 0.3, 5.0), repeat=4):
            world = World(monkeypatch, reading, silent=silent)
            world.run(0.5)
            for press, gap in zip(presses, gaps, strict=True):
                getattr(world.switch, press)()
                world.run(TICK_S)  # the next frame carries the bit
                for _ in range(round(gap / TICK_S)):
                    assert world.paused == (press == "stop"), (presses, gaps)
                    world.run(TICK_S)


def test_a_robot_that_never_reports_gets_one_change_per_decision(monkeypatch) -> None:
    world = World(monkeypatch, silent=True)
    for _ in range(5):
        world.switch.stop()
        world.run(2.0)
    assert (world.changes, world.switch.holds, world.switch.reported) == (1, True, None)

    for _ in range(3):
        world.switch.release()
        world.run(2.0)
    assert (world.changes, world.switch.holds, world.switch.reported) == (2, False, None)


def test_a_robot_that_takes_no_notice_of_the_bit_gets_one_change_too(monkeypatch) -> None:
    world = World(monkeypatch, reading="deaf")
    for _ in range(5):
        world.switch.stop()
        world.run(2.0)
    assert (world.changes, world.switch.holds, world.switch.reported) == (1, True, False)

    world.switch.release()
    world.run(TICK_S)
    assert (world.changes, world.switch.holds) == (2, False)


def test_a_stop_is_not_confirmed_by_what_the_robot_said_of_an_earlier_one(monkeypatch) -> None:
    world = World(monkeypatch)
    world.switch.stop()
    world.run(2.0)
    world.switch.release()
    world.switch.stop()  # at once: the last word of the robot is about the first stop
    assert world.switch.reported is None

    world.run(2.0)
    world.switch.release()
    world.run(2.0)
    world.reading = "deaf"
    changes = world.changes
    for _ in range(3):
        world.switch.stop()
        world.run(2.0)
    assert (world.changes, world.switch.holds, world.switch.reported) == (changes + 1, True, False)


def test_a_pause_that_nebi_did_not_ask_for_is_kept_by_a_stop_and_ended_by_a_release(monkeypatch) -> None:
    world = World(monkeypatch)
    world.paused = True  # with the robot's remote, or the phone app
    world.run(1.0)
    world.switch.stop()
    world.run(1.0)
    assert (world.changes, world.paused, world.switch.reported) == (0, True, True)

    world.switch.release()
    world.run(1.0)
    assert (world.changes, world.paused, world.switch.reported) == (1, False, False)


def test_a_stop_acts_again_once_something_else_has_ended_the_pause(monkeypatch) -> None:
    world = World(monkeypatch)
    world.switch.stop()
    world.run(3.0)
    world.paused = False  # with the robot's remote, or the phone app
    world.run(1.0)
    assert world.switch.holds is False

    world.switch.stop()
    world.run(SHOWN_WITHIN_S)
    assert (world.changes, world.paused) == (2, True)


def test_a_release_that_the_robot_did_not_follow_can_be_asked_again(monkeypatch) -> None:
    world = World(monkeypatch)
    world.switch.stop()
    world.run(3.0)
    world.switch.release()
    world.run(TICK_S)
    world.paused = True  # something else paused it at the same moment
    world.run(2.0)
    assert (world.switch.holds, world.switch.reported) == (True, True)

    world.switch.release()
    world.run(1.0)
    assert world.paused is False


@pytest.mark.parametrize("reading", ["level", "change"])
def test_a_new_session_leaves_the_bit_and_the_pause_as_they_are(monkeypatch, reading) -> None:
    world = World(monkeypatch, reading)
    world.switch.stop()
    world.run(1.0)
    world.new_session()
    assert (world.switch.bit, world.switch.holds, world.switch.reported) == (True, True, None)

    for _ in range(3):
        world.switch.stop()
        world.run(1.0)
    assert (world.changes, world.paused, world.switch.reported) == (1, True, True)


@pytest.mark.parametrize("confirmed_before", [True, False])
def test_a_pause_that_ended_with_the_session_can_be_set_again(monkeypatch, confirmed_before) -> None:
    world = World(monkeypatch)
    world.switch.stop()
    if confirmed_before:
        world.run(1.0)
    else:
        world._last_bit = world.switch.bit  # the link was already dead: the robot never saw the change
    world.paused = False
    world.new_session()
    world.run(0.5)
    assert world.switch.holds is True  # too early to tell: the first status may precede the first frame

    world.run(2.0)
    assert (world.switch.holds, world.switch.reported) == (False, False)
    world.switch.stop()
    world.run(SHOWN_WITHIN_S)
    assert world.paused is True


def test_a_new_session_believes_at_once_a_robot_that_is_already_paused(monkeypatch) -> None:
    world = World(monkeypatch)
    world.paused = True
    world.new_session()
    world.run(0.3)
    world.switch.stop()
    world.run(1.0)
    assert (world.changes, world.paused) == (0, True)
