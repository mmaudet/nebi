"""The carried-state source of nebi-cli: it tells when the robot is lifted, carried or shoved, from what the robot reports.

It is off by default. `nebi up --carried-source` or `nebi-cockpit serve --carried-source` turns it on, through
`AgentRuntime.enable_carried_source`, and then it answers the `CarriedStateProvider` of `extensions.py`, so that `nebi status`
names it and the safety check refuses the moves of the body and the stunts while it says that the robot is carried. The method
is `carry_interlock.py`, ported from beni-lab: this module gives it what it reads and says what it answered.

What it reads, every time the robot sends its status (`/status/robot/status`, as the telemetry decodes it):

* the pitch, the roll and the speed of that report;
* whether a stick is off its centre in the joystick state of the client (`lx`, `ly`, `rx` and the roll: not `ry`, which only tilts
  the camera), which makes the move a command. The sticks are looked at every `POLL_S`, between two reports too, so that a stick
  that is pushed and let go between two reports still starts the grace of the braking;
* whether `robot_state` changed since the last report, which gives the interlock the grace of a stand up or of a sit down (for 3 s
  only a tilt of 44 degrees locks it). That every change of it is a posture that was asked for is an assumption: nobody checked
  what an LZ100 reports when it is lifted;
* whether the robot has a task of its own, by `autonomy_reason` of `idle_ops.py`: docked, tracking, a game, a mission other than
  the camera's or idle's, or a camera mode other than Manual.

What it does not see: a stick that something else holds, such as the remote controller or the official app, which would move the
robot with no stick here; a jump or a flip, which nebi's motion controller sends as a pulse of its own and not through the sticks;
and a robot that is lifted and held level and still. Nobody checked what the reports of an LZ100 say in the first two cases. If
they read as a shove or a tilt, the robot reads as carried until it has been calm for 2.5 s: on the simulator, a jump does not lock
the robot and a flip does. A robot held level and still reads as not carried.

The answer is unknown (None) when there is no link, no report yet, or no report for `STALE_AFTER_S` while the robot was free. A
robot that was locked stays locked when the reports stop: the last thing known is that it was carried.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from nebi.domains.motion import STICK_EPS
from nebi_cli.carry_interlock import CarryInterlock
from nebi_cli.idle_ops import autonomy_reason

if TYPE_CHECKING:
    from nebi.client import AsyncNebiClient
    from nebi_cockpit.app import NebiServerManager

__all__ = ["OWNER", "POLL_S", "SOURCE_NAME", "STALE_AFTER_S", "CarriedSource"]

logger = logging.getLogger(__name__)

SOURCE_NAME = "interlock"  # starts what the source says: `interlock: picked up or tipped (...)`
OWNER = "nebi-cli (--carried-source)"  # what `nebi status` gives as the source of the carried state
STATUS_TOPIC = "/status/robot/status"
POLL_S = (
    0.02  # how often the client is looked at: well inside the 80 to 100 ms between two reports, and inside a short stick push
)
STALE_AFTER_S = 1.0  # a robot that was free and has not reported for so long is of unknown state


class CarriedSource:
    """A `CarriedStateProvider` that answers from the status reports of the robot that the cockpit's manager is linked to."""

    def __init__(self, manager: NebiServerManager) -> None:
        self._manager = manager
        self.interlock = CarryInterlock()
        self._task: asyncio.Task[None] | None = None
        self._client: AsyncNebiClient | None = None
        self._stamp = 0.0  # the stamp of the last status that was looked at: `telemetry.topic_ts`
        self._posture: int | None = None
        self._last_report: float | None = None  # the stamp of the last status that went to the interlock

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._run(), name="nebi-agent-carried-source")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def carried_state(self) -> tuple[bool | None, str]:
        """`(True/False, source)`, or `(None, why)` when the state is unknown. The text always starts with `SOURCE_NAME`."""
        if not self.running:
            return None, f"{SOURCE_NAME}: not running"
        client = self._client
        if client is None or not client.connected:
            return None, f"{SOURCE_NAME}: no link to the robot"
        if self._last_report is None:
            return None, f"{SOURCE_NAME}: no status report from the robot yet"
        age = time.monotonic() - self._last_report
        if self.interlock.locked:
            late = f" (no report for {age:.1f} s)" if age > STALE_AFTER_S else ""
            return True, f"{SOURCE_NAME}: {self.interlock.detail}{late}"
        if age > STALE_AFTER_S:
            return None, f"{SOURCE_NAME}: the robot has not reported for {age:.1f} s"
        return False, f"{SOURCE_NAME}: no sign of being carried"

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(POLL_S)
            try:
                self.poll()
            except Exception:  # whatever went wrong, the answer goes stale and says so: it never lies about a robot that is free
                logger.debug("carried-state poll failed", exc_info=True)

    def poll(self) -> None:
        """Look at the client once: the sticks, and the status if it is a new one."""
        client = self._manager.client
        if client is not self._client:  # another robot, or the same one reached again: nothing known of it
            self._client = client
            self.interlock.reset()
            self._stamp = 0.0
            self._posture = None
            self._last_report = None
        if client is None or not client.connected:
            return
        sticks = any(abs(v) > STICK_EPS for v in _body_sticks(client))
        if sticks:
            self.interlock.mark_commanded_motion(time.monotonic())
        tel = client.telemetry
        stamp = tel.topic_ts.get(STATUS_TOPIC)
        if stamp is None or stamp == self._stamp:
            return
        self._stamp = stamp
        if self._posture is not None and tel.robot_state != self._posture:
            self.interlock.grant_posture_grace(stamp)
        self._posture = tel.robot_state
        self.interlock.update(
            stamp,
            tel.pitch_deg,
            tel.roll_deg,
            speed_mps=tel.velocity_mps,
            commanding=sticks,
            busy=autonomy_reason(client) is not None,
        )
        self._last_report = stamp


def _body_sticks(client: AsyncNebiClient) -> tuple[float, float, float, float]:
    """The axes that move the body: the left stick, the yaw and the body roll. Not `ry`, which only tilts the camera."""
    j = client.motion.joystick
    return j.lx, j.ly, j.rx, j.roll
