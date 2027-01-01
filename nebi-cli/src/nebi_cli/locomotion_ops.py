"""Locomotion commands: posture, stop, bounded drive/turn/move/tilt, stunts, modes, follow, and the refused dock and undock.

Every moving command goes through the MotionGate: it takes the motion lock, starts a new epoch (so `stop`
preempts it) and holds the sticks with a hard time bound, ending at neutral.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from nebi.domains.motion import GEAR_SCALE, MAX_TURN_DEG
from nebi.exceptions import NebiError, NebiFollowUnavailableError
from nebi.types import CameraSubMode, MissionId, SpeedGear, StuntDirection
from nebi_cli import spec as S
from nebi_cli.errors import STANDING, AgentError, bad_arg, parse_xy
from nebi_cli.motion import done_after, neutral, require_mobile
from nebi_cli.registry import Args, CommandGroup, command
from nebi_cli.safety_ops import SpeedCap
from nebi_cli.util import wait_until
from nebi_cli.views import target_confidence
from nebi_cockpit.follow_watchdog import in_follow_mode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from nebi.client import AsyncNebiClient
    from nebi.types import RobotTelemetrySnapshot

logger = logging.getLogger(__name__)

# Hard safety caps per single command.
MAX_DRIVE_M = 5.0
MAX_DRIVE_S = 20.0
MAX_MOVE_S = 10.0

POSTURE_WAIT_S = 8.0  # stand/sit: how long to wait for BALANCING / FOLDED
DEFAULT_CLEARANCE_M = 0.3
GIMBAL_STICK = 0.6  # ry deflection used by `tilt`
STRAFE_SPEED_FACTOR = 0.8  # strafing is slower than driving forward at the same stick deflection

GEAR_BY_NAME = {"soft": SpeedGear.SOFT, "standard": SpeedGear.STANDARD, "sport": SpeedGear.SPORT}

# How long `follow` waits for the tracking to start after it selected a target. The robot takes up to 0.5 s to start it after a
# selection by position, and `tracking_active` comes from `/status/tracking/status`, which arrives once per second
# (https://github.com/mmaudet/nebi/issues/10): 2 s would leave almost no margin, so it waits up to 3 s.
TRACKING_START_WAIT_S = 3.0
SHOWN_WITHIN_S = 1.5  # how long a request that the robot acknowledged may take to show in the telemetry: the same status
MAX_FOLLOW_S = 600.0  # `follow` through the agent API, which holds it here: a caller that is frozen looks like one that waits
FOLLOW_TICK_S, START_TICK_S = 0.2, 0.05
# `nebi follow <style>`: trail, parallel, lead and orbit drive the robot after the target and are not offered yet.
FOLLOW_STYLES = ("trail", "parallel", "lead", "orbit", "spotlight")
FLIPS = {"front": StuntDirection.FRONT_FLIP, "back": StuntDirection.BACK_FLIP,
         "left": StuntDirection.LEFT_FLIP, "right": StuntDirection.RIGHT_FLIP}
DRIVE_AXES = {"forward": ("ly", 1), "backward": ("ly", -1), "left": ("lx", -1), "right": ("lx", 1)}


def _in_spotlight(t: RobotTelemetrySnapshot) -> bool:
    return t.mission_id == int(MissionId.CAMERA) and t.sub_mode == int(CameraSubMode.SPOTLIGHT)


def _follow_cancelled() -> AgentError:
    return AgentError("FOLLOW_CANCELLED", "A release, a stop, an E-STOP or another follow came as this follow was starting.")


@dataclass
class _Odometer:
    """Distance feedback for `drive`: wheel odometry / integrated velocity, else time x nominal speed."""

    integ: float = 0.0
    last: float = field(default_factory=time.monotonic)
    mode: str = "odometry"  # -> "dead_reckoning" when no feedback arrives
    traveled: float = 0.0


class LocomotionCommands(CommandGroup):
    _follow_ends = 0  # +1 for every release, stop and new follow: the follows that were started before are over
    _estops = 0  # +1 for every E-STOP: a follow that is still starting gives up then, one that has started goes on

    # ------------------------------------------------------------------ posture / stop

    @command("stand")
    async def stand(self, a: Args) -> dict[str, Any]:
        c = self.client()
        warnings: list[str] = a["_warnings"]
        if c.telemetry.posture_name in STANDING:
            return {"posture": c.telemetry.posture_name, "already": True, "summary": "already standing"}
        await c.motion.stand(force=bool(a.get("force")))
        if a.get("no_wait"):
            return {"sent": True, "summary": "stand command sent"}
        ok = await wait_until(lambda: c.telemetry.posture_name == "BALANCING", POSTURE_WAIT_S)
        if not ok:
            warnings.append(f"Still {c.telemetry.posture_name} after 8s; check `nebi faults` or retry `nebi stand`.")
        return {"posture": c.telemetry.posture_name, "balancing": ok,
                "summary": "standing and balancing" if ok else f"tried to stand; still {c.telemetry.posture_name}"}

    @command("sit")
    async def sit(self, a: Args) -> dict[str, Any]:
        c = self.client()
        warnings: list[str] = a["_warnings"]
        self.motion.new_epoch()
        if c.telemetry.posture_name in ("FOLDED", "FOLDING"):
            return {"posture": c.telemetry.posture_name, "already": True, "summary": "already sitting (folded)"}
        await c.motion.sit()
        if a.get("no_wait"):
            return {"sent": True, "summary": "sit command sent"}
        ok = await wait_until(lambda: c.telemetry.posture_name == "FOLDED", POSTURE_WAIT_S)
        if not ok:
            warnings.append(f"Still {c.telemetry.posture_name} after 8s.")
        return {"posture": c.telemetry.posture_name, "folded": ok,
                "summary": "sat down (folded)" if ok else f"tried to sit; still {c.telemetry.posture_name}"}

    @command("stop")
    async def stop(self, a: Args) -> dict[str, Any]:
        self.motion.new_epoch()
        self._end_follows()
        self.rt.speech.interrupt()  # silence any ongoing `nebi say`
        idle_stopped = await self.rt.idle.stop()
        c = self.client()
        self.motion.new_epoch()  # again: in case the idle loop started something while unwinding
        neutral(c)
        releasing = await self._release_in_background(c)
        res: dict[str, Any] = {"stopped": True, "idle_stopped": idle_stopped, "releasing_target": releasing}
        if idle_stopped:
            res["idle_resume"] = "nebi idle start"
        res["summary"] = (
            "stopped all motion and speech"
            + ("; releasing the target" if releasing else "")
            + ("; idle life paused (resume: `nebi idle start`)" if idle_stopped else "")
        )
        return res

    def _end_follows(self) -> None:
        """The follows that were started are over, and the watchdog asks again when the robot does not get the release."""
        self._follow_ends += 1
        self.manager.watchdog.end()

    async def _release_in_background(self, c: AsyncNebiClient) -> bool:
        """Ask for Manual and release the target, whoever selected it, and do not wait for the robot: each answer can take 2 s.
        False when there is nothing to release. A robot in companion or ego mode only loses a target that nebi selected."""
        watchdog, t = self.manager.watchdog, c.telemetry
        elsewhere = watchdog.left_for_another_mode(c)
        if not watchdog.status()["armed"] and (elsewhere or not (t.tracking_active or in_follow_mode(t))):
            return False
        if not elsewhere:
            self.rt.spawn(c.motion.start_manual_camera_mode(), name="nebi-agent-stop-manual")
        self.rt.spawn(c.tracking.unlock_target(), name="nebi-agent-stop-unlock")
        await asyncio.sleep(0)  # both requests leave now, so they never undo what the next command starts
        return True

    @command("estop")
    async def estop(self, a: Args) -> dict[str, Any]:
        self.motion.new_epoch()
        self._estops += 1
        if (c := self.connected_client()) is not None:
            neutral(c)
        result = await self.manager.emergency_stop()
        self.events.emit("estop")
        if result["is_paused"] is not True:
            a["_warnings"].append(result["hint"])
        if result["is_paused"]:
            done = "robot paused"
        elif self.connected_client() is not None:
            done = "stop sent, not confirmed by the robot"
        else:
            done = "the robot is out of reach: the stop goes out as soon as it is connected again"
        return {
            "is_paused": result["is_paused"],
            "summary": f"{done}; only a person can release it, with Resume in the cockpit",
        }

    # ------------------------------------------------------------------ bounded stick moves

    @command("drive")
    async def drive(self, a: Args) -> dict[str, Any]:
        c = self.client()
        warnings: list[str] = a["_warnings"]
        force = bool(a.get("force"))
        require_mobile(c, force, warnings)
        direction = a["direction"]
        dist: float | None = a.get("distance")
        dur: float | None = a.get("for")
        if dist is None and dur is None:
            raise AgentError(
                "MISSING_EXTENT",
                "Give a distance (e.g. `nebi drive forward 1m`) or a duration (`--for 2s`).",
                exit_code=S.EXIT_USAGE,
            )
        if dist is not None:
            dist = float(dist)
            if dist <= 0:
                raise bad_arg("Distance must be > 0.")
            if dist > MAX_DRIVE_M:
                warnings.append(f"Distance capped at {MAX_DRIVE_M} m per command; chain commands for longer trips.")
                dist = MAX_DRIVE_M
        if dur is not None:
            dur = min(float(dur), MAX_DRIVE_S)
        speed = max(0.05, min(1.0, float(a.get("speed") or 0.3)))
        cap: SpeedCap | None = a.get("_speed_cap")
        if cap and speed > cap.limit:
            speed = cap.limit
            warnings.append(f"{cap.reason}: speed capped to {cap.limit}.")
        clearance = a.get("clearance")
        clearance_cm = float(DEFAULT_CLEARANCE_M if clearance is None else clearance) * 100.0
        t = c.telemetry
        if direction == "forward" and clearance_cm > 0 and t.obstacle_cm and t.obstacle_cm < clearance_cm and not force:
            raise AgentError(
                "OBSTACLE_AHEAD",
                f"Obstacle {t.obstacle_cm} cm ahead (clearance {clearance_cm:.0f} cm).",
                hint="`nebi look` to check; turn away, back up, or pass --clearance 0 / --force if it is a false reading.",
                exit_code=S.EXIT_SAFETY,
            )
        axis, sign = DRIVE_AXES[direction]
        axes = {axis: sign * speed}
        max_mps, _ = await c.motion.kinematics()
        nominal_mps = speed * max_mps * GEAR_SCALE.get(c.motion.joystick.speed_gear, 1.0) * (STRAFE_SPEED_FACTOR if axis == "lx" else 1.0)
        dur_s = float(dur) if dur is not None else 0.0
        est_s = (dist / nominal_mps) if dist is not None else dur_s
        max_s = min(MAX_DRIVE_S + 2, (est_s * 2.5 + 2.0) if dist is not None else dur_s)

        start_odom = t.session_odom_m
        st = _Odometer()

        async with self.motion.lock:
            epoch = self.motion.new_epoch()

            def until(el: float) -> str | None:
                now = time.monotonic()
                dt, st.last = now - st.last, now
                st.integ += abs(t.velocity_mps) * dt
                odo = max(0.0, c.telemetry.session_odom_m - start_odom)
                fb = max(odo, st.integ)
                if st.mode == "odometry" and el > 1.5 and fb < 0.01:
                    st.mode = "dead_reckoning"
                st.traveled = fb if st.mode == "odometry" else nominal_mps * el
                if direction == "forward" and clearance_cm > 0 and 0 < c.telemetry.obstacle_cm < clearance_cm and not force:
                    return "obstacle"
                if dist is not None:
                    lead = abs(c.telemetry.velocity_mps) * 0.15 if st.mode == "odometry" else 0.0
                    if st.traveled + lead >= dist:
                        return "reached"
                elif el >= dur_s:
                    return "duration"
                return None

            reason, elapsed = await self.motion.hold_axes(c, axes, epoch=epoch, until=until, max_s=max_s)
        await asyncio.sleep(0.35)  # let it brake, then read final odometry
        if st.mode == "odometry":
            st.traveled = max(st.traveled, c.telemetry.session_odom_m - start_odom)
        if st.mode == "dead_reckoning":
            warnings.append("No odometry/velocity feedback; distance is an open-loop estimate. Verify with `nebi look`.")
        if reason == "obstacle":
            warnings.append(f"Stopped early: obstacle at {c.telemetry.obstacle_cm} cm.")
        res = {
            "direction": direction,
            "traveled_m": round(st.traveled, 2),
            "elapsed_s": round(elapsed, 2),
            "stopped_reason": reason,
            "feedback": st.mode,
        }
        if dist is not None:
            res["requested_m"] = round(dist, 2)
        res["speed"] = speed
        res["summary"] = f"drove {direction} {res['traveled_m']} m" + (f" of {dist:.2f} m" if dist is not None else "") + \
            f" ({reason}{', estimated' if st.mode == 'dead_reckoning' else ''})"
        if reason in ("timeout", "link_lost") and dist is not None:
            raise AgentError(
                "DRIVE_INCOMPLETE",
                f"Drove {res['traveled_m']} of {dist:.2f} m before {reason}.",
                hint="Something may be blocking the robot. `nebi look`, then try another direction.",
                exit_code=S.EXIT_TIMEOUT if reason == "timeout" else S.EXIT_UNAVAILABLE,
                details=res,
            )
        return res

    @command("turn")
    async def turn(self, a: Args) -> dict[str, Any]:
        c = self.client()
        warnings: list[str] = a["_warnings"]
        require_mobile(c, bool(a.get("force")), warnings)
        around, degrees = a["direction"] == "around", a.get("degrees")
        direction: Literal["left", "right"] = "right" if a["direction"] == "right" else "left"
        deg = 180.0 if around else abs(float(90.0 if degrees is None else degrees))
        if not 0 < deg <= MAX_TURN_DEG:
            raise bad_arg(f"An angle is more than 0 and at most {MAX_TURN_DEG:.0f} degrees.")
        async with self.motion.lock:
            epoch = self.motion.new_epoch()
            turned = await c.motion.turn(
                deg,
                direction=direction,
                speed=float(a.get("speed") or 0.5),
                force=True,  # `require_mobile` has checked the posture
                keep_going=lambda: self.motion.is_current(epoch),
            )
        await asyncio.sleep(0.25)
        reason = turned["stopped_reason"]
        return {
            **turned,
            "stopped_reason": "reached" if reason == "done" else reason,
            "method": "open_loop_timed",
            "summary": f"turned {direction} ~{turned['estimated_deg']:.0f}° of {deg:.0f}°"
            + ("" if reason == "done" else f" ({reason})"),
        }

    @command("move")
    async def move(self, a: Args) -> dict[str, Any]:
        c = self.client()
        warnings: list[str] = a["_warnings"]
        axes = {
            "ly": float(a.get("forward") or 0.0),
            "lx": float(a.get("strafe") or 0.0),
            "rx": float(a.get("yaw") or 0.0),
            "ry": float(a.get("pitch") or 0.0),
        }
        for v in axes.values():
            if not -1.0 <= v <= 1.0:
                raise bad_arg(f"Axis values must be within -1..1 (got {v}).")
        if any(axes[k] for k in ("ly", "lx", "rx")):
            require_mobile(c, bool(a.get("force")), warnings)
        cap: SpeedCap | None = a.get("_speed_cap")
        if cap:
            capped = [k for k in ("ly", "lx") if abs(axes[k]) > cap.limit]
            for k in capped:
                axes[k] = math.copysign(cap.limit, axes[k])
            if capped:
                names = {"ly": "forward", "lx": "strafe"}
                warnings.append(f"{cap.reason}: {'/'.join(names[k] for k in capped)} speed capped to {cap.limit}.")
        hold = min(float(a.get("for") or 1.0), MAX_MOVE_S)
        async with self.motion.lock:
            epoch = self.motion.new_epoch()
            reason, elapsed = await self.motion.hold_axes(c, axes, epoch=epoch, until=done_after(hold), max_s=hold + 0.5)
        return {"axes": axes, "held_s": round(elapsed, 2), "stopped_reason": reason,
                "summary": f"held sticks {', '.join(f'{k}={v:g}' for k, v in axes.items() if v) or 'neutral'} for {elapsed:.1f}s ({reason})"}

    @command("tilt")
    async def tilt(self, a: Args) -> dict[str, Any]:
        c = self.client()
        direction = a["direction"]
        if direction == "center":
            # Push toward neutral in whichever direction the gimbal currently leans.
            g = c.telemetry.gimbal_pitch_deg
            if abs(g) < 2:
                return {"gimbal_deg": g, "already_centered": True, "summary": "camera already centred"}
            axes = {"ry": -GIMBAL_STICK if g > 0 else GIMBAL_STICK}
            hold = min(2.0, abs(g) / 30.0)
        else:
            axes = {"ry": GIMBAL_STICK if direction == "up" else -GIMBAL_STICK}
            hold = min(3.0, float(a.get("for") or 0.5))
        async with self.motion.lock:
            epoch = self.motion.new_epoch()
            await self.motion.hold_axes(c, axes, epoch=epoch, until=done_after(hold), max_s=hold + 0.5)
        await asyncio.sleep(0.2)
        g = c.telemetry.gimbal_pitch_deg
        return {"gimbal_deg": g, "summary": f"tilted camera {direction} (gimbal {g:.0f}°)"}

    @command("height")
    async def height(self, a: Args) -> dict[str, Any]:
        c = self.client()
        v = float(a["value"])
        if not 0.0 <= v <= 1.0:
            raise bad_arg("Height must be within 0..1.")
        c.motion.set_axes(height=v)
        await asyncio.sleep(0.6)
        return {"height": v, "height_cm": c.telemetry.height_cm, "summary": f"body height set to {v:g} (~{c.telemetry.height_cm} cm)"}

    @command("gear")
    async def gear(self, a: Args) -> dict[str, Any]:
        c = self.client()
        # `set_speed_gear` raises SPEED_GEAR_UNSUPPORTED for soft and sport, and sends nothing: Mondo's reference names the two
        # bits `nav_flag`, and nobody has checked Soft's 0 and Sport's 2 on an LZ100 (https://github.com/mmaudet/nebi/issues/10,
        # refused in https://github.com/mmaudet/nebi/issues/122).
        await c.motion.set_speed_gear(GEAR_BY_NAME[a["gear"]])
        return {"gear": a["gear"]}

    # ------------------------------------------------------------------ stunts

    @command("jump")
    async def jump(self, a: Args) -> dict[str, Any]:
        c = self.client()
        require_mobile(c, bool(a.get("force")), a["_warnings"])
        async with self.motion.lock:
            self.motion.new_epoch()
            await c.motion.jump()
            await asyncio.sleep(1.0)
        return {"jumped": True, "summary": "jumped"}

    @command("flip")
    async def flip(self, a: Args) -> dict[str, Any]:
        c = self.client()
        if not a.get("force"):
            raise AgentError(
                "CONFIRM_REQUIRED",
                "Flips are risky (needs ~1.5 m clear flat space, may damage robot or surroundings).",
                hint="Check surroundings with `nebi look`, then re-run with --force if it is really intended.",
                exit_code=S.EXIT_SAFETY,
            )
        require_mobile(c, False, a["_warnings"])  # --force confirms the flip, it does not skip the posture check
        d = FLIPS[a.get("direction") or "back"]
        async with self.motion.lock:
            self.motion.new_epoch()
            await c.motion.flip(d)
            await asyncio.sleep(2.0)
        return {"flip": d.name.lower(), "summary": f"did a {d.name.lower().replace('_', ' ')}"}

    # ------------------------------------------------------------------ dock and modes

    # `dock` and `undock` always raise DOCK_UNSUPPORTED (https://github.com/mmaudet/nebi/issues/122): the library refuses before
    # it sends a mission request. They come first, before the turn's epoch and the neutral stick, so that nothing is sent to the
    # robot, and their entries of the command table say no `motion_kind`: the refusal is the answer, also while the robot is
    # carried or paused. A later change that sends the request again has to give the entries their `moves_robot` and
    # `motion_kind="body"` back, and to move the calls below behind the epoch and the neutral stick.

    @command("dock")
    async def dock(self, a: Args) -> dict[str, Any]:
        await self.client().motion.return_to_dock()

    @command("undock")
    async def undock(self, a: Args) -> dict[str, Any]:
        await self.client().motion.undock()

    @command("mode")
    async def mode(self, a: Args) -> dict[str, Any]:
        c = self.client()
        mode = a["mode"]
        if mode == "calibrate" and not a.get("force"):
            raise AgentError(
                "CONFIRM_REQUIRED",
                "The self-calibration has to be confirmed, so it was not started.",
                hint="Re-run with --force only if a calibration is really intended.",
                exit_code=S.EXIT_SAFETY,
            )
        self.motion.new_epoch()
        neutral(c)
        fn = {
            "manual": c.motion.start_manual_camera_mode,
            "companion": c.motion.start_companion_mode,
            "ego": c.motion.start_ego_mode,
            "calibrate": c.motion.start_self_calibration,
        }[mode]
        r = await fn()
        if mode == "ego":  # the firmware only switches while standing still: report what actually happened
            a["_warnings"].extend(r.pop("warnings", []))
            if r.get("entered") is False:
                a["_warnings"].append(r.get("hint", "The robot did not enter ego mode."))
        return {"mode": mode, **r}

    # ------------------------------------------------------------------ track / follow

    @command("track")
    async def track(self, a: Args) -> dict[str, Any]:
        c = self.client()
        raw = str(a["target"]).strip()
        if "," in raw:
            x, y = parse_xy(raw, what="Point", unit_range=True)
            r = await c.tracking.lock_point(x, y)
            a["_warnings"].append(self.manager.watchdog.lifetime_note())
            return {"locked_point": [x, y], **r, "summary": f"tracking the point {x:g},{y:g}"}
        try:
            tid = int(raw)
        except ValueError:
            raise bad_arg(f"Target must be an id or x,y (got {raw!r}).", hint="`nebi targets` lists ids.") from None
        r = await c.tracking.lock_target(tid)  # TARGET_NOT_IN_VIEW when the telemetry does not hold it, or holds it as lost
        a["_warnings"].append(self.manager.watchdog.lifetime_note())
        return {"locked_target": tid, **r, "summary": f"tracking target #{tid}"}

    @command("follow")
    async def follow(self, a: Args) -> dict[str, Any]:
        c = self.client()
        t = c.telemetry
        style = a["style"]  # required; `nebi unfollow` puts the camera back to Manual
        if style != "spotlight":  # trail, parallel, lead, orbit: Follow is not offered yet
            raise NebiFollowUnavailableError(
                hint="Use `nebi follow spotlight --for 30s`: the camera keeps the target in frame, and the robot does not follow it "
                "by itself."
            )
        for_s = a.get("for")
        if a.get("detach"):
            if for_s is not None:
                raise bad_arg("A detached follow has no end of its own: `for` and `detach` exclude each other.")
        elif for_s is None:
            raise bad_arg(
                "This follow needs a duration: nobody can interrupt it here, and nothing would keep it alive after the reply.",
                hint='Add `--for 30s` ("for": 30 through the agent API), or `--detach` while a cockpit page is open.',
            )
        elif not 0 < for_s <= MAX_FOLLOW_S:
            raise bad_arg(f"A follow of more than 0 and at most {MAX_FOLLOW_S:.0f} s is possible here.")
        caller_gone = a.get("_caller_gone")
        self._follow_ends += 1  # it takes the place of the follow that runs or starts, whose end must not end this one
        follow_id, estops = self._follow_ends, self._estops
        asked_before, asked_here = self.manager.watchdog.arm_requests, 0

        async def cancelled() -> bool:
            """By a release, a stop, an E-STOP or another follow, or by a caller that hung up."""
            gone = caller_gone is not None and await caller_gone()
            return gone or (self._follow_ends, self._estops) != (follow_id, estops)

        def taken_over() -> bool:
            """Somebody selected a target or asked for Spotlight since this follow began: what the robot holds is theirs."""
            return self.manager.watchdog.arm_requests > asked_before + asked_here

        if not c.tracking.has_target:
            # An entry that the robot reports as lost is not somebody to follow: `lock_target` would refuse it.
            in_view = [tg for tg in t.targets if not tg.is_lost]
            people = sorted(
                (tg for tg in in_view if tg.label == "person"),
                key=lambda tg: (tg.distance_m or 99.0, -target_confidence(tg)),
            ) or sorted(in_view, key=lambda tg: tg.distance_m or 99.0)
            if not people:
                raise AgentError(
                    "NO_TARGET",
                    "Nothing is locked and no person/pet is visible to follow.",
                    hint="`nebi look --annotate` to see the scene, turn toward someone, then `nebi track <id>`.",
                )
            await c.tracking.lock_target(people[0].target_id)
            asked_here += 1
            a["_warnings"].append(f"Auto-locked nearest target #{people[0].target_id} ({people[0].label}).")
        if not c.tracking.is_tracking:
            # Spotlight needs a target that is being tracked, and the robot starts tracking a moment after the selection
            tracked = await self._wait_for_start(lambda: c.tracking.is_tracking, TRACKING_START_WAIT_S, cancelled)
            if not tracked:
                was_cancelled = await cancelled()
                await self._give_up(c, follow_id, to_manual=False, taken_over=taken_over())
                if was_cancelled:
                    raise _follow_cancelled()
                raise AgentError(
                    "TRACKING_NOT_STARTED",
                    f"The robot did not start tracking the selected target within {TRACKING_START_WAIT_S:g} s.",
                    hint="Lock the person yourself with `nebi track <id>` (`nebi targets` lists ids), then follow again.",
                )
        locked = t.locked_target_id
        if a.get("distance"):
            a["_warnings"].append("--distance does not apply to Spotlight, which does not move the robot by itself.")
        result = {"following": locked, "style": style, **await c.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT)}
        asked_here += 1
        # `_follow_goes_on` looks at it too
        await self._wait_for_start(lambda: _in_spotlight(t), SHOWN_WITHIN_S, cancelled)
        if await cancelled():
            to_manual = not self.manager.watchdog.left_for_another_mode(c)
            await self._give_up(c, follow_id, to_manual=to_manual, taken_over=taken_over())
            raise _follow_cancelled()
        if for_s is None:
            return {**result, "follow_id": follow_id, "lasts": self.manager.watchdog.lifetime_note(), "stop_with": "nebi unfollow",
                    "summary": f"keeping target #{locked} in frame ({style}); stop with `nebi unfollow`"}
        reason, held_s = await self._hold_follow(follow_id, for_s, caller_gone)
        return {**result, "held_s": round(held_s, 1), "stopped_reason": reason,
                "summary": f"kept target #{locked} in frame ({style}) for {held_s:.0f} s, until: {reason}"}

    async def _wait_for_start(
        self, shown: Callable[[], bool], timeout: float, cancelled: Callable[[], Awaitable[bool]]
    ) -> bool:
        """`wait_until` that keeps the watchdog quiet, which would take a slow start for a follow that nobody controls. False at
        once when the follow is cancelled."""
        deadline = time.monotonic() + timeout
        while not await cancelled():
            self.manager.watchdog.alive()
            if (done := shown()) or time.monotonic() >= deadline:
                return done
            await asyncio.sleep(START_TICK_S)
        return False

    async def _give_up(self, c: AsyncNebiClient, follow_id: int, *, to_manual: bool, taken_over: bool) -> None:
        """Release what a follow that is still starting has asked for. Nothing when somebody else ended it, who released it, nor
        when somebody asked for a target or Spotlight since it began: what the robot holds is theirs, and the watchdog releases
        it when nobody keeps it alive."""
        if self._follow_ends == follow_id and not taken_over:
            self._end_follows()
            await self._release(c, to_manual=to_manual)

    async def _hold_follow(
        self, follow_id: int, for_s: float, caller_gone: Callable[[], Awaitable[bool]] | None
    ) -> tuple[str, float]:
        """Keep the follow alive for `for_s`, or until its caller hangs up. Returns (stopped_reason, seconds held)."""
        started, reason = time.monotonic(), "duration"
        while (held_s := time.monotonic() - started) < for_s:
            if not self._follow_goes_on(follow_id):
                reason = "released"
                break
            if caller_gone is not None and await caller_gone():
                reason = "interrupted"
                break
            self.manager.watchdog.alive()
            await asyncio.sleep(min(FOLLOW_TICK_S, for_s - held_s))
        await self._end_follow(follow_id)
        return reason, held_s

    def _follow_goes_on(self, follow_id: int) -> bool:
        """Not once the target was lost or released, nor once somebody put the robot in another mode. While the robot's link is
        down nobody knows, so it does."""
        c = self.connected_client()
        return (
            self._follow_ends == follow_id
            and self.manager.watchdog.status()["armed"]
            and (c is None or _in_spotlight(c.telemetry))
        )

    @command("follow_heartbeat")
    async def follow_heartbeat(self, a: Args) -> dict[str, Any]:
        """Not in the command table: `nebi follow` sends it from its own process, so that the follow ends with that process."""
        goes_on = self._follow_goes_on(a["follow_id"])
        if goes_on:
            self.manager.watchdog.alive()
        return {"goes_on": goes_on}

    @command("follow_end")
    async def follow_end(self, a: Args) -> dict[str, Any]:
        """Not in the command table: `nebi follow` sends it when it ends, without an id when it was still starting."""
        await self._end_follow(a.get("follow_id", self._follow_ends))
        return {"following": None}

    async def _end_follow(self, follow_id: int) -> None:
        """Release what the follow still holds, and nothing else: whoever drives the robot goes on, and a robot that somebody
        put in another mode stays there. Nothing when somebody else ended it: what the robot holds now is not its own."""
        if self._follow_ends != follow_id:
            return
        self._end_follows()
        c = self.client()
        if self.manager.watchdog.status()["armed"]:
            await self._release(c, to_manual=not self.manager.watchdog.left_for_another_mode(c))

    @command("unfollow")
    async def unfollow(self, a: Args) -> dict[str, Any]:
        self._end_follows()  # also when the robot is out of reach: the watchdog acts when its link is back
        c = self.client()
        self.motion.new_epoch()
        neutral(c)  # first: whatever comes next, the sticks end centred
        return {"following": None, **await self._release(c, to_manual=True), "summary": "stopped following; manual mode"}

    async def _release(self, c: AsyncNebiClient, *, to_manual: bool) -> dict[str, Any]:
        """Both requests leave before the robot answers either, so they never undo what is started in the meantime. Manual comes
        first: the order that was checked on a real LZ100 (https://github.com/mmaudet/nebi/issues/10)."""

        async def manual() -> dict[str, Any]:
            return await c.motion.start_manual_camera_mode() if to_manual else {}  # raises when the robot does not enter Manual

        async def unlock() -> None:
            try:
                await c.tracking.unlock_target()
            except NebiError:  # nothing locked: Manual is what matters
                logger.debug("unlock_target failed", exc_info=True)

        result, _ = await asyncio.gather(manual(), unlock())
        t = c.telemetry  # the reply's `state` comes from it: let it show the release
        await wait_until(
            lambda: not t.tracking_active and (not to_manual or t.sub_mode == int(CameraSubMode.MANUAL)), SHOWN_WITHIN_S
        )
        return result
