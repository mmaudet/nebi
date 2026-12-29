"""What hands do to the simulated robot: tip it, shake it, push it.

The physics (`sim.physics`) keeps the robot's own lean, roll and speed, and adds what the hands do at the end of each step. It
takes the angles back at the start of the next one, so that the lean and the roll that the steps keep stay the robot's own, and
nothing of this outlasts `put_down()`. None of it comes through the sticks: that is the point, since a robot that is lifted,
carried or shoved gets no command to say so. The numbers are round ones that a test can work out by hand. They are not a model
of how a hand moves a robot, and nobody compared them with what an LZ100 reports when it is lifted.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from nebi.sim.robot import MockNebiRobot


class Handling:
    """The hands on one simulated robot: a tilt that is held, a shake and a push that last for a while."""

    def __init__(self) -> None:
        self.pitch_deg = 0.0
        self.roll_deg = 0.0
        self._shake_deg = 0.0
        self._shake_hz = 0.0
        self._shake_from = 0.0
        self._shake_until = 0.0
        self._push_mps = 0.0
        self._push_until = 0.0
        self._added_pitch_deg = 0.0  # what `add_angles` put on the robot's own pitch and roll in the last step
        self._added_roll_deg = 0.0

    def tilt(self, pitch_deg: float, roll_deg: float) -> None:
        """Hold the robot at this much more pitch and roll than its own, from the next step, until `put_down()`."""
        self.pitch_deg, self.roll_deg = float(pitch_deg), float(roll_deg)

    def shake(self, amplitude_deg: float, hz: float, seconds: float, now: float) -> None:
        """Swing the roll by up to `amplitude_deg` either way, `hz` times a second, for `seconds`, starting at `now`."""
        self._shake_deg, self._shake_hz = abs(float(amplitude_deg)), float(hz)
        self._shake_from, self._shake_until = now, now + float(seconds)

    def push(self, speed_mps: float, seconds: float, now: float) -> None:
        """Move the robot forward at `speed_mps` (backward if negative) for `seconds`, whatever the sticks say."""
        self._push_mps, self._push_until = float(speed_mps), now + float(seconds)

    def put_down(self) -> None:
        """End the tilt, the shake and the push."""
        self.pitch_deg = self.roll_deg = 0.0
        self._shake_deg = self._push_mps = 0.0
        self._shake_until = self._push_until = 0.0

    def take_back_angles(self, robot: MockNebiRobot) -> None:
        """At the start of a step: the angles that the last step put on are the hands', not the robot's."""
        robot.pitch_deg -= self._added_pitch_deg
        robot.roll_deg -= self._added_roll_deg
        self._added_pitch_deg = self._added_roll_deg = 0.0

    def push_speed(self, now: float) -> float | None:
        """The speed that a push gives the robot now, or None when nobody pushes it."""
        return self._push_mps if now < self._push_until else None

    def add_angles(self, robot: MockNebiRobot, now: float) -> None:
        """At the end of a step: the tilt and the shake on top of the robot's own pitch and roll."""
        swing = 0.0
        if now < self._shake_until:
            swing = self._shake_deg * math.sin(2.0 * math.pi * self._shake_hz * (now - self._shake_from))
        self._added_pitch_deg = self.pitch_deg
        self._added_roll_deg = self.roll_deg + swing
        robot.pitch_deg += self._added_pitch_deg
        robot.roll_deg += self._added_roll_deg
