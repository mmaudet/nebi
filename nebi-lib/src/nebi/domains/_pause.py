"""When joystick bit 58, the robot's emergency stop, may change (used by motion)."""

from __future__ import annotations

import time

# An LZ100 shows a change of the bit in its status within 0.2 s (https://github.com/mmaudet/nebi/issues/10). Until this long
# after a change, a status that contradicts it is ignored: it may have been sent before.
SETTLE_S = 1.0


class PauseSwitch:
    """The value of bit 58, which every joystick frame carries, and what the robot says of the pause.

    Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK) calls the bit `ispause`. Whether the robot reads it
    as a level or reacts to its changes is not known, and both fit what was measured on an LZ100. So `stop()` changes the bit
    once, then leaves it alone as long as the pause holds or may hold: each frame repeats the bit already, and a second change
    could only undo the first. `release()` is the only way back.
    """

    def __init__(self) -> None:
        self.bit = False
        self.holds = False  # the robot is paused, or may be: it was asked to, and its end was not seen
        self.reported: bool | None = None  # what the robot says since the last change or session, None: nothing yet
        self._may_end = False  # the robot has shown this pause, or has a new session: if it reports none now, it has ended
        self._settled_at = 0.0

    @property
    def unconfirmed(self) -> bool:
        """The robot may be paused, and does not say so."""
        return self.holds and self.reported is not True

    def stop(self) -> None:
        if not self.holds:
            self._change(holds=True)

    def release(self) -> None:
        if self.holds:
            self._change(holds=False)

    def report(self, paused: bool) -> None:
        """The robot's status says whether it is paused."""
        if paused != self.holds and time.monotonic() < self._settled_at:
            return
        self.reported = paused
        if paused:
            self.holds = self._may_end = True
        elif self._may_end:
            self.holds = False

    def session_ended(self) -> None:
        """Nobody sees the robot until the next session: what it said last no longer confirms anything."""
        self.reported = None

    def new_session(self) -> None:
        """The bit keeps its value, so that the first frames neither set nor release a pause."""
        self.reported = None
        if self.holds:
            self._may_end = True
            self._settled_at = time.monotonic() + SETTLE_S

    def _change(self, *, holds: bool) -> None:
        self.bit = not self.bit
        self.holds = holds
        self.reported = None
        self._may_end = False
        self._settled_at = time.monotonic() + SETTLE_S
