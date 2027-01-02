"""Locomotion, 50 Hz virtual joystick, posture, stunts and scheduler missions."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, NoReturn

from nebi.domains import _mission
from nebi.domains._base import DomainController
from nebi.domains._mission import dock_refusal, refuse_dock_request, request_mission, require_applied
from nebi.domains._pause import PauseSwitch
from nebi.domains.system import param_values
from nebi.exceptions import NebiError, NebiRobotPausedError
from nebi.latch import PostureAnswer, latch_for_posture, load_latch, save_latch
from nebi.types import (
    CameraSubMode,
    JoystickState,
    MissionId,
    PetSubMode,
    PostureCmd,
    RobotPostureState,
    RobotTelemetrySnapshot,
    SpeedGear,
    StuntDirection,
)

if TYPE_CHECKING:
    from nebi.transport.ucp import UcpEndpointSession
    from nebi.transport.zenoh_ucp import ZenohTopicBus

# Stick axes (lx, ly, rx, ry) are velocity-like commands: if nobody refreshes them with `set_axes` within this
# window they return to neutral, so a crashed/hung controller cannot leave the robot driving. Anything that
# holds a stick must keep calling set_axes at >= ~5 Hz (the cockpit, agent `_hold_axes` and nebi drive do).
logger = logging.getLogger(__name__)

AXIS_TTL_S = 0.5
STICK_EPS = 1e-3  # a stick this close to the centre counts as centred
# `stand()` only trusts a posture report this recent (otherwise the latch logic could fold a standing robot).
POSTURE_FRESH_S = 1.5

EGO_MODE_NEEDS_STANDING = "EGO_MODE_NEEDS_STANDING"
TURN_NEEDS_STANDING = "TURN_NEEDS_STANDING"
# A standing robot swings: an LZ100 at rest reports up to 0.20 m/s either way, and the signed mean over a second stays below 0.09
# (https://github.com/mmaudet/nebi/issues/10). So pet mode looks at that mean.
EGO_MOVING_MPS = 0.10
EGO_SPEED_WINDOW_S = 1.0

# What the robot does at full stick in the standard gear, unless its parameters say otherwise (see `kinematics()`).
DEFAULT_MAX_SPEED_MPS = 2.0  # md_function.max_speed
DEFAULT_MAX_YAW_DPS = 90.0  # md_function.max_yaw_rate
KINEMATICS_TIMEOUT_S = 2.5
GEAR_SCALE = {SpeedGear.DEFAULT: 1.0, SpeedGear.SOFT: 0.55, SpeedGear.STANDARD: 1.0, SpeedGear.SPORT: 1.45}

# Why `set_speed_gear` refuses Soft and Sport. The reason is written once: it is the message of the error, and the cockpit's
# routes, the command table and the page give it or a part of it. nebi puts its gear on bits 56 and 57 of `/cmd/rc/joystick`,
# which Mondo's reference names `nav_flag` (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`). Nobody has
# checked on an LZ100 what Soft's 0 or Sport's 2 does there: the checks on a robot are recorded on
# https://github.com/mmaudet/nebi/issues/10, and this refusal is https://github.com/mmaudet/nebi/issues/122.
SPEED_GEAR_REFUSAL_REASON = (
    "nebi puts its speed gear on bits 56 and 57 of the joystick word: Soft would send 0 there and Sport 2. Mondo's reference "
    "names those two bits nav_flag and puts the speed gear on bits 54 and 55, so the robot may read a 0 or a 2 as a navigation "
    "setting and not as a gear, and nobody has checked on an LZ100 what it does with either. nebi keeps to Standard, which it "
    "sends as 1."
)
# Why a dock and an undock are refused (the Pet mission with sub-mode 1 or 2) is written in `_mission.py`, where they are
# refused, and stays importable from here like the reason of the gear.
DOCK_REFUSAL_REASON = _mission.DOCK_REFUSAL_REASON
# The gears that `set_speed_gear` refuses. Default is sent as Standard (`SpeedGearWire.TO_WIRE`), so it stays.
REFUSED_GEARS = frozenset({SpeedGear.SOFT, SpeedGear.SPORT})

MAX_TURN_DEG = 720.0
TURN_TICK_S = 0.04  # the stick of a timed turn is set again this often, well inside AXIS_TTL_S
TURN_RAMP_S = 0.1  # added to its duration: the robot does not turn at full rate at once
_SCHEDULER_STATUS_TOPIC = "/status/scheduler/status"
_ROBOT_STATUS_TOPIC = "/status/robot/status"

# What `emergency_stop()` and `resume()` answer while the robot is out of reach.
STOP_WAITS: dict[str, Any] = {
    "seq": 0,
    "is_paused": None,
    "hint": "The robot is out of reach: it may not have got the stop, and may still move, so keep clear of it. The stop goes out "
    "as soon as it is connected again. Resume takes it back.",
}
STOP_TAKEN_BACK: dict[str, Any] = {
    "seq": 0,
    "is_paused": None,
    "hint": "No stop waits any more for the robot that is out of reach. If an earlier one still pauses it once it is connected "
    "again, Resume releases it.",
}


@dataclass
class _Turn:
    """A timed turn under way."""

    ended: str | None = None  # why, once it has ended


class SentStunt(NamedTuple):
    """A jump or a flip that `MotionController` sent, for whoever has to tell it from a robot that is lifted or tipped."""

    kind: Literal["jump", "flip"]
    at: float  # `time.monotonic()` just before its first frame was sent: the robot has not begun it before


class MotionController(DomainController):
    """High-level async controller for Nebi locomotion, stunts and missions."""

    def __init__(
        self,
        bus: ZenohTopicBus,
        get_ucp_session: Callable[[], UcpEndpointSession | None] | None = None,
        get_telemetry: Callable[[], RobotTelemetrySnapshot] | None = None,
        get_parameters: Callable[[list[str]], Awaitable[dict[str, Any]]] | None = None,
    ) -> None:
        super().__init__(bus, stop_holds=lambda: self.may_be_paused)
        self._get_ucp = get_ucp_session
        self._get_telemetry = get_telemetry
        self._get_parameters = get_parameters
        self._kinematics: tuple[float, float] | None = None
        self._turn: _Turn | None = None  # the timed turn that holds the yaw stick, if any
        self.joystick = JoystickState()
        self._stream_task: asyncio.Task[None] | None = None
        self._pulse_ticks: int = 0
        self._pulse_override: JoystickState | None = None
        self._last_stunt: SentStunt | None = None
        self._pulse_lock: asyncio.Lock = asyncio.Lock()
        self._tx_seq: int = 0
        # `bit 59` (`stand_up_fold`) is a LATCHED switch, not a pushbutton (verified on an LZ110, V26.10.28.04):
        #   - the first received frame latches the baseline (no action)
        #   - `0 -> 1` edge  => chassis disabled => Fold (Braking -> SoftLand -> Folding -> Done/locked Disabled)
        #   - `1 -> 0` edge  => chassis enabled  => Stand Up (cancels a fold in progress: "arrest fold cleared")
        # So Fold = raise bit 59 and KEEP it raised; Stand = drop it (or pulse 0->1->0 when it is already 0,
        # which is a no-op disable followed by enable on a folded robot). Every outgoing frame must carry the
        # latched value, otherwise an unrelated frame with bit 59 = 0 stands the robot back up.
        self._baseline_sent: bool = False
        self._pause = PauseSwitch()  # bit 58 (`estop`)
        self.on_stop_waits: Callable[[], None] | None = None  # set by the client: a stop was asked, the robot is out of reach
        self._speeds: deque[tuple[float, float]] = deque()  # (when, m/s): the robot's reports of the last EGO_SPEED_WINDOW_S
        self._subscribe(bus)
        # The robot remembers the last bit-59 value it received ACROSS client sessions, so a fresh
        # session must not start from 0 blindly: resetting the latch to 0 while the robot was folded with
        # bit 59 = 1 made it stand up on reconnect (observed 2026-11-16). Persist + reconcile instead.
        self.latch_key: str | None = None      # set by the client: robot host (None = simulator/loopback)
        self.joystick.stand_up_fold = False
        self._latch_reconciled = False
        self._axes_ts = 0.0  # monotonic time sticks were last set by a caller

    def rebind(self, bus: ZenohTopicBus) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        super().rebind(bus)
        self._subscribe(bus)

    def _subscribe(self, bus: ZenohTopicBus) -> None:
        self._unsubscribe = (
            bus.subscribe_topic(_SCHEDULER_STATUS_TOPIC, self._on_scheduler_status),
            bus.subscribe_topic(_ROBOT_STATUS_TOPIC, self._on_robot_status),
        )

    def _on_robot_status(self, _topic: str, msg: Any, _seq: int) -> None:
        now = time.monotonic()
        self._speeds.append((now, msg.data.velocity / 100.0))
        while now - self._speeds[0][0] > EGO_SPEED_WINDOW_S:
            self._speeds.popleft()

    def _on_scheduler_status(self, _topic: str, msg: Any, _seq: int) -> None:
        if msg.data.HasField("is_paused"):
            self._pause.report(bool(msg.data.is_paused))
            if self.may_be_paused:
                self._end_turn("emergency_stop")

    def session_ended(self) -> None:
        """No robot takes the frames, until `reset_session_state()`."""
        self._pause.session_ended()

    def reset_session_state(self, answer: PostureAnswer | None = None) -> None:
        """Reset per-session state when establishing a new UCP session (keeps bits 58 and 59, height, gear).

        Bit 59 of the joystick state starts from the answer of the person who connected, when the session has one (it is the value
        that its first heartbeat carried, whether or not the robot has a key in the store), and from the store otherwise."""
        self._pause.new_session()
        self._end_turn("link_lost")
        self._kinematics = None
        self._baseline_sent = False
        self._pulse_ticks = 0
        self._pulse_override = None
        self._last_stunt = None
        self.joystick.lx = self.joystick.ly = self.joystick.rx = self.joystick.ry = 0.0  # never resume old motion
        self.joystick.posture = PostureCmd.HOLD
        self.joystick.stand_up_fold = load_latch(self.latch_key) if answer is None else answer.stand_up_fold
        self._latch_reconciled = False

    def neutral(self) -> int:
        """Centre all sticks (lx, ly, rx, ry, roll). Updates the latched state even while disconnected, so nothing
        resumes after a reconnect; sends immediately when a link is up. Also ends a timed turn."""
        self._centre()
        try:
            return self.send_joystick_once()
        except Exception:  # offline / bus closed: the latched state is what matters
            return 0

    def neutral_at_session_end(self) -> int:
        """`neutral()` for the end of a session (`close()`, a lost link, a hand-off to another link): the sticks are centred in
        every case, and the closing neutral frame goes out only if this session sent a frame. That is nebi's reasoning, and
        nobody checked it on a robot: the closing frame ends what this layer started, and a session that sent no frame of this
        layer started nothing with it, so a session that only listens (`nebi tools status`, `nebi tools tap`) ends without any,
        as it began. What the robot does with a session that sends no frame is not checked either
        (https://github.com/mmaudet/nebi/issues/10). Returns the frame's sequence number, 0 when none went out.

        The transport's own heartbeats are not frames of this layer: they carry the hold word until the link is closed
        (`UcpEndpointSession.send_heartbeat_probe`), with the stand or fold value that nebi last sent to this robot."""
        if self._baseline_sent:
            return self.neutral()
        self._centre()
        return 0

    def _centre(self) -> None:
        """End a timed turn and centre every axis, which sends nothing."""
        self._end_turn("stopped" if self._link_is_up() else "link_lost")
        self._zero_axes()

    def _zero_axes(self) -> None:
        """Centre every motion axis (both sticks and body roll)."""
        j = self.joystick
        j.lx = j.ly = j.rx = j.ry = j.roll = 0.0

    def _expire_axes(self) -> None:
        j = self.joystick
        if (j.lx or j.ly or j.rx or j.ry) and time.monotonic() - self._axes_ts > AXIS_TTL_S:
            j.lx = j.ly = j.rx = j.ry = 0.0

    def _reconcile_latch(self) -> None:
        """Once per session, on the first FRESH posture report, align the latch with the real posture
        (1 if folded, else 0). Any edge this causes points toward the state the robot is already in."""
        if self._latch_reconciled or self._get_telemetry is None:
            return
        tel = self._get_telemetry()
        ts = getattr(tel, "robot_state_ts", 0.0)
        if not ts or time.monotonic() - ts > 1.0:
            return
        want = latch_for_posture(tel.robot_state)  # None: a posture that says nothing about the latch
        if want is not None:
            self.joystick.stand_up_fold = want
            save_latch(self.latch_key, want)
            self._latch_reconciled = True

    @property
    def state(self) -> JoystickState:
        return self.joystick

    def send_joystick_once(self, state: JoystickState | None = None) -> int:
        if not self._latch_reconciled:
            self._reconcile_latch()
        self._expire_axes()
        st = state if state is not None else self.joystick
        # Latched/edge bits always come from the controller, never from a caller-built state: a custom state
        # with stand_up_fold=0 on a folded robot is a 1 -> 0 edge = stand up.
        st.stand_up_fold = self.joystick.stand_up_fold
        st.turn_around = st.turn_around and st.jump_trigger  # the bit only makes a jump a long one
        ucp = self._get_ucp() if self._get_ucp is not None else None
        if ucp is None and not self._bus.is_open:
            return 0
        # The robot never acts on the first frame of a session: a change of the bit waits for the second one.
        st.estop = self._pause.next_bit() if self._baseline_sent else self._pause.bit
        self._baseline_sent = True
        if ucp is not None:
            self._tx_seq = (self._tx_seq + 1) & 0xFFFFFFFF
            ucp.send_joystick_word(st.pack_wire())
            return self._tx_seq
        return self._bus.publish("/cmd/rc/joystick", joystick=st.pack_wire())

    def set_axes(
        self,
        *,
        lx: float | None = None,
        ly: float | None = None,
        rx: float | None = None,
        ry: float | None = None,
        roll: float | None = None,
        height: float | None = None,
        roll_mode: bool | None = None,
        gamepad_source: bool | None = None,
    ) -> int:
        """Set the axes that are given, and send. A stick that is pushed ends a timed turn: whoever holds it takes over.

        While an emergency stop holds, a stick that is not centred, or another height, is refused with `ROBOT_PAUSED`, and
        nothing changes or goes out. A value that is not a number is not centred, and is another height: one that is NaN packs
        as 0.0, a crouch. Centred sticks are not refused, so that whoever holds a stick can let go."""
        if not all(abs(v) <= STICK_EPS for v in (lx, ly, rx, ry, roll) if v is not None) or (
            height is not None and not abs(height - self.joystick.height) <= STICK_EPS
        ):
            self._refuse_while_paused("move")
        if self._turn is not None:
            if any(abs(v) > STICK_EPS for v in (lx, ly, rx, ry) if v is not None):
                self._end_turn("taken_over")
            else:
                lx = ly = rx = ry = None  # centred sticks leave the turn alone
        if roll_mode is not None:
            self.joystick.roll_mode = roll_mode
        if any(v is not None for v in (lx, ly, rx, ry)):
            self._axes_ts = time.monotonic()
        if lx is not None:
            if self.joystick.roll_mode and roll is None:
                self.joystick.lx = 0.0
                self.joystick.roll = lx
            else:
                self.joystick.lx = lx
        if ly is not None:
            self.joystick.ly = ly
        if rx is not None:
            self.joystick.rx = rx
        if ry is not None:
            self.joystick.ry = ry
        if roll is not None:
            self.joystick.roll = roll
        if height is not None:
            self.joystick.height = height
        if gamepad_source is not None:
            self.joystick.gamepad_source = gamepad_source
        return self.send_joystick_once()

    async def start_joystick_stream(self, hz: float = 50.0) -> None:
        """Continuously publish `/cmd/rc/joystick` at `hz` (matches the official app's 20 ms timer)."""
        if self._stream_task is not None and not self._stream_task.done():
            return
        period = 1.0 / max(5.0, min(hz, 100.0))

        async def _loop() -> None:
            last_err = ""
            try:
                while True:
                    try:
                        ucp = self._get_ucp() if self._get_ucp is not None else None
                        if ucp is not None or self._bus.is_open:
                            if self._pulse_ticks > 0 and self._pulse_override is not None:
                                self.send_joystick_once(self._pulse_override)
                                self._pulse_ticks -= 1
                                if self._pulse_ticks <= 0:
                                    self._pulse_override = None
                            else:
                                self.send_joystick_once(self.joystick)
                        last_err = ""
                    except Exception as exc:  # a send failure must not silently kill the stream for good
                        if repr(exc) != last_err:  # log once per distinct error, not 50x per second
                            logger.warning("joystick stream send failed (continuing): %r", exc)
                            last_err = repr(exc)
                    await asyncio.sleep(period)
            except asyncio.CancelledError:
                pass

        self._stream_task = asyncio.create_task(_loop())

    async def stop_joystick_stream(self) -> None:
        if self._stream_task is not None:
            self._stream_task.cancel()
            try:
                await self._stream_task
            except asyncio.CancelledError:
                pass
            self._stream_task = None

    def _trigger_pulse(self, *, ticks: int = 5, **overrides: Any) -> int:
        self._end_turn("stopped")  # before its stick is copied
        st = JoystickState(
            lx=self.joystick.lx,
            ly=self.joystick.ly,
            rx=self.joystick.rx,
            ry=self.joystick.ry,
            roll=self.joystick.roll,
            height=self.joystick.height,
            speed_gear=self.joystick.speed_gear,
            estop=self._pause.bit,
            stand_up_fold=self.joystick.stand_up_fold,
            posture=self.joystick.posture,
            roll_mode=self.joystick.roll_mode,
            gamepad_source=self.joystick.gamepad_source,
        )
        for k, v in overrides.items():
            setattr(st, k, v)
        self._pulse_override = st
        self._pulse_ticks = max(1, int(ticks))
        return self.send_joystick_once(st)

    async def _ensure_baseline_sent(self) -> None:
        """Ensure the robot has latched an initial joystick baseline (its first frame is never acted on)."""
        if not self._baseline_sent:
            self.send_joystick_once(self.joystick)
            await asyncio.sleep(0.025)
            self.send_joystick_once(self.joystick)
            await asyncio.sleep(0.025)

    async def _set_stand_fold_bit(self, value: bool, posture: PostureCmd, frames: int = 6, *, refused: str) -> int:
        """Latch `bit 59` to `value` (and the posture hint) and push a few frames immediately.

        An emergency stop that holds refuses it (`refused` says what was asked), looked at once the lock is ours: a stop that was
        asked while this waited for the lock, or between the two steps of `stand()`, must not be followed by the edge."""
        async with self._pulse_lock:
            self._refuse_while_paused(refused)
            self._pulse_override = None
            self._pulse_ticks = 0
            self.joystick.stand_up_fold = value
            self.joystick.posture = posture
            save_latch(self.latch_key, value)
            self._latch_reconciled = True
            seq = 0
            for _ in range(frames):
                seq = self.send_joystick_once(self.joystick)
                await asyncio.sleep(0.020)
            return seq

    def _posture_fresh(self, tel: RobotTelemetrySnapshot) -> bool:
        ts = getattr(tel, "robot_state_ts", 0.0)
        return bool(ts) and time.monotonic() - ts <= POSTURE_FRESH_S

    async def stand(self, *, force: bool = False) -> int:
        """Stand up: drop the latched `bit 59` (1 -> 0 edge = chassis enable). Refused with `ROBOT_PAUSED` while an emergency stop
        holds: on a real LZ100 it stood a paused robot up and ended the pause (https://github.com/mmaudet/nebi/issues/93,
        recorded in https://github.com/mmaudet/nebi/issues/10#issuecomment-7937426329).

        The stop is looked at again before each step, so a stop that is asked while it waits, or between the two steps below, is
        not followed by the edge: the bit then stays raised, and a folded robot has nothing to do."""
        self._refuse_while_paused("stand up")
        self._end_turn("stopped")
        if not force and self._get_telemetry is not None:
            tel = self._get_telemetry()
            if not self._posture_fresh(tel) and not self.joystick.stand_up_fold:
                # Latch says "not folded" but we have no current posture: the 0 -> 1 -> 0 pulse below would FOLD a
                # robot that is actually standing. Refuse until a posture report arrives.
                raise NebiError(
                    "POSTURE_UNKNOWN",
                    "No recent posture report from the robot, so standing up is not safe to decide.",
                    stage="connected",
                    recoverable=True,
                    hint="Wait a second for telemetry and retry, or pass force=True if you are sure it is folded.",
                )
            if tel.charging and tel.is_locked:
                raise NebiError(
                    "ROBOT_CHARGING_LOCKED",
                    "Robot locomotion is locked while the USB-C charging cable is plugged in.",
                    stage="connected",
                    recoverable=True,
                    hint="Unplug the USB-C charging cable from Nebi before commanding Stand Up.",
                )
            if tel.robot_state in (
                int(RobotPostureState.MOTOR_RESET),
                int(RobotPostureState.JOINT_POS_CTRL),
                int(RobotPostureState.BALANCING),
            ) and not self.joystick.stand_up_fold and self._posture_fresh(tel):
                return self.send_joystick_once()
        self.joystick.lx = self.joystick.ly = self.joystick.rx = self.joystick.ry = 0.0

        async def _sequence() -> int:
            hint_before_the_first_step: PostureCmd | None = None
            if not self.joystick.stand_up_fold:
                # bit is already 0 (e.g. folded by the remote or at boot): raise it briefly first so the
                # robot sees a 1 -> 0 edge. On a folded robot the rising edge is a no-op.
                hint_before_the_first_step = self.joystick.posture
                await self._set_stand_fold_bit(True, PostureCmd.STAND, frames=5, refused="stand up")
            try:
                return await self._set_stand_fold_bit(False, PostureCmd.HOLD, refused="stand up")
            except NebiRobotPausedError:  # a stop was asked since the first step: the hint that it set must not stay on the wire
                if hint_before_the_first_step is not None:
                    self.joystick.posture = hint_before_the_first_step
                raise

        # Shielded: cancelling between the two steps would persist latch=1 and fold the robot.
        return await asyncio.shield(asyncio.ensure_future(_sequence()))

    async def sit(self, *, force: bool = False) -> int:
        """Fold legs: raise and KEEP `bit 59` (0 -> 1 edge = chassis disable -> fold sequence). Refused with `ROBOT_PAUSED` while
        an emergency stop holds."""
        self._refuse_while_paused("fold")
        self._end_turn("stopped")
        self.joystick.lx = self.joystick.ly = self.joystick.rx = self.joystick.ry = 0.0
        if self.joystick.stand_up_fold and not force:
            return self.send_joystick_once()
        return await self._set_stand_fold_bit(True, PostureCmd.FOLD, refused="fold")

    async def fold(self, *, force: bool = False) -> int:
        return await self.sit(force=force)

    async def emergency_stop(self, *, confirm_timeout: float = 2.0) -> dict[str, Any]:
        """Pause the robot (bit 58, its emergency stop) and centre every axis.

        However often it is called, it never releases the pause: only `resume()` does. The stop is sent at once, then the
        robot gets up to `confirm_timeout` s to report the pause. In the result, `is_paused` is what it reports: True, False,
        or None when it reports nothing. Anything but True comes with a `hint`, since the robot may then still move.

        While the robot is out of reach the stop waits, and goes out when this client has its link back, unless `resume()`
        takes it back first. A robot that comes back without the pause it had is stopped again too."""
        self._pause.stop()  # before any wait, so that nothing loses it: neither a lost link nor a caller that is cancelled
        self._end_turn("emergency_stop")
        self._zero_axes()
        if self._pause.in_session:
            await self._ensure_baseline_sent()
        result = await self._send_pause_bit(True, confirm_timeout)
        if not self._pause.in_session:
            if self.on_stop_waits is not None:
                self.on_stop_waits()
            return dict(STOP_WAITS)
        if result["is_paused"] is not True:
            result["hint"] = (
                "The stop was sent, but the robot does not report the pause: it may still move, so keep clear of it. "
                "Resume takes the stop back."
            )
        return result

    async def resume(self, *, confirm_timeout: float = 2.0) -> dict[str, Any]:
        """Release the pause, whoever set it, or take back an emergency stop that the robot never confirmed.

        Every axis is centred, so that a stick set before does not drive the robot. `is_paused` in the result is what the
        robot reports within `confirm_timeout` s, as in `emergency_stop()`. Anything but False comes with a `hint`.

        While the robot is out of reach, a stop that waits is taken back, but no release waits: a robot that set off when its
        link is back would surprise people. If it comes back paused, resume it then."""
        self._zero_axes()
        self._pause.release()
        result = await self._send_pause_bit(False, confirm_timeout)
        if not self._pause.in_session:
            return dict(STOP_TAKEN_BACK)
        if result["is_paused"] is None:
            result["hint"] = "The release was sent, but the robot does not report whether it is paused."
        elif result["is_paused"]:
            result["hint"] = "The robot still reports the pause. Try again, or release it with what paused it."
        return result

    async def _send_pause_bit(self, paused: bool, confirm_timeout: float) -> dict[str, Any]:
        """Push bit 58 in a few frames at once, then go on until the robot reports `paused`. Out of reach, it gets no frame."""
        if not self._pause.in_session:
            return {"seq": 0, "is_paused": None}
        deadline = time.monotonic() + confirm_timeout
        seq = self._trigger_pulse(lx=0.0, ly=0.0, rx=0.0, ry=0.0, roll=0.0)
        for _ in range(3):
            await asyncio.sleep(0.015)
            seq = self.send_joystick_once(self._pulse_override or self.joystick)
        while self._pause.in_session and self._pause.reported is not paused and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
            seq = self.send_joystick_once(self._pulse_override or self.joystick)
        return {"seq": seq, "is_paused": self._pause.reported}

    @property
    def pause_bit(self) -> bool:
        """Bit 58 as every frame carries it, across sessions too."""
        return self._pause.bit

    @property
    def in_session(self) -> bool:
        """The robot takes the frames: `reset_session_state()` has begun a session, and it has not ended."""
        return self._pause.in_session

    @property
    def may_be_paused(self) -> bool:
        """An emergency stop was asked for and has not ended, or the robot reports that something else has paused it."""
        return self._pause.in_force

    @property
    def stop_asked(self) -> bool:
        """An emergency stop was asked for here, and has not ended. If the robot is out of reach, only this client knows of it."""
        return self._pause.asked

    @property
    def stop_waits(self) -> bool:
        """An emergency stop was asked for here and has not been sent: the robot is out of reach, or its session has just begun."""
        return self._pause.unsent

    @property
    def stop_unconfirmed(self) -> bool:
        """An emergency stop was asked for here, has not ended, and the robot does not report the pause."""
        return self._pause.unconfirmed

    @property
    def last_stunt(self) -> SentStunt | None:
        """The last jump or flip that was sent in this session, whoever asked for it (the cockpit, the gamepad, `nebi`, a script),
        and when; None before the first, and after a new session begins. It says what was sent, and not what the robot did with
        it."""
        return self._last_stunt

    async def jump(self, height: float | None = None, *, long_jump: bool = False) -> int:
        """Trigger a jump (`bit 50` `jump_cmd`, held 10 frames at 50 Hz per official spec).

        Set `long_jump=True` to also assert `bit 62` (`jump_mode`) for a standing long jump (requires speed < 0.1 m/s).
        The firmware jump height is fixed; `height` is accepted for API compatibility and ignored. Refused with `ROBOT_PAUSED`
        while an emergency stop holds. `last_stunt` says that it was sent.
        """
        self._refuse_while_paused("jump")
        at = time.monotonic()
        seq = self._trigger_pulse(ticks=10, jump_trigger=True, turn_around=bool(long_jump))
        self._last_stunt = SentStunt("jump", at)
        return seq

    async def flip(self, direction: StuntDirection | int = StuntDirection.BACK_FLIP) -> int:
        """Trigger 4-way acrobatic flip (`FRONT_FLIP=1`, `BACK_FLIP=2`, `LEFT_FLIP=3`, `RIGHT_FLIP=4`), held 9 frames.

        Refused with `ROBOT_PAUSED` while an emergency stop holds. `last_stunt` says that it was sent."""
        self._refuse_while_paused("flip")
        at = time.monotonic()
        seq = self._trigger_pulse(ticks=9, stunt=StuntDirection(int(direction)), jump_trigger=False, turn_around=False)
        self._last_stunt = SentStunt("flip", at)
        return seq

    async def turn(
        self,
        degrees: float,
        *,
        direction: Literal["left", "right"] = "left",
        speed: float = 0.5,
        force: bool = False,
        keep_going: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """Turn on the spot: hold the yaw stick at `speed` (0.1 to 1) for as long as `degrees` should take, about 15 % off.

        `stopped_reason` in the result is "done", or why the turn ended early: "emergency_stop" (any pause), "stopped"
        (`neutral()`, a posture, a jump, a flip, another mission, or `keep_going`, asked at each tick, that answered False),
        "taken_over" (another caller pushed a stick or started a turn) or "link_lost". The sticks are centred at the end, also
        after a cancellation, but whoever took over keeps theirs. A turn that is asked for while an emergency stop holds is
        refused with `ROBOT_PAUSED`, and a robot that is known not to stand with `TURN_NEEDS_STANDING` (`force=True`: no
        check)."""
        if not 0 < degrees <= MAX_TURN_DEG:
            raise ValueError(f"degrees must be between 0 and {MAX_TURN_DEG:.0f}, not {degrees}")
        self._refuse_while_paused("turn")
        tel = self._get_telemetry() if self._get_telemetry is not None else None
        standing = tel is None or not self._posture_fresh(tel) or tel.robot_state == int(RobotPostureState.BALANCING)
        if not standing and not force:
            raise NebiError(
                TURN_NEEDS_STANDING, "The robot can only turn while it stands.", stage="motion", hint="Make it stand up first."
            )
        speed = min(1.0, max(0.1, speed))

        self._end_turn("taken_over")
        turn = self._turn = _Turn()  # before the first wait, so that a stop ends a turn that has not started to move yet
        j = self.joystick
        j.lx = j.ly = j.rx = j.ry = 0.0  # the turn must not keep alive a stick that somebody stopped holding
        try:
            _, max_yaw_dps = await self.kinematics()
            rate_dps = speed * max_yaw_dps * GEAR_SCALE.get(j.speed_gear, 1.0)
            hold_s = degrees / rate_dps + TURN_RAMP_S
            started = time.monotonic()
            elapsed = 0.0
            while turn.ended is None:
                if not self._link_is_up():
                    turn.ended = "link_lost"
                elif keep_going is not None and not keep_going():
                    turn.ended = "stopped"
                elif elapsed >= hold_s:
                    turn.ended = "done"
                else:
                    j.rx = speed if direction == "right" else -speed
                    self._axes_ts = time.monotonic()
                    self.send_joystick_once()
                    await asyncio.sleep(TURN_TICK_S)
                elapsed = time.monotonic() - started
        finally:
            if self._turn is turn:  # nobody else ended it: there is no stick of another holder to keep
                self._turn = None
                self.neutral()
        turned = degrees if turn.ended == "done" else min(degrees, max(0.0, elapsed - TURN_RAMP_S) * rate_dps)
        return {
            "direction": direction,
            "requested_deg": round(float(degrees), 1),
            "estimated_deg": round(float(turned), 1),
            "stopped_reason": turn.ended,
            "rate_dps": round(rate_dps, 1),
        }

    @property
    def is_turning(self) -> bool:
        """A timed turn is under way."""
        return self._turn is not None

    async def turn_around(self, *, keep_going: Callable[[], bool] | None = None) -> dict[str, Any]:
        """Half a turn to the left: `turn(180)`."""
        return await self.turn(180.0, keep_going=keep_going)

    def _end_turn(self, reason: str) -> None:
        """End the timed turn that is under way, if any, and centre its stick."""
        turn, self._turn = self._turn, None
        if turn is not None:
            turn.ended = reason
            self.joystick.rx = 0.0

    def _link_is_up(self) -> bool:
        return self._bus.is_open and (self._get_ucp is None or self._get_ucp() is not None)

    async def kinematics(self) -> tuple[float, float]:
        """(m/s, degrees/s) at full stick in the standard gear, read from the robot's parameters and kept until they change."""
        if self._kinematics is None:
            speed, yaw = DEFAULT_MAX_SPEED_MPS, DEFAULT_MAX_YAW_DPS
            try:
                if self._get_parameters is not None:
                    keys = ["md_function.max_speed", "md_function.max_yaw_rate"]
                    vals = param_values(await asyncio.wait_for(self._get_parameters(keys), KINEMATICS_TIMEOUT_S))
                    speed = float(vals.get("md_function.max_speed", speed) or speed)
                    yaw = float(vals.get("md_function.max_yaw_rate", yaw) or yaw)
                    if yaw < 10:  # stored in rad/s on some firmwares
                        yaw = math.degrees(yaw)
            except Exception:  # params unreadable on some firmwares: nominal values are a fine estimate
                logger.debug("kinematics params unavailable; using defaults", exc_info=True)
            self._kinematics = (max(0.2, speed), max(10.0, yaw))
        return self._kinematics

    def forget_kinematics(self) -> None:
        """Read the parameters again at the next `kinematics()`: they, or the gear, have changed."""
        self._kinematics = None

    async def set_speed_gear(self, gear: SpeedGear | int) -> int:
        """Set the speed gear: `STANDARD=2`, or `DEFAULT=0`, which is sent as Standard. Soft and Sport are refused.

        `SOFT=1` and `SPORT=3` raise `NebiError(SPEED_GEAR_UNSUPPORTED)`, with `SPEED_GEAR_REFUSAL_REASON` as its message,
        before anything is changed or sent: the gear that nebi keeps, and the words that it sends, stay as they were. nebi
        writes the gear on bits 56 and 57 of the joystick word, Soft as 0 and Sport as 2, and Mondo's reference names those two
        bits `nav_flag` (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/rc/joystick`). Nobody
        has checked on an LZ100 what either number does there (https://github.com/mmaudet/nebi/issues/10; the refusal is
        https://github.com/mmaudet/nebi/issues/122). A number that is no gear is still a `ValueError`.
        """
        chosen = SpeedGear(int(gear))
        if chosen in REFUSED_GEARS:
            raise NebiError(
                "SPEED_GEAR_UNSUPPORTED",
                SPEED_GEAR_REFUSAL_REASON,
                stage="motion",
                recoverable=False,
                hint="Use Standard (`nebi gear standard`, or SpeedGear.STANDARD in the library). Default is sent as Standard.",
                details={"gear": chosen.name.lower()},
            )
        self.joystick.speed_gear = chosen
        self.forget_kinematics()
        return self.send_joystick_once()

    async def set_mission(
        self,
        mission_id: MissionId | int,
        sub_mode: int = 0,
        mode_params: bytes = b"",
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        """Switch top-level `Scheduler` mission (`1=Camera, 2=Game, 3=Pet, 4=SelfCalibration, 10=Qa, 11=RealRl`).

        A camera sub-mode change (other than ego, whose result `start_ego_mode` reports) must show in the acknowledgement:
        `SUB_MODE_NOT_APPLIED` is raised when the robot reports another sub-mode than the requested one.

        While an emergency stop holds, only Camera Manual (mission 1, sub-mode 0) is sent, which ends what the robot does by
        itself. Any other mission or sub-mode is refused with `ROBOT_PAUSED`.

        The Pet mission with sub-mode 1 or 2, which is what nebi's dock and undock would send, is refused with
        `DOCK_UNSUPPORTED` before anything else, a stop that holds included: Resume would not make it go out."""
        mission, sub = int(mission_id), int(sub_mode)
        refuse_dock_request(mission, sub)
        if (mission, sub) != (int(MissionId.CAMERA), int(CameraSubMode.MANUAL)):
            self._refuse_while_paused("change the mode")
        self._end_turn("stopped")
        ack = await request_mission(self._bus, mission, sub, mode_params=mode_params, timeout=timeout)
        if mission == int(MissionId.CAMERA) and sub != int(CameraSubMode.EGO_INTERACTION):
            require_applied(ack, mission, sub)
        return ack

    async def start_manual_camera_mode(
        self,
        *,
        drive_mode: int = 0,
        speed_radius_priority: int = 0,
        control_orientation: int = 0,
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        """Enter Camera Manual mode (`mission_id=1, sub_mode=0`) with optional 9-byte `mode_params`.

        Per official spec: `mode_params[0]=drive_mode` (0=chassis steer, 1=chassis follows gimbal),
        `[2]=speed_radius_priority`, `[4]=control_orientation` (0=unspecified, 1=portrait, 2=landscape).
        Portrait (`1`) forces `drive_mode=0`; pass `drive_mode=1, control_orientation=2` for gimbal-follow driving.
        """
        params = b""
        if drive_mode or speed_radius_priority or control_orientation:
            params = bytes([
                int(drive_mode) & 0xFF,
                0,
                int(speed_radius_priority) & 0xFF,
                0,
                int(control_orientation) & 0xFF,
                0,
                0,
                0,
                0,
            ])
        return await self.set_mission(MissionId.CAMERA, int(CameraSubMode.MANUAL), mode_params=params, timeout=timeout)

    async def start_ego_mode(self, *, force: bool = False, confirm_timeout: float = 2.0) -> dict[str, Any]:
        """Enter pet / ego interaction mode (`MissionId.CAMERA`, `CameraSubMode.EGO_INTERACTION` = 6).

        The firmware accepts the request but only switches while the robot is standing (balancing) and still, so a
        folded robot is refused up front with `EGO_MODE_NEEDS_STANDING` (`force=True` skips the check). A robot whose
        mean speed over the last second is above `EGO_MOVING_MPS`, forward or backward, gets a warning. After the
        request the scheduler status is watched for `confirm_timeout` s: the result carries `entered` (True/False,
        None = no scheduler status received) and a `hint` when the robot did not switch. While an emergency stop holds,
        `ROBOT_PAUSED` comes first."""
        self._refuse_while_paused("start the pet mode")  # before the checks of the posture: Resume comes first
        warnings: list[str] = []
        tel = self._get_telemetry() if self._get_telemetry is not None else None
        if tel is not None and not force:
            fresh = self._posture_fresh(tel)
            if fresh and tel.robot_state != int(RobotPostureState.BALANCING):
                raise NebiError(
                    EGO_MODE_NEEDS_STANDING,
                    f"Pet mode only starts while the robot is standing; it is {tel.posture_name}.",
                    stage="connected",
                    recoverable=True,
                    hint="Stand the robot first (Stand Up), wait until it is balancing and still, then retry.",
                    details={"posture": tel.posture_name, "robot_state": tel.robot_state},
                )
            if not fresh:
                warnings.append("No recent posture report: pet mode only starts while the robot is standing.")
            elif abs(self._mean_speed()) > EGO_MOVING_MPS:
                warnings.append("The robot is moving: pet mode only starts once it stands still.")
            if tel.charging and tel.is_locked:
                warnings.append("Locomotion is locked while charging: pet mode may not start until the cable is unplugged.")
        ack = await self.set_mission(MissionId.CAMERA, int(CameraSubMode.EGO_INTERACTION))
        entered = await self._wait_for_mode(int(MissionId.CAMERA), int(CameraSubMode.EGO_INTERACTION), confirm_timeout)
        res: dict[str, Any] = {**ack, "entered": entered, "warnings": warnings}
        if tel is not None:
            res["mission"] = f"{tel.mission_name}/{tel.sub_mode_name}"
            res["posture"] = tel.posture_name
        if entered is False:
            res["hint"] = ("The robot acknowledged the request but stayed in "
                           f"{res.get('mission', 'its current mode')}. Pet mode only starts while standing and still: "
                           "stand the robot, stop driving, and retry.")
        return res

    def _mean_speed(self) -> float:
        """The signed mean of the speeds that the robot reported in the last `EGO_SPEED_WINDOW_S` s, 0 without any."""
        since = time.monotonic() - EGO_SPEED_WINDOW_S
        speeds = [speed for when, speed in self._speeds if when >= since]
        return sum(speeds) / len(speeds) if speeds else 0.0

    async def _wait_for_mode(self, mission_id: int, sub_mode: int, timeout: float) -> bool | None:
        """Poll telemetry until the scheduler reports `mission_id/sub_mode` (True), the timeout passes (False), or
        no scheduler status was ever received (None)."""
        if self._get_telemetry is None or timeout <= 0:
            return None
        deadline = time.monotonic() + timeout
        while True:
            tel = self._get_telemetry()
            if tel.mission_id == mission_id and tel.sub_mode == sub_mode and "/status/scheduler/status" in tel.topic_ts:
                return True
            if time.monotonic() >= deadline:
                return False if "/status/scheduler/status" in tel.topic_ts else None
            await asyncio.sleep(0.1)

    async def start_companion_mode(self) -> dict[str, Any]:
        return await self.set_mission(MissionId.PET, int(PetSubMode.COMPANION))

    async def return_to_dock(self) -> NoReturn:
        """Always raises `NebiError(DOCK_UNSUPPORTED)`, with `DOCK_REFUSAL_REASON` as its message, and sends nothing.

        It refuses before the check of the pause, because nothing would be sent after it. nebi sent the Pet mission with
        sub-mode 1 (`PetSubMode.DOCK`), a number that Mondo's reference does not list for that mission
        (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/mission/request`), and nobody has
        checked a docking on an LZ100 with a base (https://github.com/mmaudet/nebi/issues/10). A later change sends 2, the
        number that the reference gives to the docking, once somebody has (https://github.com/mmaudet/nebi/issues/122).
        """
        raise dock_refusal("dock")

    async def undock(self) -> NoReturn:
        """Always raises `NebiError(DOCK_UNSUPPORTED)`, with `DOCK_REFUSAL_REASON` as its message, and sends nothing.

        nebi sent the Pet mission with sub-mode 2 (`PetSubMode.UNDOCK`), the number that Mondo's reference gives to the
        docking, and the reference does not say how to leave a base, so the request may send a robot that is off its base
        back to it (inferred). Nobody has checked it on an LZ100 (https://github.com/mmaudet/nebi/issues/10).
        """
        raise dock_refusal("undock")

    async def start_self_calibration(self) -> dict[str, Any]:
        return await self.set_mission(MissionId.SELF_CALIBRATION, 0)

    async def calibrate_joystick(self, action: int = 1, receiver_type: int = 0, receiver_index: int = 0) -> int:
        return self._bus.publish(
            "/cmd/rc/joystick_calib_req",
            action=action,
            receiver_type=receiver_type,
            receiver_index=receiver_index,
        )

    async def set_real_rl_control(
        self,
        inference_mode: int = 1,
        rollout_recording: bool = False,
        duration_ms: int = 10000,
        exploration_scale: float = 0.0,
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        self._refuse_while_paused("start the RL control")
        return await self._request_ints(
            "/cmd/real_rl/control_request",
            "/cmd/real_rl/control_ack",
            ("result_code", "requested_inference_mode"),
            timeout=timeout,
            version=1,
            inference_mode=inference_mode,
            rollout_recording_requested=1 if rollout_recording else 0,
            recording_duration_ms=duration_ms,
            client_session_id=1,
            exploration_scale=exploration_scale,
        )
