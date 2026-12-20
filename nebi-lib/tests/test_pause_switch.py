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

    `reading` is how the robot takes the bit: "level" (1 = paused), "change" (each change flips the pause), "change within a
    session" (the same, but the first bit of a session is only a starting point) or "deaf" (it takes no notice). Its status
    comes every 0.1 s and arrives 0.1 s late, so that a status sent before a change arrives after it. `silent`: it never
    reports."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, reading: str = "change", *, silent: bool = False) -> None:
        self.now = 100.0
        monkeypatch.setattr(_pause, "time", SimpleNamespace(monotonic=lambda: self.now))
        self.switch = PauseSwitch()
        self.reading = reading
        self.silent = silent
        self.paused = False
        self.changes = 0
        self.let_go = 0  # how many times a frame released the robot
        self._linked = self._streaming = True
        self._last_bit = self.switch.bit
        self._on_the_way: deque[tuple[float, bool]] = deque()
        self._ticks = 0

    def run(self, seconds: float) -> None:
        for _ in range(round(seconds / TICK_S)):
            self._tick()

    def _tick(self) -> None:
        bit = self.switch.next_bit()
        if self._linked and self._streaming:
            self._take(bit)
        if self._linked and self._ticks % 2 == 0 and not self.silent:
            self._on_the_way.append((self.now + 0.1, self.paused))
        self._ticks += 1
        self.now += TICK_S
        while self._on_the_way and self._on_the_way[0][0] <= self.now:
            self.switch.report(self._on_the_way.popleft()[1])

    def _take(self, bit: bool) -> None:
        if bit != self._last_bit:
            self.changes += 1
            was_paused = self.paused
            if self.reading == "level":
                self.paused = bit
            elif self.reading != "deaf":
                self.paused = not self.paused
            self.let_go += was_paused and not self.paused
        self._last_bit = bit

    def lose_link(self) -> None:
        """Nothing gets through any more. nebi does not know it yet."""
        self._linked = self._streaming = False
        self._on_the_way.clear()

    def restart(self) -> None:
        self.paused = self._last_bit = False

    def new_session(self) -> None:
        self._linked = True
        self.run(0.3)  # the robot speaks before it takes frames
        self._streaming = True
        if self.reading == "change within a session":
            self._last_bit = self.switch.bit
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
    assert world.switch.in_force is False

    world.switch.stop()
    world.run(SHOWN_WITHIN_S)
    assert (world.changes, world.paused) == (2, True)


def test_a_stop_asked_while_something_else_ends_the_pause_acts(monkeypatch) -> None:
    """Also when what the robot said before that arrives after the press."""
    for paused_ticks, later_ticks in itertools.product((60, 61), range(7)):
        world = World(monkeypatch)
        world.switch.stop()
        world.run(paused_ticks * TICK_S)
        world.paused = False
        world.run(later_ticks * TICK_S)
        world.switch.stop()
        world.run(0.5)
        assert (world.changes, world.paused) == (2, True), (paused_ticks, later_ticks)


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


@pytest.mark.parametrize("meanwhile", ["nothing", "a restart", "a pause with the remote"])
@pytest.mark.parametrize("earlier", [False, True], ids=["", "after a pause that the remote ended"])
@pytest.mark.parametrize("reading", ["level", "change", "change within a session"])
def test_an_outage_never_loses_a_stop_nor_lets_go_of_one(monkeypatch, reading, earlier, meanwhile) -> None:
    """Every run of presses before an outage, before nebi notices it, during it and after it, 50 ms to 3 s apart."""
    if earlier and reading == "level":
        pytest.skip("the remote cannot end a pause that every frame sets again")
    for presses in itertools.product((None, "stop", "release"), repeat=4):
        for gap in (0.05, 0.3, 3.0):
            case = presses, gap
            world = World(monkeypatch, reading)
            if earlier:
                world.switch.stop()
                world.run(2.0)
                world.paused = False
            world.run(0.5)
            for moment, press in enumerate(presses):
                if moment == 1:
                    world.lose_link()
                elif moment == 2:
                    world.switch.session_ended()
                elif moment == 3:
                    if meanwhile == "a restart":
                        world.restart()
                    elif meanwhile == "a pause with the remote":
                        world.paused = True
                    world.new_session()
                if press is not None:
                    getattr(world.switch, press)()
                world.run(gap)
            world.run(3.0)

            asked = [press for press in presses if press is not None]
            if asked and asked[-1] == "stop":
                assert (world.paused, world.switch.reported) == (True, True), case
            assert world.switch.in_force == world.paused, case  # what the page shows
            # Nor does a release go out later. The exception: nobody can tell whether a stop that left unseen has arrived, so the
            # next session may flip a pause that the remote has set. The stop goes out again right after.
            lost_stop = presses[1] == "stop" and meanwhile == "a pause with the remote"
            if "release" not in (presses[0], presses[1], presses[3]) and not lost_stop:
                assert world.let_go == 0, case


def test_a_stop_that_the_robot_still_holds_after_the_outage_is_not_sent_again(monkeypatch) -> None:
    for reading in ("level", "change", "change within a session"):
        world = World(monkeypatch, reading)
        world.switch.stop()
        world.run(1.0)
        world.lose_link()
        world.switch.session_ended()
        world.switch.stop()
        assert world.switch.unconfirmed
        world.new_session()
        for _ in range(3):
            world.run(1.0)
            world.switch.stop()
        assert (world.changes, world.paused, world.switch.reported) == (1, True, True), reading


@pytest.mark.parametrize(("silent", "within_s"), [(False, 0.8), (True, 1.1)], ids=["reports", "silent"])
def test_a_stop_asked_during_an_outage_goes_out_at_the_start_of_the_next_session(monkeypatch, silent, within_s) -> None:
    world = World(monkeypatch, "change within a session", silent=silent)
    world.lose_link()
    world.switch.session_ended()
    world.switch.stop()
    world.run(60.0)
    assert (world.switch.bit, world.switch.unconfirmed, world.paused) == (False, True, False)

    world.new_session()
    world.run(within_s)
    assert (world.changes, world.paused) == (1, True)


def test_a_robot_that_never_reports_is_not_sent_a_stop_again_after_an_outage(monkeypatch) -> None:
    """It may have kept the pause: a change of the bit could release it."""
    world = World(monkeypatch, silent=True)
    world.switch.stop()
    world.run(2.0)
    world.lose_link()
    world.switch.session_ended()
    world.new_session()
    world.run(3.0)
    assert (world.changes, world.paused, world.switch.unconfirmed) == (1, True, True)


def test_a_release_during_an_outage_takes_back_a_stop_that_has_not_left(monkeypatch) -> None:
    world = World(monkeypatch)
    world.lose_link()
    world.switch.session_ended()
    world.switch.stop()
    world.switch.release()
    assert world.switch.in_force is False

    world.new_session()
    world.run(3.0)
    assert (world.changes, world.paused, world.switch.in_force) == (0, False, False)


def test_a_pause_set_and_ended_with_the_remote_is_not_set_again_after_an_outage(monkeypatch) -> None:
    world = World(monkeypatch)
    world.paused = True
    world.run(1.0)
    assert world.switch.in_force
    world.lose_link()
    world.switch.session_ended()
    world.paused = False
    world.new_session()
    world.run(3.0)
    assert (world.changes, world.paused, world.switch.in_force) == (0, False, False)


def test_a_stop_does_not_flip_a_pause_that_a_new_session_has_not_seen_yet(monkeypatch) -> None:
    world = World(monkeypatch)
    world.lose_link()
    world.switch.session_ended()
    world.paused = True
    world.new_session()
    world.switch.stop()
    world.run(3.0)
    assert (world.changes, world.paused) == (0, True)
