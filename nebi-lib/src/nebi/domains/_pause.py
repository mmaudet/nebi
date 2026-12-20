"""When joystick bit 58, the robot's emergency stop, may change (used by motion)."""

from __future__ import annotations

import time

# An LZ100 shows a change of the bit in its status within 0.2 s (https://github.com/mmaudet/nebi/issues/10). Until this long
# after a change, a status that contradicts it is ignored: it may have been sent before. For the same reason, one that says
# "paused" so soon after a stop was asked for does not make that stop needless.
SETTLE_S = 1.0
# Assumption: the first frames of a session may change the pause too, if the robot remembers another bit. What it says before they
# have had their effect is ignored.
SESSION_SETTLE_S = 0.5


class PauseSwitch:
    """The value of bit 58, which every joystick frame carries, and what the robot says of the pause.

    Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK) calls the bit `ispause`. Whether the robot reads it
    as a level or reacts to its changes is not known, and both fit what was measured on an LZ100. So a stop changes the bit
    once, then leaves it alone as long as the pause holds or may hold: each frame repeats the bit already, and a second change
    could only undo the first. `release()` is the only way back.

    A stop outlives the session with the robot. Asked while the robot is out of reach, it waits for the next session. Asked
    before, it is sent again if the robot comes back without the pause.
    """

    def __init__(self) -> None:
        self.bit = False
        self.asked = False  # a stop was asked for here, and neither released nor seen to end
        self.waiting = False  # it goes out as soon as the robot is in reach and not paused, unless it turns out to be paused
        self.holds = False  # the robot is paused, or may be: a stop was sent, or it said so, and the end was not seen
        self.reported: bool | None = None  # what the robot says since the last change or session, None: nothing yet
        self.in_session = True  # the robot takes the frames, and is heard
        self._may_end = False  # the robot has shown this pause, or has a new session: if it reports none now, it has ended
        self._asked_at = 0.0
        self._settled_at = 0.0
        self._listen_from = 0.0
        self._send_from = 0.0

    @property
    def in_force(self) -> bool:
        """Nothing should move the robot: a stop was asked for here, or the robot says that something else has paused it."""
        return self.asked or self.reported is True

    @property
    def unconfirmed(self) -> bool:
        """A stop was asked for here, and the robot does not say that it is paused."""
        return self.asked and self.reported is not True

    @property
    def unsent(self) -> bool:
        """A stop was asked for here, and has not gone out: the robot is out of reach, or its session has just begun."""
        return self.waiting and not (self.in_session and self.holds)

    def stop(self) -> None:
        self.asked = self.waiting = True
        self._asked_at = time.monotonic()

    def release(self) -> None:
        """Out of reach, the stop is only forgotten: a release must not go out later, when nobody expects the robot to move. A
        robot that comes back paused says so."""
        self.asked = self.waiting = False
        if self.in_session and self.holds:
            self._change(holds=False)

    def next_bit(self) -> bool:
        """The bit for a frame that leaves now. This is where a stop that waits goes out."""
        if self.unsent and self.in_session and time.monotonic() >= self._send_from:
            self._change(holds=True)
        return self.bit

    def report(self, paused: bool) -> None:
        """The robot's status says whether it is paused."""
        now = time.monotonic()
        if not self.in_session or now < self._listen_from or (paused != self.holds and now < self._settled_at):
            return
        self.reported = paused
        self._send_from = now
        if paused:
            self.holds = self._may_end = True
            if now >= self._asked_at + SETTLE_S:
                self.waiting = False
        elif self._may_end:
            self.holds = False
            self.asked = self.waiting  # something else has ended the pause: only a stop that is still to be sent goes on

    def session_ended(self) -> None:
        """Nobody sees the robot until the next session: what it said last no longer confirms anything."""
        self.in_session = False
        self.reported = None
        self.waiting = self.asked

    def new_session(self) -> None:
        """The bit keeps its value, so that the first frames neither set nor release a pause. A stop that waits goes out once the
        robot has said that it is not paused: if it is, whatever paused it, a change of the bit could release it (assumption). A
        robot that says nothing gets the stop after `SETTLE_S`."""
        now = time.monotonic()
        self.in_session = True
        self.reported = None
        self._listen_from = now + SESSION_SETTLE_S
        self._send_from = now + SETTLE_S
        self._may_end = self.holds

    def _change(self, *, holds: bool) -> None:
        self.bit = not self.bit
        self.holds = holds
        self.waiting = False
        self.reported = None
        self._may_end = False
        self._settled_at = time.monotonic() + SETTLE_S
