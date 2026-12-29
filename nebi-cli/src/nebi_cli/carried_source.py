"""The carried-state source of nebi-cli: it tells when the robot is lifted, carried or shoved, from what the robot reports.

It is off by default. `nebi up --carried-source` (saved with the target, until `nebi up --no-carried-source`) or `nebi-cockpit
serve --carried-source` turns it on, through `AgentRuntime.enable_carried_source`, and then it answers the `CarriedStateProvider`
of `extensions.py`, so that `nebi status` names it and the safety check refuses the moves of the body and the stunts while it
says that the robot is carried. The method is `carry_interlock.py`, ported from beni-lab: this module gives it what it reads and
says what it answered.

It only locks. It answers True, with what the interlock read, while the interlock is locked, and None otherwise: never False.
Nobody checked on an LZ100 what its reports are when it is lifted (https://github.com/mmaudet/nebi/issues/10), so that no sign
of being carried does not say that the robot is free, and a False would take protections away: a stunt would no longer need
`--ignore-carried` (`SafetyGate.precheck`), and the idle life would start to do body moves (`IdleLoop`). Turning the source on
can only add refusals. A later ticket, once that check is recorded, may let it answer False.

What it reads, every time the robot sends its status (`/status/robot/status`, as the telemetry decodes it):

* the pitch, the roll and the speed of that report;
* whether a stick is off its centre in the joystick state of the client (`lx`, `ly`, `rx` and the roll: not `ry`, which only tilts
  the camera), which makes the move a command. The sticks are looked at every `POLL_S`, between two reports too, so that a stick
  that is pushed and let go between two reports still starts the grace of the braking;
* whether a jump or a flip was sent (`MotionController.last_stunt` of nebi-lib), whoever sent it: `nebi`, a button of the
  cockpit, the gamepad or a script. The interlock then pauses its checks for a while (`grant_stunt_grace`);
* whether `robot_state` changed since the last report, which gives the interlock the grace of a stand up or of a sit down (for 3 s
  only a tilt of 44 degrees locks it). That every change of it is a posture that was asked for is an assumption: nobody checked
  what an LZ100 reports when it is lifted;
* whether the robot has a task of its own, by `autonomy_reason` of `idle_ops.py`: docked, tracking, a game, a mission other than
  the camera's or idle's, or a camera mode other than Manual.

What it does not see: a stick that something else holds, such as the remote controller or the official app, which would move the
robot with no stick here, and a stunt that something else starts for the same reason; and a robot that is lifted and held level
and still. Nobody checked what the reports of an LZ100 say in the first case. If they read as a shove or a tilt, the robot reads
as carried until it has been calm for 2.5 s. A robot held level and still gives no sign.

The answer is None, with the reason, when there is no link, no report yet, or no report for `STALE_AFTER_S` while the robot was
free, and when the interlock is not locked (`NO_SIGN_REASON`). A robot that was locked stays locked when the reports stop: the
last thing known is that it was carried.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from nebi.domains.motion import STICK_EPS, SentStunt
from nebi_cli.carry_interlock import CarryInterlock
from nebi_cli.idle_ops import autonomy_reason

if TYPE_CHECKING:
    from nebi.client import AsyncNebiClient
    from nebi_cockpit.app import NebiServerManager

__all__ = ["CARRIED_SOURCE_OWNER", "NO_SIGN_REASON", "POLL_S", "REASON_PREFIX", "STALE_AFTER_S", "CarriedSource"]

logger = logging.getLogger(__name__)

REASON_PREFIX = "interlock"  # starts every reason that the source gives: `interlock: picked up or tipped (...)`
CARRIED_SOURCE_OWNER = "nebi-cli (--carried-source)"  # what `nebi status` gives as the source of the carried state
NO_SIGN_REASON = (
    "no sign of being carried, which does not say that the robot is free: nobody checked on an LZ100 what its reports are "
    "when it is lifted, see https://github.com/mmaudet/nebi/issues/10"
)
STATUS_TOPIC = "/status/robot/status"
# How often, in seconds, the client is looked at: the sticks, the last stunt, and whether the robot sent a new status. The
# simulator sends a status every second tick of a loop of 24 frames a second (`_simulation_loop` in nebi/sim/robot.py, where the
# cockpit makes it with `video_fps=24`; the comment of that loop says 12.5 Hz), so about 12 a second, 80 ms apart: 20 ms sees each
# of them, and a short push of a stick. What an LZ100 sends was not checked (https://github.com/mmaudet/nebi/issues/10).
POLL_S = 0.02
STALE_AFTER_S = 1.0  # a robot that was free and has not reported for so long is of unknown state


class CarriedSource:
    """A `CarriedStateProvider` that answers from the status reports of the robot that the cockpit's manager is linked to."""

    def __init__(self, manager: NebiServerManager) -> None:
        self._manager = manager
        self.interlock = CarryInterlock()
        self._task: asyncio.Task[None] | None = None
        self._client: AsyncNebiClient | None = None
        self._last_seen_stamp = 0.0  # the stamp of the last status that was looked at: `telemetry.topic_ts`
        # The stamp of the last status that went to the interlock, and None before the first: the age of the answer.
        self._last_fed_stamp: float | None = None
        self._posture: int | None = None
        self._last_stunt: SentStunt | None = None  # the last stunt of the client that the interlock was told of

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
        """`(True, why)` while the interlock is locked, and `(None, why)` otherwise: never False, see the module's text. The
        reason always starts with `REASON_PREFIX`."""
        if not self.running:
            return None, f"{REASON_PREFIX}: not running"
        client = self._client
        if client is None or not client.connected:
            return None, f"{REASON_PREFIX}: no link to the robot"
        if self._last_fed_stamp is None:
            return None, f"{REASON_PREFIX}: no status report from the robot yet"
        age = time.monotonic() - self._last_fed_stamp
        if self.interlock.locked:
            late = f" (no report for {age:.1f} s)" if age > STALE_AFTER_S else ""
            return True, f"{REASON_PREFIX}: {self.interlock.detail}{late}"
        if age > STALE_AFTER_S:
            return None, f"{REASON_PREFIX}: the robot has not reported for {age:.1f} s"
        return None, f"{REASON_PREFIX}: {NO_SIGN_REASON}"

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(POLL_S)
            try:
                self.poll()
            except Exception:  # whatever went wrong, the answer goes stale and says so: it never says a robot is free
                logger.debug("carried-state poll failed", exc_info=True)

    def poll(self) -> None:
        """Look at the client once: the sticks, the last stunt, and the status if it is a new one."""
        client = self._manager.client
        if client is not self._client:  # another robot, or the same one reached again: nothing known of it
            self._client = client
            self.interlock.reset()
            self._last_seen_stamp = 0.0
            self._last_fed_stamp = None
            self._posture = None
            self._last_stunt = None
        if client is None or not client.connected:
            return
        sticks = any(abs(v) > STICK_EPS for v in _body_sticks(client))
        if sticks:
            self.interlock.mark_commanded_motion(time.monotonic())
        stunt = client.motion.last_stunt
        if stunt is not None and stunt != self._last_stunt:  # before the status: what it says may be the stunt's
            self._last_stunt = stunt
            self.interlock.grant_stunt_grace(stunt.at, stunt.kind)
        tel = client.telemetry
        stamp = tel.topic_ts.get(STATUS_TOPIC)
        if stamp is None or stamp == self._last_seen_stamp:
            return
        self._last_seen_stamp = stamp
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
        self._last_fed_stamp = stamp


def _body_sticks(client: AsyncNebiClient) -> tuple[float, float, float, float]:
    """The axes that move the body: the left stick, the yaw and the body roll. Not `ry`, which only tilts the camera."""
    j = client.motion.joystick
    return j.lx, j.ly, j.rx, j.roll
