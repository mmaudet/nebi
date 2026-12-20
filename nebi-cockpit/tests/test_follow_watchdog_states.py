"""The follow watchdog's transitions, one by one: a fake robot, an injected clock and the real 2 s and 1 s timings.

The tests are named after the transitions that `follow_watchdog.py` lists. `test_server_follow_watchdog.py` runs the same
watchdog end to end on the simulator; here the clock and the telemetry are driven by hand, so that a retry, a superseded
stop or a stale topic can be set up exactly.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from nebi.exceptions import NebiError
from nebi.types import NO_TARGET_ID, CameraSubMode, MissionId, RobotTelemetrySnapshot
from nebi_cockpit.follow_watchdog import (
    ARMED,
    CTRL_CMD,
    DISARMED,
    MISSION_REQUEST,
    SCHEDULER_STATUS,
    STOPPING,
    TRACKING_STATUS,
    FollowWatchdog,
    classify,
)

SPOTLIGHT = int(CameraSubMode.SPOTLIGHT)
MANUAL = int(CameraSubMode.MANUAL)
OTHER_MODES = [{"mission_id": int(MissionId.PET)}, {"sub_mode": int(CameraSubMode.EGO_INTERACTION)}]


def lock_msg(start_tracking: int = 1) -> Any:
    return SimpleNamespace(data=SimpleNamespace(start_tracking=start_tracking))


def mission_msg(sub_mode: int, mission_id: int = int(MissionId.CAMERA)) -> Any:
    return SimpleNamespace(data=SimpleNamespace(mission_id=mission_id, sub_mode=sub_mode))


class FakeRobot:
    """What the watchdog uses of `AsyncNebiClient`: the link flag, the telemetry, and the three release requests, which it is
    told of like every message that a real client publishes."""

    def __init__(self, on_publish: Callable[[str, Any], None], received_at: Callable[[], float]) -> None:
        self.on_publish = on_publish
        self.received_at = received_at
        self.connected = True
        self.telemetry = RobotTelemetrySnapshot()
        self.calls: list[str] = []
        self.manual_failures = self.unlock_failures = 0
        self.during_manual: Callable[[], None] | None = None
        self.during_unlock: Callable[[], None] | None = None
        self.motion = SimpleNamespace(
            neutral=lambda: self.calls.append("neutral"),
            start_manual_camera_mode=self._manual,
        )
        self.tracking = SimpleNamespace(unlock_target=self._unlock)

    async def _manual(self, timeout: float = 2.0) -> None:
        self.calls.append("manual")
        self.on_publish(MISSION_REQUEST, mission_msg(MANUAL))
        if self.during_manual is not None:
            self.during_manual()
        if self.manual_failures:
            self.manual_failures -= 1
            raise NebiError("RPC_TIMEOUT", "the robot did not answer")

    async def _unlock(self, timeout: float = 2.0) -> None:
        self.calls.append("unlock")
        self.on_publish(CTRL_CMD, lock_msg(0))
        if self.during_unlock is not None:
            self.during_unlock()
        if self.unlock_failures:
            self.unlock_failures -= 1
            raise NebiError("RPC_TIMEOUT", "the robot did not answer")

    def report(
        self,
        *,
        tracking: bool,
        lost_target: int | None = None,
        sub_mode: int = MANUAL,
        mission_id: int = int(MissionId.CAMERA),
        only: tuple[str, ...] = (TRACKING_STATUS, SCHEDULER_STATUS),
    ) -> None:
        """The robot publishes its status topics (the ones named in `only`): new values, and a new receive time."""
        t, now = self.telemetry, self.received_at()
        if TRACKING_STATUS in only:
            t.tracking_active = tracking
            t.locked_target_id = 7 if tracking else NO_TARGET_ID if lost_target is None else lost_target
            t.topic_ts[TRACKING_STATUS] = now
        if SCHEDULER_STATUS in only:
            t.mission_id, t.sub_mode = mission_id, sub_mode
            t.topic_ts[SCHEDULER_STATUS] = now


class Rig:
    def __init__(self) -> None:
        self.now = 0.0
        self.watchdog = FollowWatchdog(lambda: self.robot, clock=lambda: self.now, wall_clock=lambda: 1_000.0)  # 2 s and 1 s
        self.robot = self.new_link()

    def new_link(self, serial_number: str = "A") -> FakeRobot:
        robot = FakeRobot(self.watchdog.on_publish, self.received_at)
        robot.telemetry.serial_number = serial_number
        return robot

    def received_at(self) -> float:
        """When a status message arrives: a little after whatever happened before it."""
        self.now += 1 / 1024
        return self.now

    @property
    def state(self) -> str:
        return self.watchdog.state

    def tick(self, advance: float = 0.0) -> None:
        self.now += advance
        asyncio.run(self.watchdog.tick())

    def lock(self) -> None:
        self.watchdog.on_publish(CTRL_CMD, lock_msg())


@pytest.fixture()
def rig() -> Rig:
    return Rig()


@pytest.mark.parametrize(
    ("topic", "msg", "expected"),
    [
        (CTRL_CMD, lock_msg(1), "arm"),
        (CTRL_CMD, lock_msg(0), "release"),
        *[(MISSION_REQUEST, mission_msg(sub), "arm") for sub in (1, 2, 3, 4, 5)],  # Spotlight and Follow, whatever the numbers
        (MISSION_REQUEST, mission_msg(SPOTLIGHT), "arm"),
        (MISSION_REQUEST, mission_msg(MANUAL), "release"),
        (MISSION_REQUEST, mission_msg(int(CameraSubMode.EGO_INTERACTION)), "release"),
        (MISSION_REQUEST, mission_msg(0, mission_id=int(MissionId.PET)), "release"),
        (MISSION_REQUEST, mission_msg(SPOTLIGHT, mission_id=int(MissionId.PET)), "release"),
        ("/cmd/rc/joystick", lock_msg(1), None),
    ],
)
def test_which_published_messages_arm_the_watchdog(topic: str, msg: Any, expected: str | None) -> None:
    assert classify(topic, msg) == expected


def test_arm_requests_counts_the_requests_that_arm_the_watchdog_and_no_other(rig: Rig) -> None:
    """What `nebi follow` compares, to know whether somebody selected a target or asked for Spotlight since it began."""
    before = rig.watchdog.arm_requests
    for topic, msg in [
        (CTRL_CMD, lock_msg()),
        (MISSION_REQUEST, mission_msg(SPOTLIGHT)),
        (CTRL_CMD, lock_msg(0)),
        (MISSION_REQUEST, mission_msg(MANUAL)),
        ("/cmd/rc/joystick", lock_msg()),
    ]:
        rig.watchdog.on_publish(topic, msg)
    assert rig.watchdog.arm_requests == before + 2


def test_t1_t3_t4_armed_kept_alive_then_stopping(rig: Rig) -> None:
    rig.robot.report(tracking=False)
    assert rig.state == DISARMED
    rig.lock()  # T1
    rig.robot.report(tracking=True)
    rig.tick(1.75)
    assert rig.state == ARMED
    rig.watchdog.alive()  # T3: the 2 s start again from here (t = 1.75)
    rig.tick(1.75)
    assert rig.state == ARMED and rig.robot.calls == []
    rig.lock()  # T2: a new request restarts them too (t = 3.5)
    rig.tick(1.75)
    assert rig.state == ARMED and rig.robot.calls == []
    rig.tick(0.25)  # t = 5.5: two seconds without anything (the steps are exact in binary, so the boundary is too)
    assert rig.state == STOPPING  # T4
    assert rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t4_once_it_was_ended_on_purpose_no_page_keeps_it(rig: Rig) -> None:
    rig.lock()
    rig.now += 3.0
    rig.watchdog.end()
    rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))  # it never reaches the robot
    page = rig.watchdog.opened()
    for _ in range(3):
        rig.watchdog.alive(page)
        rig.robot.report(tracking=True)
        rig.tick(0.5)
    assert rig.state == ARMED and rig.robot.calls == []
    rig.watchdog.alive(page)
    rig.tick(0.5)  # t = 5: two seconds after the end
    assert rig.state == STOPPING
    assert rig.robot.calls == ["manual", "unlock"]  # whoever ended it centred the sticks, and somebody may drive since
    rig.lock()  # T7: what is asked for next is kept alive as usual
    for _ in range(4):
        rig.watchdog.alive(page)
        rig.robot.report(tracking=True)
        rig.tick(1.0)
    assert rig.state == ARMED and len(rig.robot.calls) == 2


def test_t8_a_robot_that_was_released_right_after_the_request_is_not_asked_twice(rig: Rig) -> None:
    """Its status has to come 2 s after the request to prove that it is free, and a real LZ100 sends it once per second."""
    rig.lock()
    rig.tick(0.5)
    rig.watchdog.end()
    rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))
    for _ in range(3):
        rig.robot.report(tracking=False)
        rig.tick(0.8125)
    assert rig.state == DISARMED and rig.robot.calls == []


def test_t5_t6_a_release_the_robot_does_not_confirm_is_asked_again_every_second_and_is_told_once_it_went_through(
    rig: Rig,
) -> None:
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    rig.tick()
    rig.tick(2.0)
    assert rig.state == STOPPING and rig.robot.calls == ["neutral", "manual", "unlock"]
    rig.tick(0.75)
    assert rig.robot.calls == ["neutral", "manual", "unlock"]  # not yet
    rig.tick(0.25)  # T5: a second after the attempt, and the robot still reports tracking
    assert rig.robot.calls == ["neutral", "manual", "unlock"] * 2
    rig.robot.report(tracking=False, sub_mode=SPOTLIGHT)  # no target, but still Spotlight: not Manual yet
    rig.tick(1.0)
    assert rig.state == STOPPING and len(rig.robot.calls) == 9
    assert rig.watchdog.last_stop is None  # nobody is told that the robot was released while it still follows
    rig.robot.report(tracking=False, sub_mode=MANUAL)
    rig.tick(0.25)  # T6
    assert rig.state == DISARMED
    assert rig.watchdog.last_stop == {"reason": "no control client answered for 2 s", "at": 1_000.0}
    rig.tick(5.0)
    assert len(rig.robot.calls) == 9  # and nothing more is sent


def test_t4_t6_telemetry_older_than_the_request_does_not_pass_for_a_release(rig: Rig) -> None:
    rig.robot.report(tracking=False)  # "no target and Manual", before the lock
    rig.lock()  # the robot takes it, but none of its status messages gets through any more
    rig.tick(2.0)
    assert rig.robot.calls == ["neutral", "manual", "unlock"]
    rig.tick(1.0)
    assert rig.state == STOPPING and len(rig.robot.calls) == 6  # still nothing newer: asked again
    rig.robot.report(tracking=False)
    rig.tick(0.25)
    assert rig.state == DISARMED and len(rig.robot.calls) == 6


def test_t6_a_status_that_always_arrives_in_the_middle_of_an_attempt_counts(rig: Rig) -> None:
    """A real robot sends its tracking status once per second, as often as the attempts: were each attempt to ask for a
    newer one, the two could keep step and the stop never end."""
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    rig.robot.during_manual = lambda: rig.robot.report(tracking=False)
    rig.tick(2.0)
    rig.tick(0.25)
    assert rig.state == DISARMED and rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t6_a_robot_that_somebody_took_to_another_mission_is_left_alone(rig: Rig) -> None:
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    rig.tick(2.0)
    rig.robot.report(tracking=False, mission_id=int(MissionId.PET), sub_mode=2)  # sent to its dock from the remote, say
    rig.tick(1.0)
    assert rig.state == DISARMED and rig.robot.calls == ["neutral", "manual", "unlock"]  # no second Manual


@pytest.mark.parametrize("other_mode", OTHER_MODES, ids=["companion", "ego"])
def test_t6_a_robot_that_was_put_in_another_mode_only_loses_the_target_once(rig: Rig, other_mode: dict[str, int]) -> None:
    """Manual would end that mode. The simulator keeps the target when the mission changes. What a real robot does is not known,
    nor whether it selects targets of its own there."""
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    rig.tick(1.5)
    rig.robot.report(tracking=True, **other_mode)
    rig.robot.unlock_failures = 1
    rig.tick(0.5)  # two seconds without anybody in control
    assert rig.state == STOPPING and rig.robot.calls == ["neutral", "unlock"]
    rig.tick(1.0)  # asked again, and acknowledged
    assert rig.state == DISARMED and rig.robot.calls == ["neutral", "unlock"] * 2
    rig.robot.report(tracking=True, **other_mode)
    rig.tick(1.0)
    assert rig.state == DISARMED and len(rig.robot.calls) == 4


@pytest.mark.parametrize("other_mode", OTHER_MODES, ids=["companion", "ego"])
def test_t7_a_lock_that_comes_before_the_robot_acknowledges_the_release_is_watched(rig: Rig, other_mode: dict[str, int]) -> None:
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    rig.tick(1.5)
    rig.robot.report(tracking=True, **other_mode)

    def somebody_locks_again() -> None:
        rig.lock()
        rig.now += 1.0  # the robot takes its time to acknowledge the release
        rig.robot.report(tracking=True, **other_mode)

    rig.robot.during_unlock = somebody_locks_again
    rig.tick(0.5)  # two seconds without anybody in control
    assert rig.state == ARMED
    rig.robot.during_unlock = None
    rig.tick(1.0)  # and two seconds after the new lock
    assert rig.state == DISARMED and rig.robot.calls == ["neutral", "unlock"] * 2


def test_a_request_for_another_mode_is_a_sign_of_life_so_that_the_status_can_show_that_mode(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.tick(1.75)
    rig.watchdog.on_publish(MISSION_REQUEST, mission_msg(int(CameraSubMode.EGO_INTERACTION)))
    rig.tick(0.5)  # the two seconds of the lock are over, and the status still says Manual
    assert rig.state == ARMED and rig.robot.calls == []
    rig.robot.report(tracking=True, sub_mode=int(CameraSubMode.EGO_INTERACTION))
    rig.tick(1.5)
    assert rig.state == DISARMED and rig.robot.calls == ["neutral", "unlock"]


@pytest.mark.parametrize("other_mode", OTHER_MODES, ids=["companion", "ego"])
def test_a_robot_that_was_in_another_mode_before_the_request_may_have_left_it(rig: Rig, other_mode: dict[str, int]) -> None:
    rig.robot.report(tracking=False, **other_mode)
    rig.watchdog.on_publish(MISSION_REQUEST, mission_msg(SPOTLIGHT))
    rig.robot.report(tracking=False, **other_mode)  # too early to show Spotlight
    asyncio.run(rig.watchdog.release_before_close("the cockpit shut down", final=True))
    assert rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t6_a_robot_that_no_longer_sends_its_tracking_status_is_not_put_in_manual_for_ever(rig: Rig) -> None:
    """Nobody has recorded what a real robot sends with nobody in view. Were it nothing, the stop would never end, and every
    second it would take the robot back from whoever drives it, or from its dock."""
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.lock()
    for _ in range(8):  # while somebody is in control, the silence proves nothing
        rig.watchdog.alive()
        rig.robot.report(tracking=False, only=(SCHEDULER_STATUS,))
        rig.tick(1.0)
    assert rig.state == ARMED

    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.tick(2.0)
    for _ in range(8):  # nor does it while the scheduler still says Spotlight
        rig.robot.report(tracking=False, sub_mode=SPOTLIGHT, only=(SCHEDULER_STATUS,))
        rig.tick(1.0)
    assert rig.state == STOPPING

    rig.robot.report(tracking=True)
    for _ in range(4):  # Manual, and the last word on the target, which is getting old, is that there is one
        rig.robot.report(tracking=True, only=(SCHEDULER_STATUS,))
        rig.tick(1.0)
    assert rig.state == STOPPING
    rig.robot.report(tracking=True, only=(SCHEDULER_STATUS,))
    rig.tick(1.0)
    assert rig.state == DISARMED and rig.watchdog.last_stop is not None


def test_t9_a_robot_that_could_not_be_heard_is_not_taken_for_a_silent_one(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.manual_failures = 1
    rig.tick(2.0)
    assert rig.state == STOPPING
    rig.robot.connected = False  # the robot did not answer because its link is gone
    rig.tick(30.0)
    rig.robot.calls.clear()
    rig.robot.connected = True
    rig.robot.report(tracking=True, only=(SCHEDULER_STATUS,))  # first heard: Manual, as with any lock
    rig.tick(0.125)
    assert rig.state == STOPPING and rig.robot.calls == ["neutral", "manual", "unlock"]


def test_a_step_that_fails_does_not_stop_the_next_ones(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.manual_failures = 1
    rig.tick(2.0)
    assert rig.robot.calls == ["neutral", "manual", "unlock"]  # the Manual request raised, the target was still released


def test_t7_a_new_request_supersedes_a_stop_in_flight(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.tick(2.0)
    assert rig.state == STOPPING
    rig.lock()  # someone locks again
    assert rig.state == ARMED
    rig.tick(1.75)
    assert rig.state == ARMED and rig.robot.calls == ["neutral", "manual", "unlock"]  # no new attempt

    # a request that arrives in the middle of an attempt: the steps after it are not sent
    rig.tick(0.25)
    assert rig.state == STOPPING
    rig.robot.calls.clear()
    rig.robot.during_manual = rig.lock
    rig.tick(1.0)
    assert rig.robot.calls == ["neutral", "manual"] and rig.state == ARMED

    # whoever asked again has the robot in hand, so the superseded stops are not told later, when this lock ends
    rig.now += 2.0
    rig.watchdog.alive()
    rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))
    rig.robot.report(tracking=False)
    rig.tick()
    assert rig.state == DISARMED and rig.watchdog.last_stop is None


def test_t8_a_follow_that_ended_by_itself_disarms(rig: Rig) -> None:
    rig.robot.report(tracking=False)
    rig.lock()
    for _ in range(5):
        rig.watchdog.alive()
        rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
        rig.tick(1.0)
    rig.robot.report(tracking=False, sub_mode=MANUAL)
    rig.tick()
    assert rig.state == DISARMED and rig.watchdog.last_stop is None
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)  # a person starts one from the remote
    rig.tick(10.0)
    assert rig.state == DISARMED and rig.robot.calls == []


def test_t8_a_request_the_robot_ignored_does_not_adopt_what_somebody_starts_later(rig: Rig) -> None:
    """A real LZ100 acknowledges a selection by id, or Spotlight under its old number, and does nothing
    (https://github.com/mmaudet/nebi/issues/10)."""
    rig.robot.report(tracking=False)
    rig.lock()
    for _ in range(4):  # a page stays open, and the robot keeps saying that it follows nothing
        rig.watchdog.alive()
        rig.tick(1.0)
        rig.robot.report(tracking=False)
    rig.tick()
    assert rig.state == DISARMED and rig.watchdog.last_stop is None
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)  # started from the phone app
    rig.tick(10.0)
    assert rig.state == DISARMED and rig.robot.calls == []


def test_t8_a_lost_target_is_still_selected_so_the_lock_is_still_ours(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.report(tracking=True)
    rig.tick()
    rig.robot.report(tracking=False, lost_target=7)  # out of view: a real LZ100 names the target for 4 s more
    rig.tick(1.0)
    assert rig.state == ARMED
    rig.tick(1.0)  # the page is gone for 2 s
    assert rig.robot.calls == ["neutral", "manual", "unlock"]
    rig.robot.report(tracking=False, lost_target=7)
    rig.tick(1.0)
    assert rig.state == STOPPING and len(rig.robot.calls) == 6  # T6: in Manual, but with a target left
    rig.robot.report(tracking=False)
    rig.tick(0.25)
    assert rig.state == DISARMED


def test_t8_a_status_sent_before_the_robot_could_show_the_lock_proves_nothing(rig: Rig) -> None:
    rig.lock()
    rig.tick(0.25)
    rig.robot.report(tracking=False)  # not yet: a selection takes up to 0.5 s; and then no status gets through
    for _ in range(4):
        rig.watchdog.alive()
        rig.tick(1.5)
    assert rig.state == ARMED
    rig.tick(0.5)  # the page is gone for 2 s
    assert rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t8_a_lock_that_was_released_through_the_cockpit_disarms_at_the_next_status(rig: Rig) -> None:
    rig.lock()
    rig.now += 3.0
    rig.watchdog.alive()
    rig.robot.report(tracking=True)
    rig.tick()
    rig.robot.report(tracking=False)  # on its way when the release was sent
    rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))
    rig.tick()
    assert rig.state == ARMED
    rig.robot.report(tracking=False)
    rig.tick()
    assert rig.state == DISARMED and rig.robot.calls == []


@pytest.mark.parametrize("release", [(CTRL_CMD, lock_msg(0)), (MISSION_REQUEST, mission_msg(MANUAL))])
def test_t8_a_release_right_after_the_lock_does_not_hide_that_the_robot_took_it(rig: Rig, release: tuple[str, Any]) -> None:
    """A selection takes up to 0.5 s: until then the robot says that it follows nothing, whatever was asked since."""
    rig.lock()
    rig.tick(0.125)
    rig.watchdog.on_publish(*release)
    for _ in range(2):
        rig.robot.report(tracking=False)
        rig.tick(0.125)
    assert rig.state == ARMED
    rig.robot.report(tracking=True)  # the selection went through after all
    rig.tick(2.0)
    assert rig.state == STOPPING and rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t8_a_status_topic_that_has_not_been_received_since_the_request_proves_nothing(rig: Rig) -> None:
    rig.robot.report(tracking=False)
    rig.watchdog.on_publish(MISSION_REQUEST, mission_msg(SPOTLIGHT))
    rig.lock()
    rig.now += 3.0
    rig.watchdog.alive()
    rig.robot.report(tracking=True, only=(TRACKING_STATUS,))  # this topic shows the lock; the scheduler's still says Manual
    rig.tick()
    rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))  # someone unlocks
    rig.robot.report(tracking=False, only=(TRACKING_STATUS,))
    rig.tick()
    assert rig.state == ARMED  # "no target and Manual" is half stale: the scheduler may well be in Spotlight
    rig.robot.report(tracking=False, sub_mode=SPOTLIGHT, only=(SCHEDULER_STATUS,))  # it is
    rig.tick()
    assert rig.state == ARMED
    rig.robot.report(tracking=False, sub_mode=MANUAL, only=(SCHEDULER_STATUS,))
    rig.tick()
    assert rig.state == DISARMED


async def _lock_again_then_leave(gap: int, phase: int) -> None:
    """A script unlocks and locks again `gap` tenths of a second later, then leaves. The robot has the rates of a real LZ100
    (https://github.com/mmaudet/nebi/issues/10): a selection shows up to 0.5 s after the request, in a status sent once per
    second, `phase` tenths of a second after the full one, while the scheduler's comes ten times per second."""
    rig = Rig()
    unlocked_at, locked_at, gone_at = 30, 30 + gap, 60 + gap  # in tenths of a second, like everything here
    tracks_from: int | None = 5  # None: nothing selected
    rig.lock()
    for now in range(gone_at + 45):
        rig.now = now / 10
        if now == unlocked_at:
            rig.watchdog.on_publish(CTRL_CMD, lock_msg(0))
            tracks_from = None
        if now == locked_at:
            rig.lock()
            tracks_from = now + 5
        if now < gone_at:
            rig.watchdog.alive()
        due = (SCHEDULER_STATUS, TRACKING_STATUS) if now % 10 == phase else (SCHEDULER_STATUS,)
        rig.robot.report(tracking=tracks_from is not None and now >= tracks_from, only=due)
        await rig.watchdog.tick()
        if now == gone_at:
            assert rig.state == ARMED and rig.robot.calls == [], (gap, phase)
        if rig.robot.calls:
            tracks_from = None  # the robot does what the watchdog asks
    assert rig.robot.calls[:3] == ["neutral", "manual", "unlock"] and rig.state == DISARMED, (gap, phase)


def test_t8_a_lock_right_after_a_release_is_watched_whatever_the_timing() -> None:
    for gap in range(1, 11):
        for phase in range(10):
            asyncio.run(_lock_again_then_leave(gap, phase))


def test_t9_nothing_happens_while_the_link_is_down_and_it_acts_when_it_is_back(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.connected = False
    rig.tick(30.0)
    assert rig.state == ARMED and rig.robot.calls == [] and rig.watchdog.last_stop is None
    rig.robot.connected = True
    rig.tick()
    assert rig.state == STOPPING and rig.robot.calls == ["neutral", "manual", "unlock"]


def test_t10_a_shutdown_releases_once_whatever_the_robot_answers_and_keeps_an_earlier_reason(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.tick(2.0)  # no client answered: the stop is under way
    rig.robot.calls.clear()
    rig.robot.manual_failures = 1  # and the robot does not answer the Manual request
    asyncio.run(rig.watchdog.release_before_close("the cockpit shut down", final=True))
    assert rig.robot.calls == ["neutral", "manual", "unlock"] and rig.state == DISARMED
    assert rig.watchdog.last_stop["reason"] == "no control client answered for 2 s"  # not overwritten


def test_t10_a_shutdown_with_the_link_down_gives_up_at_once_and_a_disarmed_one_does_nothing(rig: Rig) -> None:
    asyncio.run(rig.watchdog.release_before_close("the cockpit shut down", final=True))
    assert rig.robot.calls == [] and rig.watchdog.last_stop is None  # nothing was armed
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.connected = False
    asyncio.run(rig.watchdog.release_before_close("the cockpit shut down", final=True))
    assert rig.robot.calls == [] and rig.state == DISARMED
    assert rig.watchdog.last_stop["reason"] == "the cockpit shut down"


def test_t10_a_link_dropped_before_the_release_got_through_is_released_on_the_next_one(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.connected = False  # the Wi-Fi is gone, and somebody disconnects or picks another connection
    asyncio.run(rig.watchdog.release_before_close("the cockpit dropped its robot link"))
    assert rig.robot.calls == [] and rig.state == STOPPING

    rig.robot = rig.new_link()  # the robot still follows
    rig.tick()
    rig.robot.report(tracking=True)
    rig.tick(1.0)
    assert rig.robot.calls[:3] == ["neutral", "manual", "unlock"]
    rig.robot.report(tracking=False)
    rig.tick(0.25)
    assert rig.state == DISARMED


def test_t10_a_link_dropped_after_the_robot_took_the_release_keeps_nothing(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    asyncio.run(rig.watchdog.release_before_close("the cockpit dropped its robot link"))
    assert rig.robot.calls == ["neutral", "manual", "unlock"] and rig.state == DISARMED


def test_t10_a_disconnect_that_another_operation_cancels_leaves_the_release_under_way(rig: Rig) -> None:
    """`LinkOpRunner` cancels the operation in flight for a newer one, which may keep the link."""

    async def cancelled_disconnect() -> None:
        asked = asyncio.Event()

        released = asyncio.Event()

        async def no_answer(timeout: float) -> None:
            rig.robot.motion.start_manual_camera_mode = answer  # the next request gets one
            asked.set()
            await asyncio.sleep(3600)

        async def unlock_target(timeout: float) -> None:
            await unlock(timeout)
            released.set()

        rig.robot.motion.start_manual_camera_mode, answer = no_answer, rig.robot.motion.start_manual_camera_mode
        rig.robot.tracking.unlock_target, unlock = unlock_target, rig.robot.tracking.unlock_target
        disconnect = asyncio.create_task(rig.watchdog.release_before_close("the cockpit dropped its robot link"))
        await asked.wait()
        disconnect.cancel()
        with pytest.raises(asyncio.CancelledError):
            await disconnect
        assert rig.state == STOPPING and rig.robot.calls[0] == "neutral"
        await asyncio.wait_for(released.wait(), 5.0)  # without anybody calling `tick()`
        assert rig.robot.calls[1:] == ["neutral", "manual", "unlock"]
        await rig.watchdog.aclose()

    rig.robot.report(tracking=True)
    rig.lock()
    asyncio.run(cancelled_disconnect())


def test_t12_the_release_owed_to_a_robot_is_not_sent_to_another_one(rig: Rig) -> None:
    rig.robot.report(tracking=True)
    rig.lock()
    rig.robot.connected = False
    asyncio.run(rig.watchdog.release_before_close("the cockpit dropped its robot link"))
    assert rig.state == STOPPING

    rig.robot = rig.new_link(serial_number="B")  # another robot, which somebody makes follow them from the phone app
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.tick(1.0)
    assert rig.state == DISARMED and rig.robot.calls == []
    assert rig.watchdog.last_stop is None  # the first robot was not released


def test_t11_the_telemetry_alone_never_arms_it(rig: Rig) -> None:
    rig.robot.report(tracking=True, sub_mode=SPOTLIGHT)
    rig.tick(60.0)
    assert rig.state == DISARMED and rig.robot.calls == []
