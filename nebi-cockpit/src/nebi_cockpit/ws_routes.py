"""WebSocket routes: `/ws/control` (joystick + telemetry, with dead-man), `/ws/video` (JPEG), `/ws/intercom`.

Origin/Host checks for every socket live in `nebi_cockpit.security.SecurityMiddleware`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import time
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from nebi.client import AsyncNebiClient
from nebi.domains.motion import AXIS_TTL_S, STICK_EPS
from nebi.exceptions import NebiError, NebiRobotPausedError
from nebi.types import DEFAULT_BODY_HEIGHT
from nebi_cockpit.connection_manager import NebiServerManager
from nebi_cockpit.deps import IntercomHubDep, ManagerDep
from nebi_cockpit.intercom_ws import intercom_socket

logger = logging.getLogger(__name__)

STICK_KEYS = ("lx", "ly", "rx", "ry", "roll")

DEADMAN_DEFAULT_S = 0.5
DEADMAN_MIN_S = 0.2
DEADMAN_MAX_S = 5.0
DEADMAN_TICK_S = 0.1
STATUS_PUSH_PERIOD_S = 0.066  # ~15 Hz HUD + connection stage push


class BadInput(ValueError):
    """A control message field that is not an acceptable number / shape."""


def _reject_constant(name: str) -> Any:
    raise BadInput(f"non-finite number {name} not allowed")


def parse_control_message(raw: str) -> dict[str, Any]:
    """`json.loads` that refuses NaN / Infinity (Python accepts them by default)."""
    msg = json.loads(raw, parse_constant=_reject_constant)
    if not isinstance(msg, dict):
        raise BadInput("control message must be a JSON object")
    return msg


def _num(msg: dict[str, Any], key: str, default: float, lo: float, hi: float) -> float:
    v = msg.get(key, default)
    if v is None:
        v = default
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise BadInput(f"{key} must be a number")
    v = float(v)
    if not math.isfinite(v):
        raise BadInput(f"{key} must be finite")
    return min(hi, max(lo, v))


def parse_joystick(msg: dict[str, Any]) -> dict[str, Any]:
    """Validated + clamped joystick fields (sticks/roll in [-1, 1], height in [0, 1])."""
    return {
        "lx": _num(msg, "lx", 0.0, -1.0, 1.0),
        "ly": _num(msg, "ly", 0.0, -1.0, 1.0),
        "rx": _num(msg, "rx", 0.0, -1.0, 1.0),
        "ry": _num(msg, "ry", 0.0, -1.0, 1.0),
        "roll": _num(msg, "roll", 0.0, -1.0, 1.0),
        "height": _num(msg, "height", DEFAULT_BODY_HEIGHT, 0.0, 1.0),
        "roll_mode": bool(msg.get("roll_mode", False)),
        "gamepad_source": bool(msg.get("gamepad_source", False)),
    }


def _is_neutral(axes: dict[str, Any]) -> bool:
    return all(abs(axes[k]) <= STICK_EPS for k in STICK_KEYS)


@contextlib.contextmanager
def _dropping_the_stop_refusal() -> Iterator[None]:
    """nebi-lib refuses a stick, a height and a game's input with `NebiRobotPausedError` while the emergency stop holds. A page
    that holds a stick, or a game, sends them many times a second: the refusal is dropped, with no answer, so that it neither
    floods the page nor ends the socket, whose dead-man switch keeps the sticks safe. The page already shows that the robot is
    paused, and names Resume. Every other error goes on."""
    with contextlib.suppress(NebiRobotPausedError):
        yield


def apply_neutral(client: AsyncNebiClient | None) -> bool:
    """Zero lx/ly/rx/ry/roll in the client's latched joystick state, connected or not.
    Returns True once the neutral is really applied (False = retry)."""
    if client is None:
        return True  # nothing latched anywhere; a new client starts neutral
    try:
        motion = client.motion
        motion.joystick.roll = 0.0
        motion.neutral()
        return True
    except Exception as exc:
        logger.warning("dead-man neutral failed (will retry): %s", exc)
        return False


def parse_deadman_ms(raw: str | None) -> float:
    """`?deadman_ms=` -> seconds, clamped to [DEADMAN_MIN_S, DEADMAN_MAX_S]; garbage -> default."""
    try:
        deadman_s = max(DEADMAN_MIN_S, min(DEADMAN_MAX_S, float(raw if raw is not None else DEADMAN_DEFAULT_S * 1000.0) / 1000.0))
    except ValueError:
        return DEADMAN_DEFAULT_S
    return deadman_s if math.isfinite(deadman_s) else DEADMAN_DEFAULT_S


class JoystickDeadman:
    """Per-socket joystick state + dead-man switch for `/ws/control`.

    Tracks the client this socket last drove so a neutral reaches it even after the manager swapped
    clients (reconnect, flow switch). `moving` stays True until a neutral is confirmed applied."""

    def __init__(self, manager: NebiServerManager, timeout_s: float) -> None:
        self._manager = manager
        self.timeout_s = timeout_s
        self.moving = False
        self._last_input = 0.0
        self._driven: AsyncNebiClient | None = None

    def neutral(self) -> None:
        current = self._manager.client
        ok = apply_neutral(current)
        driven = self._driven
        if driven is not None and driven is not current:
            ok = apply_neutral(driven) and ok  # the client we drove was swapped out meanwhile
        if ok:
            self.moving = False
            self._driven = None

    def expired(self) -> bool:
        return self.moving and time.monotonic() - self._last_input > self.timeout_s

    def handle(self, axes: dict[str, Any]) -> None:
        """Apply one validated joystick message."""
        self._last_input = time.monotonic()
        client = self._manager.client
        if _is_neutral(axes):
            if self.moving:  # this socket was driving; from any other, centred sticks must not end a half-turn
                self.neutral()
            if client is not None and client.connected:
                # keep height / roll_mode / gamepad flags current
                with _dropping_the_stop_refusal():
                    client.motion.set_axes(**axes)
            return
        if client is None or not client.connected:
            return  # never latch a non-neutral stick while the link is down
        self.moving = True
        self._driven = client
        with _dropping_the_stop_refusal():
            client.motion.set_axes(**axes)


class HeldTurn:
    """The half-turn that a `/ws/control` page asks for. The page holds it like a stick: it has to say again, within
    `timeout_s`, that it still wants it."""

    def __init__(self, manager: NebiServerManager, timeout_s: float) -> None:
        self._manager = manager
        self._timeout_s = timeout_s
        self._asked = asyncio.Event()
        self._held_until: float | None = None  # None: the page does not want a turn, or not any more

    def handle(self, action: object) -> None:
        """Apply one message: "start", "hold", or anything else to stop. A "hold" revives no turn that was stopped."""
        if action == "start":
            self._asked.set()
        elif action != "hold" or self._held_until is None:
            self._held_until = None
            return
        self._held_until = time.monotonic() + self._timeout_s

    def _is_held(self) -> bool:
        return self._held_until is not None and time.monotonic() <= self._held_until

    async def next_answer(self) -> dict[str, Any]:
        """Wait until the page asks for a half-turn, make it, and return what to tell the page. A cancellation ends it."""
        await self._asked.wait()
        try:
            return {"ok": True, **await self._manager.require_client().motion.turn_around(keep_going=self._is_held)}
        except NebiError as exc:
            return {"ok": False, "detail": exc.message, "error": exc.to_dict()}
        finally:
            self._asked.clear()  # also what was asked during the turn
            self._held_until = None


def _error_text(message: str) -> str:
    return json.dumps({"type": "error", "message": message})


router = APIRouter(tags=["websocket"])


@router.websocket("/ws/video")
async def ws_video(ws: WebSocket, manager: ManagerDep) -> None:
    """The live video: every message is one frame, as a JPEG. The server reads nothing here. A viewer that is slow misses frames
    rather than falling behind."""
    await ws.accept()
    manager.request_keyframe()
    q = manager.video_hub.subscribe_jpeg()
    try:
        while True:
            jpg = await q.get()
            await ws.send_bytes(jpg)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # send on a closing socket etc.: the viewer is gone either way
        logger.debug("/ws/video ended: %r", exc)
    finally:
        manager.video_hub.unsubscribe_jpeg(q)


@router.websocket("/ws/control")
async def ws_control(ws: WebSocket, manager: ManagerDep) -> None:
    """Drive the robot and follow its state. Every message is a JSON object with a `type`.

    The client sends:

    - `joystick`: the sticks, from -1 to 1. `ly` drives forward, `lx` sideways, `rx` turns the robot, `ry` tilts the camera and
      `roll` the body. `height` is the body's, from 0 to 1. A stick that is left out is centred. `roll_mode` and
      `gamepad_source` only set their bit of the joystick word. With `roll_mode`, the simulator tilts the body with `lx`. Mondo's
      reference gives `lx`, `rx` and that bit other meanings (https://github.com/mmaudet/nebi/issues/72). The cockpit's page keeps
      its Roll tilt switch off and sends `roll_mode` false, because nobody has checked bit 61 on an LZ100
      (https://github.com/mmaudet/nebi/issues/10, refused in https://github.com/mmaudet/nebi/issues/122).
    - `turn`, with an `action`: `start` makes half a turn to the left, which the client holds like a stick. It sends `hold` again
      within the delay of the dead-man switch, and within 0.5 s at most, and `stop` ends the turn.
    - `game_input`: the fields of `POST /api/games/input`.
    - `heartbeat`: answers the status messages, about twice a second, to keep a lock or Spotlight alive. No other message counts
      as an answer (`nebi_cockpit.follow_watchdog`).

    The server sends:

    - `status`, about 15 times a second: the object of `GET /api/status`.
    - `turn`, once, when a half-turn ends: `ok` and the result of `MotionController.turn_around()`, whose `stopped_reason` says
      why it ended, or `ok: false` with `detail` and `error`.
    - `error`: its `message` says what was wrong with a message of the client.

    While the emergency stop holds, a stick that is not centred, another height and a `game_input` are dropped: nothing is sent
    to the robot, no answer comes back, and the socket goes on, so that the dead-man switch still works. A half-turn is refused
    with `ok: false` and the `ROBOT_PAUSED` error.

    Dead-man switch: the sticks go neutral when no joystick message came for 0.5 s (`?deadman_ms=` changes that, from 200 to
    5000), or when the socket closes, so a controller that crashed or lost its connection (a browser tab, a script) can never
    leave the robot driving. A client that holds a stick must keep sending it, at 10 Hz or more: the motion layer also expires
    the sticks about 0.5 s after their last update. Neutral is applied even while the link to the robot is down, so nothing
    resumes after a reconnection."""
    await ws.accept()
    deadman = JoystickDeadman(manager, parse_deadman_ms(ws.query_params.get("deadman_ms")))
    turn = HeldTurn(manager, min(deadman.timeout_s, AXIS_TTL_S))  # no longer than a stick that is not sent again
    socket_key = manager.watchdog.opened()

    async def deadman_watch() -> None:
        while True:
            await asyncio.sleep(DEADMAN_TICK_S)
            if deadman.expired():
                deadman.neutral()

    async def telemetry_pusher() -> None:
        while True:
            await asyncio.sleep(STATUS_PUSH_PERIOD_S)
            await ws.send_text(json.dumps({"type": "status", **manager.status_dict()}))

    async def half_turns() -> None:
        while True:
            await ws.send_text(json.dumps({"type": "turn", **await turn.next_answer()}))

    async def handle_joystick(msg: dict[str, Any]) -> None:
        try:
            axes = parse_joystick(msg)
        except BadInput as exc:
            deadman.neutral()  # malformed drive command: fail safe
            await ws.send_text(_error_text(str(exc)))
            return
        deadman.handle(axes)

    async def handle_game_input(msg: dict[str, Any]) -> None:
        client = manager.client
        if client is None or not client.connected:
            return
        try:
            with _dropping_the_stop_refusal():
                client.games.send_player_input(
                    pitch_deg=_num(msg, "pitch_deg", 0.0, -90.0, 90.0),
                    roll_deg=_num(msg, "roll_deg", 0.0, -90.0, 90.0),
                    yaw_deg=_num(msg, "yaw_deg", 0.0, -180.0, 180.0),
                    jump=bool(msg.get("jump", False)),
                    action_pressed=bool(msg.get("action_pressed", False)),
                )
        except BadInput as exc:
            await ws.send_text(_error_text(str(exc)))

    async def command_receiver() -> None:
        while True:
            raw = await ws.receive_text()
            try:
                msg = parse_control_message(raw)
            except ValueError as exc:  # includes BadInput (NaN/Infinity) and JSON syntax errors
                if '"joystick"' in raw:
                    deadman.neutral()
                await ws.send_text(_error_text(f"rejected: {exc}"))
                continue
            mtype = msg.get("type")
            if mtype == "joystick":
                await handle_joystick(msg)
            elif mtype == "turn":
                turn.handle(msg.get("action"))
            elif mtype == "game_input":
                await handle_game_input(msg)
            elif mtype == "heartbeat":
                manager.watchdog.alive(socket_key)

    tasks = [
        asyncio.create_task(fn(), name=f"nebi-ws-control-{fn.__name__}")
        for fn in (telemetry_pusher, command_receiver, deadman_watch, half_turns)
    ]
    try:
        await asyncio.gather(*tasks)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # any loop failing ends the session; the finally block makes it safe
        logger.debug("/ws/control ended: %r", exc)
    finally:
        manager.watchdog.closed(socket_key)
        for t in tasks:
            t.cancel()
        if deadman.moving:
            deadman.neutral()


@router.websocket("/ws/intercom")
async def ws_intercom(ws: WebSocket, manager: ManagerDep, hub: IntercomHubDep) -> None:
    """Talk with whoever is near the robot. The sound is PCM (s16le, 48 kHz, mono) both ways, in binary messages. The others are
    JSON objects with a `type`.

    The client sends:

    - `start`: turns the robot's microphone on and sends its sound here.
    - `stop`: leaves the intercom. The robot's microphone is turned off when no client is left.
    - `talk`, with `on`: true takes the robot's speaker and interrupts a speech, and `/api/voice/say` then answers `SPEAKER_BUSY`
      until `on` is false. One client can talk at a time.
    - A binary message: the sound of the client's microphone, of any length. It only plays while the client talks.

    The server sends:

    - `hello`, first: the format of the sound (`sample_rate`, `frame_samples`, `format`).
    - `state`, twice a second and after each message of the client: `connected`, `joined`, `talking`, and the state of the
      intercom (`active`, `rx_frames`, `tx_frames`, `rx_age_s`, `last_ret_code`).
    - `error`: its `message` says what was refused.
    - A binary message: 20 ms of the robot's microphone (1920 bytes)."""
    await intercom_socket(ws, hub, lambda: manager.client)


__all__ = ["HeldTurn", "JoystickDeadman", "apply_neutral", "parse_control_message", "parse_joystick", "router"]
