# The method of this file, `CarryInterlock.update`, and the values of its constants are ported from the `SafetyInterlock` class of
# beni-lab (https://github.com/saphid/beni-lab, file beni-droid/src/beni_droid/safety.py, as of its commit f1673e9). beni-lab is
# distributed under the MIT License, whose copyright and permission notice follow. The rest of nebi is under the Apache License
# 2.0 (see LICENSE and NOTICE).
#
# MIT License
#
# Copyright (c) 2026 saphid and beni-lab contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

"""Whether the robot is carried, from its pitch, roll and speed: a state machine that locks when the robot is lifted, tipped,
shaken or shoved, and lets go after a calm spell. Pure stdlib, so that it runs, and is tested, without a robot.

Ported from beni-lab's `SafetyInterlock.update`: its four triggers, the grace after a command and after a change of posture, the
calm spell that releases the lock, and the values of their constants. Not ported: the mode for a robot that is not physical
(it releases at once, which nothing in nebi has a use for), the callback that tells the caller the moment the lock engages, the log
lines, the pause of every check that beni-lab gives a flip (`flip_grace_until`), the fields that nothing reads, and the rest of
the file. The texts that say why the lock engaged are nebi's own.

The four triggers, in the order in which they are tried, and the lock that follows:

* TILT: the pitch or the roll reaches `TILT_LIMIT_DEG`, or `POSTURE_TILT_LIMIT_DEG` for `POSTURE_GRACE_S` after the posture
  changed (beni-lab's comment: the chassis pitches up to about 42 degrees in a stand or a sit that was asked for).
* JOLT: with no command and no change of posture under way, and not just after a command, the pitch and the roll move
  `JOLT_STEP_DEG` or more between two reports, to a tilt of `JOLT_MIN_TILT_DEG` or more that is larger than the one before.
* SWAY: with no command, no change of posture, no task of its own and not just after a command, `SWAY_COUNT` of the steps between
  the reports of the last `SWAY_WINDOW_S` are swings (a roll step of `SWAY_ROLL_STEP_DEG`, or a step of `SWAY_STEP_DEG` of pitch and
  roll together), out of at least `SWAY_MIN_REPORTS` reports.
* SPEED: the same conditions as for the sway, and the speed is `SPEED_LIMIT_MPS` or more.

"Just after a command" is `BRAKING_GRACE_S`: beni-lab gives the robot that long to brake, and counts nothing that it reports in
that time (its speed, its angles) as a sign of being carried. Once locked, the robot is let go after `CALM_S` of reports that are all calm: a pitch and a roll under the limits of the
`CALM_` constants, no step of `CALM_STEP_DEG` or more, and a speed under `CALM_SPEED_MPS`. A report that is not calm starts the
spell again.

Every time is a number of seconds on one clock, which the caller gives, so that a test can say what it means by a moment.
"""

from __future__ import annotations

import math
from collections import deque
from enum import StrEnum
from itertools import pairwise

__all__ = [
    "BRAKING_GRACE_S",
    "CALM_PITCH_DEG",
    "CALM_ROLL_DEG",
    "CALM_S",
    "CALM_SPEED_MPS",
    "CALM_STEP_DEG",
    "JOLT_MIN_TILT_DEG",
    "JOLT_STEP_DEG",
    "POSTURE_GRACE_S",
    "POSTURE_TILT_LIMIT_DEG",
    "SPEED_LIMIT_MPS",
    "SWAY_COUNT",
    "SWAY_MIN_REPORTS",
    "SWAY_ROLL_STEP_DEG",
    "SWAY_STEP_DEG",
    "SWAY_WINDOW_S",
    "TILT_LIMIT_DEG",
    "CarryInterlock",
    "CarryTrigger",
]

# NOT CALIBRATED. Every value below is beni-lab's. beni-lab is built for the LZ110, according to its README ("the LZ110 wheeled-leg
# quadruped companion robot", line 3); the file that the values come from does not say what they were tuned on. No check of them
# on an LZ100, the reference robot of this fork (README.md), is recorded: not with the robot lifted, carried level, shaken or
# shoved, and not with it left standing still (see SPEED). The check is still to be recorded on
# https://github.com/mmaudet/nebi/issues/10. Until then, a lock says what beni-lab's values say of the reports, and nobody knows
# how often they say it wrongly on an LZ100.

# TILT. The pitch or the roll, in degrees, at which the robot counts as lifted or tipped.
TILT_LIMIT_DEG = 22.0
# The same limit while the posture changes: beni-lab's comment says that the chassis pitches up to about 42 degrees in a stand or a
# sit that was asked for. Nobody checked what an LZ100 does.
POSTURE_TILT_LIMIT_DEG = 44.0
# How long after a change of posture that limit stands.
POSTURE_GRACE_S = 3.0

# JOLT. The step, in degrees of pitch and roll together, between two reports (the earlier one no more than REPORT_GAP_MAX_S before),
# and the tilt that it reaches.
JOLT_STEP_DEG = 11.5
JOLT_MIN_TILT_DEG = 10.0
REPORT_GAP_MAX_S = 0.5

# SWAY. How many of the steps of the last SWAY_WINDOW_S seconds, among at least SWAY_MIN_REPORTS reports, are swings: a step of the
# roll by SWAY_ROLL_STEP_DEG or more, or of the pitch and the roll together by SWAY_STEP_DEG or more. beni-lab keeps its last 16
# reports, REPORTS_KEPT here.
SWAY_WINDOW_S = 1.6
SWAY_MIN_REPORTS = 4
SWAY_ROLL_STEP_DEG = 5.0
SWAY_STEP_DEG = 11.0
SWAY_COUNT = 3
REPORTS_KEPT = 16

# SPEED. The speed, in m/s either way, that nothing commanded. A standing LZ100 at rest swings by up to 0.20 m/s either way, and
# once read 0.27 (https://github.com/mmaudet/nebi/issues/10, firmware V26.11.19.01): 0.07 under this limit, in 78 s of recordings.
SPEED_LIMIT_MPS = 0.34

# How long after the last command beni-lab lets the robot brake: what it reports then, its speed and its angles, says nothing.
BRAKING_GRACE_S = 1.8

# CALM. What lets go of the lock: all of this for CALM_S in a row.
CALM_S = 2.5
CALM_PITCH_DEG = 17.5
CALM_ROLL_DEG = 9.5
CALM_STEP_DEG = 5.5
CALM_SPEED_MPS = 0.22


class CarryTrigger(StrEnum):
    """What locked the robot: see the module's text."""

    TILT = "tilt"
    JOLT = "jolt"
    SWAY = "sway"
    SPEED = "speed"


class CarryInterlock:
    """Reports in, a lock out. `update` takes one report of the robot's pitch, roll and speed and answers whether the robot is
    carried. `grant_posture_grace`, `mark_commanded_motion` and `reset` say what the reports alone cannot."""

    def __init__(self) -> None:
        self.locked = False
        self.trigger: CarryTrigger | None = None  # what locked the robot, while it is locked
        self.detail = ""  # in words, with the numbers, while it is locked
        self.engagements = 0  # how many times the robot went from free to locked, since this object was made
        self._posture_grace_until = 0.0
        self._last_command_at = -math.inf
        self._calm_since: float | None = None
        self._reports: deque[tuple[float, float, float]] = deque(maxlen=REPORTS_KEPT)  # (when, pitch, roll)

    def reset(self) -> None:
        """Forget the reports, the graces and the lock: the robot is another one, or the link to it was made again. The count of
        engagements stays."""
        self.locked = False
        self.trigger = None
        self.detail = ""
        self._posture_grace_until = 0.0
        self._last_command_at = -math.inf
        self._calm_since = None
        self._reports.clear()

    def grant_posture_grace(self, now: float) -> None:
        """The posture changed at `now`: for `POSTURE_GRACE_S` the tilt limit is `POSTURE_TILT_LIMIT_DEG`, and the jolt, the sway and
        the speed are not looked for."""
        self._posture_grace_until = max(self._posture_grace_until, now + POSTURE_GRACE_S)

    def mark_commanded_motion(self, now: float) -> None:
        """Somebody commanded the robot to move at `now`, between two reports: the grace after a command runs from here. A time
        that is earlier than the last command's does not move it back."""
        self._last_command_at = max(self._last_command_at, now)

    def update(
        self,
        now: float,
        pitch_deg: float,
        roll_deg: float,
        *,
        speed_mps: float = 0.0,
        commanding: bool = False,
        busy: bool = False,
    ) -> bool:
        """One report, at `now`: the robot's pitch and roll in degrees and its speed in m/s. `commanding`: a stick is off its centre.
        `busy`: the robot does something of its own, such as docking or following. Answers whether the robot is locked."""
        if commanding:
            self.mark_commanded_motion(now)
        braking = not commanding and now - self._last_command_at <= BRAKING_GRACE_S

        pitch, roll, speed = float(pitch_deg), float(roll_deg), abs(float(speed_mps))
        previous = self._reports[-1] if self._reports else None
        self._reports.append((now, pitch, roll))

        step = 0.0
        previous_tilt = 0.0
        tilt = max(abs(pitch), abs(roll))
        if previous is not None and now - previous[0] <= REPORT_GAP_MAX_S:
            step = math.hypot(pitch - previous[1], roll - previous[2])
            previous_tilt = max(abs(previous[1]), abs(previous[2]))

        trigger: CarryTrigger | None = None
        detail = ""
        in_posture_grace = now < self._posture_grace_until
        limit = POSTURE_TILT_LIMIT_DEG if in_posture_grace else TILT_LIMIT_DEG
        if tilt >= limit:
            trigger = CarryTrigger.TILT
            detail = f"picked up or tipped (pitch {pitch:.1f}, roll {roll:.1f} degrees)"
        elif not commanding and not in_posture_grace:
            if not braking and step >= JOLT_STEP_DEG and tilt >= JOLT_MIN_TILT_DEG and tilt > previous_tilt:
                trigger = CarryTrigger.JOLT
                detail = f"jolted ({step:.1f} degrees in one report, to pitch {pitch:.1f}, roll {roll:.1f})"
            else:
                if not busy and not braking:
                    recent = [r for r in self._reports if now - r[0] <= SWAY_WINDOW_S]
                    if len(recent) >= SWAY_MIN_REPORTS:
                        swings = sum(
                            1
                            for before, after in pairwise(recent)
                            if abs(after[2] - before[2]) >= SWAY_ROLL_STEP_DEG
                            or math.hypot(after[1] - before[1], after[2] - before[2]) >= SWAY_STEP_DEG
                        )
                        if swings >= SWAY_COUNT:
                            trigger = CarryTrigger.SWAY
                            detail = f"carried or shaken ({swings} swings in {SWAY_WINDOW_S:g} s)"
                if trigger is None and not busy and not braking and speed >= SPEED_LIMIT_MPS:
                    trigger = CarryTrigger.SPEED
                    detail = f"moving at {speed:.2f} m/s that nobody commanded (pushed, or carried level)"

        if trigger is not None:
            if not self.locked:
                self.engagements += 1
            self.locked = True
            self.trigger = trigger
            self.detail = detail
            self._calm_since = None
            return True

        if not self.locked:
            return False

        calm = abs(pitch) < CALM_PITCH_DEG and abs(roll) < CALM_ROLL_DEG and step < CALM_STEP_DEG and speed < CALM_SPEED_MPS
        if not calm:
            self._calm_since = None
            return True
        if self._calm_since is None:
            self._calm_since = now
        if now - self._calm_since < CALM_S:
            return True
        self.locked = False
        self.trigger = None
        self.detail = ""
        self._calm_since = None
        return False
