"""`FollowWatchdog`: a lock, Spotlight or follow that this cockpit started ends when nobody controls it any more.

Only the sticks have a dead-man (`ws_routes.JoystickDeadman`). Once a target is locked, nothing else ends the lock when the
page that asked for it closes or freezes, its computer sleeps or a script dies, so the cockpit does it: with no live control
client for `timeout_s`, it centres the sticks, asks for Manual and releases the target, until the telemetry confirms it.
Nothing else: no sit, no emergency stop. It lives in `NebiServerManager`, next to the one robot link, and not in a
WebSocket handler, which dies with its socket.

What arms it. `on_publish` is registered with `AsyncNebiClient.add_publish_listener`, the one place every command passes
(REST routes, `/ws/control`, the embedded `nebi` agent API, which calls the client directly, and a raw `nebi pub`), and it
survives reconnects. A request counts when it is a `/cmd/tracking/ctrl_cmd` that starts tracking, or a `/cmd/mission/request`
for the camera mission with a sub-mode other than Manual and Ego (so Spotlight and Follow, whatever their numbers). The
telemetry never arms it: a follow started from the robot's remote or the phone app is left alone.

What keeps it alive. A live control client: a `/ws/control` page that answered within `timeout_s` (it answers the status
messages the server pushes, about twice a second, from its message handler), or a script that called
`POST /api/control/heartbeat` within `timeout_s`. An open page is a live client even if it did not start the follow. Nobody
keeps it alive once it was ended on purpose (`end()`): then T4 is there for a release that the robot did not get.

When the robot is seen free. Both status topics show neither a target nor a mode that follows one, and both arrived after
`_proof_from`: the latest release requested from outside, or the decision to stop. They come at different rates (a real LZ100
sends the tracking status once per second, the scheduler's ten times: https://github.com/mmaudet/nebi/issues/10), so one of
them can be a second old, and would read as "free" while the robot still follows. After a request that starts something,
`_proof_from` is `shown_within_s` later, even if a release follows at once: the robot needs a moment, and "free" may only
mean "not started yet". The retries of a release do not move it, or they could keep step with the status and never see the
end. While it is being released, a robot that sends no tracking status for `silent_after_s`, the link being up, is judged on the
scheduler's status alone: nobody has recorded whether a real one sends it with nobody in view, and a release without an end
would take the robot back every second from whoever drives it.

A robot in another mode. Somebody may have sent it to its dock, to companion or to ego in the meantime. Manual would end that,
so it is not asked for. If the robot still has the target, that is released, once: whatever it tracks there afterwards is the
business of that mode.

States and transitions (the tests in `test_follow_watchdog_states.py` carry their numbers):

    disarmed --T1: arm request--> armed
    armed    --T2: another arm request: the clock restarts--> armed
    armed    --T3: proof of life (kept alive): the clock restarts--> armed
    armed    --T4: no proof of life for `timeout_s`, or not seen free that long after `end()`, link up--> stopping
                   (the reason is logged)
    stopping --T5: not seen free after `retry_s`: neutral, Manual and unlock again--> stopping
    stopping --T6: seen free--> disarmed   (`last_stop` is recorded)
    stopping --T6 too: in another mode, and it acknowledged the release--> disarmed
    stopping --T7: an arm request supersedes the stop in flight--> armed
    armed    --T8: seen free: it ended by itself or through the cockpit, or the robot ignored the request--> disarmed
    armed|stopping --T9: the robot link is down: nothing happens, the intent is kept, it acts when the link is back
    armed|stopping --T10: shutdown or disconnect: release once, bounded, then close--> disarmed, or stopping after a
                          disconnect that the robot did not acknowledge: the next link gets the release
    disarmed --T11: whatever the telemetry shows--> disarmed
    armed|stopping --T12: the link is now to another robot, by its serial number--> disarmed

The clock and the robot link are injected (`clock`, `get_client`), and the timings are plain attributes, so that the tests
do not wait in real time.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Literal

from nebi.types import NO_TARGET_ID, CameraSubMode, MissionId

if TYPE_CHECKING:
    from nebi.client import AsyncNebiClient
    from nebi.types import RobotTelemetrySnapshot

logger = logging.getLogger(__name__)

TIMEOUT_S = 2.0
"""No live control client for this long: the watchdog releases the target."""
RETRY_S = 1.0
"""While the telemetry does not confirm the release, it is asked again this often."""
POLL_S = 0.1
SHOWN_WITHIN_S = 2.0
"""A status that arrives this long after a request shows its effect, if it had one: on a real LZ100, a selection takes up to
0.5 s (https://github.com/mmaudet/nebi/issues/10)."""
MODE_SHOWN_WITHIN_S = 0.5
"""The same for the mode alone: a real LZ100 is in Spotlight when it acknowledges it, and reports its mode about ten times per
second (same issue)."""
SILENT_AFTER_S = 5.0
"""Five times the period of the tracking status: a robot that is silent for so long does not send it any more."""
REQUEST_TIMEOUT_S = 1.0
"""Per request of a release attempt (the default of 2 s would let one attempt outlast the retry period)."""
CLOSE_BOUND_S = 2.0
"""The release before a shutdown or a disconnect takes this long in all, whatever the robot answers."""

WatchdogState = Literal["disarmed", "armed", "stopping"]
DISARMED: WatchdogState = "disarmed"
ARMED: WatchdogState = "armed"
STOPPING: WatchdogState = "stopping"

CTRL_CMD = "/cmd/tracking/ctrl_cmd"
MISSION_REQUEST = "/cmd/mission/request"
TRACKING_STATUS = "/status/tracking/status"
SCHEDULER_STATUS = "/status/scheduler/status"
# Camera sub-modes in which the robot is not following anything. Spotlight and Follow are everything else, whatever
# their numbers are in the nebi version at hand.
_FREE_SUB_MODES = (int(CameraSubMode.MANUAL), int(CameraSubMode.EGO_INTERACTION))


def in_follow_mode(t: RobotTelemetrySnapshot) -> bool:
    return t.mission_id == int(MissionId.CAMERA) and t.sub_mode not in _FREE_SUB_MODES


def classify(topic: str, msg: Any) -> Literal["arm", "release"] | None:
    """`"arm"` for a published message that starts a lock, Spotlight or follow, `"release"` for one that ends it."""
    data = getattr(msg, "data", None)
    if data is None:
        return None
    if topic == CTRL_CMD:
        return "arm" if int(data.start_tracking) else "release"
    if topic == MISSION_REQUEST:
        takes_over = int(data.mission_id) == int(MissionId.CAMERA) and int(data.sub_mode) not in _FREE_SUB_MODES
        return "arm" if takes_over else "release"
    return None


class FollowWatchdog:
    def __init__(
        self,
        get_client: Callable[[], AsyncNebiClient | None],
        *,
        timeout_s: float = TIMEOUT_S,
        retry_s: float = RETRY_S,
        poll_s: float = POLL_S,
        shown_within_s: float = SHOWN_WITHIN_S,
        mode_shown_within_s: float = MODE_SHOWN_WITHIN_S,
        silent_after_s: float = SILENT_AFTER_S,
        request_timeout_s: float = REQUEST_TIMEOUT_S,
        close_bound_s: float = CLOSE_BOUND_S,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._get_client = get_client
        self.timeout_s = timeout_s
        self.retry_s = retry_s
        self.poll_s = poll_s
        self.shown_within_s = shown_within_s
        self.mode_shown_within_s = mode_shown_within_s
        self.silent_after_s = silent_after_s
        self.request_timeout_s = request_timeout_s
        self.close_bound_s = close_bound_s
        self._clock = clock  # the one of `telemetry.topic_ts`
        self._wall_clock = wall_clock
        self.state = DISARMED
        self.last_stop: dict[str, Any] | None = None  # the last one that went through
        self._stop_under_way: dict[str, Any] | None = None
        self._last_alive = 0.0
        self._ended = False  # on purpose, since the last arm request
        self._sockets: dict[int, float] = {}  # open `/ws/control` sockets, each with when it last answered
        self._next_socket = 0
        self._attempt_at = float("-inf")
        self._epoch = 0  # +1 for every arm request: an attempt in flight stops when it no longer matches
        self._proof_from = 0.0  # a status received before this does not prove that the robot is free
        self._mode_shown_from = 0.0  # a status received before this may still show the mode before the arm request
        self._link_down_at = 0.0  # the last time the link was seen down: the robot could not be heard then
        self._robot = ""  # the serial number of the robot that the arm request went to ("": it did not say)
        self._task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------ status

    def status(self) -> dict[str, Any]:
        """The `control` object of `/api/status` and of the status pushed on `/ws/control`.

        `armed` is true while something is watched or being released. `clients` counts the `/ws/control` pages that answered
        within `timeout_s`; a script's heartbeats keep a lock alive without being counted there. `last_stop` is the last
        release that went through: why, and when it was decided."""
        now = self._clock()
        clients = sum(1 for answered_at in self._sockets.values() if now - answered_at < self.timeout_s)
        return {"armed": self.state != DISARMED, "clients": clients, "last_stop": self.last_stop}

    @property
    def arm_requests(self) -> int:
        """How many requests to select a target or to enter Spotlight or Follow this cockpit's client has sent, whoever asked."""
        return self._epoch

    def lifetime_note(self) -> str:
        """What a client that locks a target and leaves has to know (`nebi track` and `nebi follow --detach` reply with it)."""
        return (
            f"The lock lasts only while a cockpit page is open on this server, a `nebi follow` runs, or POST "
            f"/api/control/heartbeat arrives at least every {self.timeout_s:g} s. With none of them, the robot is put back in "
            f"Manual and its target released {self.timeout_s:g} s later."
        )

    # ------------------------------------------------------------------ proof of life

    def opened(self) -> int:
        """A `/ws/control` socket was accepted. Returns its key; a page that just connected counts as alive."""
        key = self._next_socket
        self._next_socket += 1
        self._sockets[key] = 0.0
        self.alive(key)
        return key

    def closed(self, key: int) -> None:
        self._sockets.pop(key, None)

    def alive(self, key: int | None = None) -> None:
        """T3: a page answered (`key` is its socket) or a script sent a heartbeat (no key): the clock restarts."""
        now = self._clock()
        if not self._ended:
            self._last_alive = now
        if key is not None and key in self._sockets:
            self._sockets[key] = now

    def end(self) -> None:
        """Whatever was started is over, and the caller asks the robot to release it: nobody keeps it alive any more. T4 asks
        again when the robot is not seen free `timeout_s` after its status could show it."""
        self._ended = True
        self._last_alive = max(self._clock(), self._proof_from)

    # ------------------------------------------------------------------ arming

    def on_publish(self, topic: str, msg: Any) -> None:
        """`AsyncNebiClient.add_publish_listener` callback: every command this cockpit's client sends."""
        kind = classify(topic, msg)
        if kind == "arm":
            self._arm()
        elif kind == "release" and self.state == ARMED:  # while stopping, the requests are the watchdog's own
            now = self._clock()  # whoever asked is a live controller, and the status has the time to show it
            self._last_alive = max(self._last_alive, now)
            self._proof_from = max(self._proof_from, now)  # what `_arm` asked for still holds

    def _arm(self) -> None:
        self._ended = False
        self._last_alive = self._clock()  # whoever asked is a live controller at this moment
        self._proof_from = self._last_alive + self.shown_within_s
        self._mode_shown_from = self._last_alive + self.mode_shown_within_s
        self._epoch += 1
        client = self._get_client()
        self._robot = client.telemetry.serial_number if client is not None else ""
        self.state = ARMED  # also from STOPPING: a new request supersedes the stop in flight
        self._start_loop()

    # ------------------------------------------------------------------ the loop

    def _start_loop(self) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (a caller driving `tick()` itself)
        if self._task is None or self._task.done():
            self._task = running.create_task(self._run(), name="nebi-follow-watchdog")

    async def _run(self) -> None:
        while self.state != DISARMED:
            try:
                await self.tick()
            except Exception:  # a bug here must not end the protection silently
                logger.exception("follow watchdog tick failed")
            await asyncio.sleep(self.poll_s)

    async def tick(self) -> None:
        """One evaluation of the state machine (the loop calls it every `poll_s`)."""
        if self.state == DISARMED:
            return
        client = self._get_client()
        if client is None or not client.connected:
            self._link_down_at = self._clock()
            return  # T9: the link is down; the intent is kept and acted on when it is back
        if self._is_another_robot(client):  # T12
            logger.warning("follow watchdog: connected to another robot; the one that was following is not released")
            self.state = DISARMED
            return
        if self._seen_free(client):  # T6, T8
            self._disarm()
            return
        now = self._clock()
        if self.state == ARMED:
            if now - self._last_alive < self.timeout_s:
                return
            self._begin_stop(  # T4
                "the robot did not release the target" if self._ended else f"no control client answered for {self.timeout_s:g} s"
            )
        if now - self._attempt_at >= self.retry_s:  # T5, and the first attempt right after T4
            self._attempt_at = now
            if await self._release_once(client) and self.left_for_another_mode(client):  # T6
                self._disarm()

    async def aclose(self) -> None:
        """Stop the loop; a later arm request starts a new one."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait({task})  # unlike `await task`, it does not confuse the end of the task with our own cancellation

    async def release_before_close(self, reason: str, *, final: bool = False) -> None:
        """T10: the cockpit drops the robot link, or shuts down (`final`). Release once, `close_bound_s` in all, then the
        caller closes.

        A failure to release (the robot does not answer, the link is down) is logged and never raised: it must not prevent
        the shutdown. After a mere disconnect the robot may still be following, so the stop stays under way and the next
        link gets it; or this one, when a newer link operation cancels the disconnect and keeps the link."""
        acknowledged = False
        try:
            await self.aclose()
            if self.state == DISARMED:
                return
            client = self._get_client()
            if self.state == ARMED:  # when a stop is already under way, its own reason stays
                self._begin_stop(reason)
            if client is None or not client.connected:
                logger.warning("follow watchdog: the robot link is down, so the target could not be released")
            else:
                acknowledged = await asyncio.wait_for(self._release_once(client), self.close_bound_s)
        except TimeoutError:
            logger.warning("follow watchdog: the release did not finish within %g s; closing anyway", self.close_bound_s)
        except Exception:
            logger.exception("follow watchdog: the release failed; closing anyway")
        finally:
            if acknowledged or final:
                self._disarm()
            else:
                self._start_loop()  # ends at once when nothing is armed

    def _begin_stop(self, reason: str) -> None:
        self.state = STOPPING
        self._attempt_at = float("-inf")
        self._proof_from = self._clock()
        self._stop_under_way = {"reason": reason, "at": self._wall_clock()}
        logger.warning("follow watchdog: %s; asking for Manual and releasing the target", reason)

    def _disarm(self) -> None:
        if self.state == STOPPING:
            self.last_stop = self._stop_under_way  # not before: T7 and T12 end a stop that released nothing
        self.state = DISARMED

    # ------------------------------------------------------------------ what the robot reports

    def _is_another_robot(self, client: AsyncNebiClient) -> bool:
        serial_number = client.telemetry.serial_number
        return bool(self._robot and serial_number) and serial_number != self._robot

    def _seen_free(self, client: AsyncNebiClient) -> bool:
        """See "When the robot is seen free" at the top of this module.

        A target that was lost still counts while the robot names it. A real LZ100 does so for 4 s, then drops the target and
        goes back to Manual by itself; whether it tracks somebody who comes back within those 4 s is not known
        (https://github.com/mmaudet/nebi/issues/10)."""
        t = client.telemetry
        if in_follow_mode(t):
            return False
        if t.topic_ts.get(SCHEDULER_STATUS, 0.0) <= self._proof_from:
            return False
        tracking_ts = t.topic_ts.get(TRACKING_STATUS, 0.0)
        silent_for = self._clock() - max(tracking_ts, self._proof_from, self._link_down_at)
        if self.state == STOPPING and silent_for >= self.silent_after_s:
            return True
        return tracking_ts > self._proof_from and not t.tracking_active and t.locked_target_id == NO_TARGET_ID

    def left_for_another_mode(self, client: AsyncNebiClient) -> bool:
        """The robot is neither in Manual nor in a mode that follows a target, but in another mission, or in ego: a release does
        not ask for Manual, which would end that. False as long as it may be the mode before the latest arm request."""
        t = client.telemetry
        if t.topic_ts.get(SCHEDULER_STATUS, 0.0) <= self._mode_shown_from:
            return False
        return t.mission_id != int(MissionId.CAMERA) or t.sub_mode == int(CameraSubMode.EGO_INTERACTION)

    # ------------------------------------------------------------------ the release

    async def _release_once(self, client: AsyncNebiClient) -> bool:
        """Centre the sticks, ask for Manual, release the target: the order that was checked on a real LZ100
        (https://github.com/mmaudet/nebi/issues/10). A step that fails does not stop the next ones.
        True when the robot acknowledged them all, and nobody asked for something new in the meantime (T7)."""
        epoch = self._epoch
        acknowledged = True

        async def neutral() -> None:
            if not self._ended:  # whoever ended it has done that, and somebody may drive since
                client.motion.neutral()

        async def manual() -> None:
            if not self.left_for_another_mode(client):
                await client.motion.start_manual_camera_mode(timeout=self.request_timeout_s)

        async def unlock() -> None:
            await client.tracking.unlock_target(timeout=self.request_timeout_s)

        for what, step in (("centre the sticks", neutral), ("ask for Manual", manual), ("release the target", unlock)):
            if self._epoch != epoch or self.state != STOPPING:
                return False  # a new request superseded this attempt
            try:
                await step()
            except Exception as exc:  # the robot may not answer; the next attempt tries again
                logger.warning("follow watchdog: could not %s: %s", what, exc)
                acknowledged = False
        return acknowledged and self._epoch == epoch
