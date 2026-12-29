"""What hands do to the simulated robot: tip it, shake it, push it.

`Handling` holds what the hands do, and says it as numbers: the angles that they add to the robot's own at a given time, and the
speed that they give it. The robot (`MockNebiRobot.put_hands_on` and `take_hands_back`, called by the physics in `sim.physics`)
adds the angles at the end of each step and takes them back at the start of the next one, so that the lean and the roll that the
steps keep stay the robot's own, and nothing of this outlasts `put_down()`. None of it comes through the sticks: that is the
point, since a robot that is lifted, carried or shoved gets no command to say so. The numbers are round ones that a test can work
out by hand. They are not a model of how a hand moves a robot, and nobody compared them with what an LZ100 reports when it is
lifted.
"""

from __future__ import annotations

import math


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

    def angles(self, now: float) -> tuple[float, float]:
        """The pitch and the roll, in degrees, that the hands add to the robot's own at `now`: the tilt, and the shake on the
        roll."""
        swing = 0.0
        if now < self._shake_until:
            swing = self._shake_deg * math.sin(2.0 * math.pi * self._shake_hz * (now - self._shake_from))
        return self.pitch_deg, self.roll_deg + swing

    def push_speed(self, now: float) -> float | None:
        """The speed that a push gives the robot now, or None when nobody pushes it."""
        return self._push_mps if now < self._push_until else None
