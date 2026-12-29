"""The carry interlock on its own: reports in with the times that a test gives, a lock out.

The limits are the ones that the ticket lists (beni-lab's): a tilt of 22 degrees (44 while the posture changes), a jolt of 11.5
degrees to a tilt of 10 or more, 3 swings in 1.6 s, 0.34 m/s that nobody commanded unless a command was given in the last 1.8 s,
and a release after 2.5 s of calm that follows the reports one by one. A jump pauses every check for 1.5 s and a flip for 5.0 s,
as beni-lab does from the moment it sends them. Every expected value below is one of those numbers or a round one worked out from
them by hand, and every report comes at a time that a quarter of a second divides, so that no sum of times is rounded. The
reports of a robot that stands, brakes, sways or flips are made up: none of them was measured on a robot.
"""

from __future__ import annotations

import pytest

from nebi_cli.carry_interlock import CarryInterlock, StuntKind

STEP_S = 0.25  # between two reports


class Robot:
    """The reports of a robot, one every quarter of a second from t = 100.25."""

    def __init__(self) -> None:
        self.interlock = CarryInterlock()
        self.now = 100.0
        self.ever_locked = False  # whether any report so far was answered with a lock

    def report(self, pitch: float = 0.0, roll: float = 0.0, speed: float = 0.0, **given: bool) -> bool:
        """The next report; whether the robot is locked after it."""
        self.now += STEP_S
        locked = self.interlock.update(self.now, pitch, roll, speed_mps=speed, **given)
        self.ever_locked = self.ever_locked or locked
        return locked

    def level_for(self, seconds: float) -> bool:
        """Level reports for `seconds`, the last one exactly then; whether the robot is locked after the last."""
        locked = self.interlock.locked
        for _ in range(round(seconds / STEP_S)):
            locked = self.report()
        return locked

    def tip_to(self, pitch: float, roll: float = 0.0) -> bool:
        """Eight reports that tip the robot to this pitch and roll, so that no step of them is a jolt or a swing."""
        locked = self.interlock.locked
        for n in range(1, 9):
            locked = self.report(pitch * n / 8, roll * n / 8)  # a division by 8 is exact: the last report is the target
        return locked

    def picked_up(self) -> None:
        """Lock the robot with a tilt of 30 degrees, and put it down level. The calm starts 0.5 s after the tilt: the first level
        report is a step of 30 degrees, which is not calm."""
        assert self.report(pitch=30.0)
        assert self.report()
        assert self.report()


def test_a_robot_that_stands_level_and_still_is_not_carried() -> None:
    robot = Robot()
    assert not robot.level_for(10.0)
    assert not robot.ever_locked


@pytest.mark.parametrize(
    ("under", "at"),
    [((21.9, 0.0), (22.0, 0.0)), ((-21.9, 0.0), (-22.0, 0.0)), ((0.0, 21.9), (0.0, 22.0)), ((0.0, -21.9), (0.0, -22.0))],
    ids=["pitch forward", "pitch back", "roll right", "roll left"],
)
def test_a_robot_that_tips_slowly_is_carried_from_22_degrees_and_not_before(
    under: tuple[float, float], at: tuple[float, float]
) -> None:
    robot = Robot()
    assert not robot.tip_to(*under)
    assert robot.report(*at)
    assert robot.interlock.detail.startswith("picked up or tipped")


def test_a_robot_that_stands_up_or_sits_down_may_lean_to_44_degrees_for_3_seconds() -> None:
    robot = Robot()
    robot.interlock.grant_posture_grace(robot.now)
    assert not robot.report(pitch=43.5)  # in one report: nor is the jolt looked for
    assert robot.report(pitch=44.0)
    assert robot.interlock.detail.startswith("picked up or tipped")

    robot = Robot()
    robot.interlock.grant_posture_grace(robot.now)  # the grace ends at t = 103
    assert not robot.report(pitch=30.0)  # 0.25 s after
    assert not robot.level_for(2.5)  # to 2.75 s after
    assert robot.report(pitch=30.0)  # 3.0 s after: 30 degrees is a tilt again
    assert robot.interlock.detail.startswith("picked up or tipped")


def test_a_change_of_posture_that_goes_on_lasts_3_seconds_from_the_last_report_of_it() -> None:
    robot = Robot()
    robot.interlock.grant_posture_grace(robot.now)
    robot.level_for(2.0)
    robot.interlock.grant_posture_grace(robot.now)  # the posture changes again, 2 s after the first time
    robot.level_for(2.0)
    assert not robot.report(pitch=30.0)  # 4.25 s after the first, 2.25 s after the second


@pytest.mark.parametrize(("jump", "locked"), [(11.4, False), (11.5, True), (14.0, True)])
def test_a_jolt_of_11_degrees_and_a_half_to_a_tilt_of_10_locks_the_robot(jump: float, locked: bool) -> None:
    robot = Robot()
    robot.level_for(1.0)
    assert robot.report(pitch=jump) is locked
    if locked:
        assert robot.interlock.detail.startswith("jolted")
        assert f"{jump:.1f} degrees in one report" in robot.interlock.detail


def test_a_robot_that_passes_through_level_in_one_report_is_not_jolted() -> None:
    robot = Robot()
    assert not robot.report(pitch=-5.0)
    assert not robot.report(pitch=6.5)  # a step of 11.5 degrees, to a tilt of 6.5 degrees


def test_a_step_from_a_report_that_is_older_than_half_a_second_is_not_a_jolt() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.now += 0.5  # the next report is 0.75 s after the last
    assert not robot.report(pitch=14.0)


def test_three_swings_in_1_6_seconds_lock_the_robot_and_two_do_not() -> None:
    robot = Robot()
    robot.level_for(1.0)
    assert not robot.report(roll=3.0)  # a step of 3 degrees is not a swing
    assert not robot.report(roll=-3.0)  # swing 1: 6 degrees
    assert not robot.report(roll=3.0)  # swing 2
    assert robot.report(roll=-3.0)  # swing 3
    assert robot.interlock.detail.startswith("carried or shaken")
    assert "3 swings in 1.6 s" in robot.interlock.detail


def test_swings_of_the_pitch_and_the_roll_together_count_from_11_degrees() -> None:
    robot = Robot()
    robot.level_for(1.0)
    for pitch in (10.9, 0.0, 10.9, 0.0, 10.9, 0.0):
        assert not robot.report(pitch=pitch)  # steps of 10.9 degrees: none is a swing

    robot = Robot()
    robot.level_for(1.0)
    assert not robot.report(pitch=11.0)  # swing 1
    assert not robot.report()  # swing 2
    assert robot.report(pitch=11.0)  # swing 3
    assert robot.interlock.detail.startswith("carried or shaken")


def test_swings_that_are_more_than_1_6_seconds_apart_do_not_add_up() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.report(roll=3.0)
    robot.report(roll=-3.0)  # swing 1, at t = 101.5
    robot.report(roll=3.0)  # swing 2
    robot.level_for(2.0)
    assert not robot.report(roll=6.0)  # a swing, 2.25 s after the last of the two: they are out of the 1.6 s


@pytest.mark.parametrize(("speed", "locked"), [(0.33, False), (0.34, True), (-0.34, True), (0.5, True)])
def test_a_speed_of_0_34_m_s_that_nobody_commanded_locks_the_robot(speed: float, locked: bool) -> None:
    robot = Robot()
    robot.level_for(1.0)
    assert robot.report(speed=speed) is locked
    if locked:
        assert robot.interlock.detail.startswith("moving at")
        assert f"{abs(speed):.2f} m/s" in robot.interlock.detail
    else:
        assert not robot.ever_locked


def test_a_robot_with_a_task_of_its_own_may_sway_and_move_without_being_carried() -> None:
    robot = Robot()
    robot.level_for(1.0)
    for roll in (3.0, -3.0, 3.0, -3.0, 3.0, -3.0):
        assert not robot.report(roll=roll, speed=0.8, busy=True)


def test_a_robot_that_is_commanded_to_move_is_not_carried_whatever_its_speed_and_its_sway() -> None:
    robot = Robot()
    robot.level_for(1.0)
    for roll in (3.0, -3.0, 3.0, -3.0, 3.0, -3.0):
        assert not robot.report(pitch=-9.0, roll=roll, speed=2.0, commanding=True)  # 2 m/s and 9 degrees: the simulator's lean
    assert not robot.report(pitch=14.0, commanding=True)  # a step of 14 degrees too


def test_a_robot_that_brakes_is_not_carried_for_1_8_seconds_after_the_last_command() -> None:
    robot = Robot()
    robot.level_for(1.0)
    assert not robot.report(speed=1.0, commanding=True)  # the last command, at t = 101.25
    assert not robot.report(pitch=-4.5, speed=1.0)  # 0.25 s after, with made-up numbers of a robot that brakes
    assert not robot.report(pitch=-3.0, speed=0.8)  # 0.5 s
    assert not robot.report(pitch=-2.0, speed=0.6)  # 0.75 s
    assert not robot.report(pitch=-1.0, speed=0.5)  # 1.0 s
    assert not robot.report(speed=0.4)  # 1.25 s
    assert not robot.report(speed=0.35)  # 1.5 s
    assert not robot.report(speed=0.35)  # 1.75 s: inside the 1.8 s
    assert robot.report(speed=0.35)  # 2.0 s: a speed that nobody commanded
    assert robot.interlock.detail.startswith("moving at")


def test_a_command_that_was_given_between_two_reports_starts_the_grace_from_its_own_time() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.interlock.mark_commanded_motion(101.5)  # a stick was pushed and let go between two reports
    robot.now = 101.5
    assert not robot.report(speed=0.8)  # 0.25 s after the command, and 1.0 s after the last report

    other = Robot()
    other.level_for(1.0)
    assert other.report(speed=0.8)  # the same speed, with no command at all


def test_the_tilt_is_looked_for_while_the_robot_is_commanded() -> None:
    robot = Robot()
    robot.level_for(1.0)
    assert robot.report(pitch=30.0, speed=0.5, commanding=True)
    assert robot.interlock.detail.startswith("picked up or tipped")


# ------------------------------------------------------------------ a jump and a flip


@pytest.mark.parametrize(("kind", "seconds"), [("jump", 1.5), ("flip", 5.0)])
def test_a_jump_pauses_every_check_for_1_5_seconds_and_a_flip_for_5(kind: StuntKind, seconds: float) -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.interlock.grant_stunt_grace(robot.now, kind)
    until = robot.now + seconds
    while robot.now + STEP_S < until:  # every report inside the grace
        assert not robot.report(pitch=300.0, roll=40.0, speed=2.0)  # a tilt, a jolt and a speed, if they were looked at
    assert not robot.ever_locked
    assert robot.report(pitch=30.0)  # the first report at the end of it: 30 degrees is a tilt
    assert robot.interlock.detail.startswith("picked up or tipped")


def test_what_the_robot_does_in_the_grace_of_a_stunt_is_not_kept_against_it_afterwards() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.interlock.grant_stunt_grace(robot.now, "jump")
    for roll in (8.0, -8.0, 8.0, -8.0, 8.0):  # the wobble of its own, in the 1.5 s: swings, if they were kept
        assert not robot.report(roll=roll)
    assert not robot.report()  # the first report after the grace
    assert not robot.report()
    assert not robot.ever_locked


def test_the_lock_stays_as_it_was_in_the_grace_of_a_stunt_and_the_calm_spell_starts_after_it() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    assert robot.level_for(1.0)  # 1.0 s into the calm spell
    robot.interlock.grant_stunt_grace(robot.now, "jump")  # the grace ends 1.5 s after
    for _ in range(5):
        assert robot.report()  # locked, and the calm of these reports does not count
    assert robot.report()  # 1.5 s after: the spell starts here
    assert robot.level_for(2.25)  # 2.25 s into it
    assert not robot.report()  # 2.5 s


def test_a_longer_grace_is_not_cut_short_by_a_shorter_one() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.interlock.grant_stunt_grace(robot.now, "flip")  # until 5.0 s after
    robot.interlock.grant_stunt_grace(robot.now, "jump")  # a jump right after: the flip's grace stays
    robot.now += 4.5
    assert not robot.report(pitch=30.0)  # 4.75 s after
    assert robot.report(pitch=30.0)  # 5.0 s after


# ------------------------------------------------------------------ the release


def test_the_lock_is_let_go_after_2_5_seconds_of_calm_and_not_before() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()  # the calm starts at t = 101.75
    assert robot.level_for(2.0)  # 2.0 s of calm: t = 103.75
    assert robot.report()  # 2.25 s
    assert not robot.report()  # 2.5 s
    assert robot.interlock.detail == ""


def test_a_report_that_is_not_calm_starts_the_calm_spell_again() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    assert robot.level_for(2.0)  # t = 103.75, 2.0 s into the calm
    assert robot.report(pitch=6.0)  # a step of 6 degrees: 5.5 or more is not calm
    assert robot.report(pitch=6.0)  # calm again, at 6 degrees of pitch: the spell starts here, at t = 104.25
    for _ in range(9):
        assert robot.report(pitch=6.0)  # to 2.25 s into the spell
    assert not robot.report(pitch=6.0)  # 2.5 s: a robot that is tipped by 6 degrees is calm


def test_one_calm_report_after_a_silence_of_2_5_seconds_does_not_let_go_of_the_lock() -> None:
    """beni-lab keeps the calm spell across a gap in the reports, since the step of the report after it is 0: a robot that was
    carried and sends nothing for 2.5 s, then one calm report, would be let go at once. Here the spell starts again."""
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()  # the calm starts at t = 101.75
    assert robot.level_for(1.0)  # 1.0 s into the calm spell
    robot.now += 2.5  # no report for 2.5 s
    assert robot.report()  # the spell starts here
    assert robot.level_for(2.0)  # 2.0 s into it
    assert robot.report()  # 2.25 s
    assert not robot.report()  # 2.5 s


@pytest.mark.parametrize(("silence", "released"), [(0.5, True), (0.75, False)])
def test_a_calm_spell_goes_on_over_a_gap_of_half_a_second_and_starts_again_over_a_longer_one(
    silence: float, released: bool
) -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    assert robot.level_for(1.0)  # 1.0 s into the calm spell
    robot.now += silence - STEP_S  # the next report comes `silence` after the last
    assert robot.report()  # 1.5 s into the spell after a gap of 0.5 s, 0 s into a new one after a longer gap
    still_locked = robot.level_for(1.0)  # 2.5 s into the first spell, or 1.0 s into the second
    assert still_locked is not released


@pytest.mark.parametrize(
    ("pitch", "roll", "speed"),
    [(17.5, 0.0, 0.0), (0.0, 9.5, 0.0), (0.0, 0.0, 0.22)],
    ids=["pitch 17.5", "roll 9.5", "speed 0.22"],
)
def test_a_robot_at_the_limit_of_calm_is_not_calm(pitch: float, roll: float, speed: float) -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    for _ in range(20):  # 5 s
        assert robot.report(pitch=pitch, roll=roll, speed=speed)


@pytest.mark.parametrize(
    ("pitch", "roll", "speed"),
    [(17.4, 0.0, 0.0), (0.0, 9.4, 0.0), (0.0, 0.0, 0.21)],
    ids=["pitch 17.4", "roll 9.4", "speed 0.21"],
)
def test_a_robot_just_inside_the_limit_of_calm_is_calm(pitch: float, roll: float, speed: float) -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    robot.tip_to(pitch, roll)  # in 8 steps of at most 2.2 degrees
    for _ in range(11):  # 2.75 s
        robot.report(pitch=pitch, roll=roll, speed=speed)
    assert not robot.interlock.locked


def test_a_robot_that_moves_at_0_3_m_s_is_not_calm_though_that_speed_is_not_a_trigger() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    for _ in range(20):
        assert robot.report(speed=0.3)  # above 0.22 and under 0.34
    assert not robot.level_for(2.75)


def test_the_lock_comes_back_with_a_new_trigger_after_it_was_let_go() -> None:
    robot = Robot()
    robot.level_for(1.0)
    robot.picked_up()
    assert not robot.level_for(3.0)
    assert robot.report(speed=0.5)
    assert robot.interlock.detail.startswith("moving at")


def test_reset_forgets_the_lock_the_reports_and_the_graces() -> None:
    robot = Robot()
    robot.interlock.grant_posture_grace(robot.now)
    assert robot.report(pitch=45.0)
    robot.interlock.reset()
    assert not robot.interlock.locked and robot.interlock.detail == ""
    assert not robot.report(pitch=14.0)  # no report before it, so no step: no jolt
    assert robot.report(pitch=30.0)  # and no grace of the posture any more: 30 degrees is above 22

    robot = Robot()
    robot.interlock.grant_stunt_grace(robot.now, "flip")
    robot.interlock.reset()
    assert robot.report(pitch=30.0)  # and no grace of a stunt either
