"""Motion, autonomy, AI tracking/follow and games routes."""

from __future__ import annotations

from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException

from nebi.domains.motion import DOCK_REFUSAL_REASON, SPEED_GEAR_REFUSAL_REASON
from nebi.exceptions import NebiError
from nebi_cockpit.deps import ClientDep, ManagerDep
from nebi_cockpit.errors import error_responses
from nebi_cockpit.schemas import (
    FlipBody,
    FollowModeBody,
    GameActionBody,
    GameInputBody,
    GameStartBody,
    IntValueBody,
    JumpBody,
    LockPointBody,
    LockTargetBody,
    MissionBody,
    SpeedGearBody,
    TargetTypeBody,
)

motion = APIRouter(prefix="/api/motion", tags=["motion"])
tracking = APIRouter(prefix="/api/tracking", tags=["tracking"])
games = APIRouter(prefix="/api/games", tags=["games"])
control = APIRouter(prefix="/api/control", tags=["control"])

# --- Motion & autonomy ---

# What the API page says of the two routes that always refuse. The reason is the one of the error that `return_to_dock` and
# `undock` raise, so the page and the error say the same.
DOCK_ROUTE_DESCRIPTION = (
    f"Always refused, and nothing is sent. {DOCK_REFUSAL_REASON} See https://github.com/mmaudet/nebi/issues/122, and "
    "https://github.com/mmaudet/nebi/issues/10 for the checks on a robot. The cockpit's page disables the button."
)

_Stunt = TypeVar("_Stunt", JumpBody, FlipBody)


def _require_confirmed(body: _Stunt | None, what: str) -> _Stunt:
    """The body of a stunt that was confirmed, else CONFIRM_REQUIRED (400). The stunt routes call it before they look for a
    robot, so a bare call is refused whether one is connected or not."""
    if body is None or not body.confirm:
        raise NebiError(
            "CONFIRM_REQUIRED",
            f"{what} moves the robot at once, so it was not sent.",
            stage="motion",
            hint='Make sure there is clear space around the robot, then add "confirm": true to the JSON body.',
        )
    return body


@motion.post("/stand", responses=error_responses("ROBOT_CHARGING_LOCKED", "POSTURE_UNKNOWN", "ROBOT_PAUSED"))
async def api_stand(client: ClientDep) -> dict[str, Any]:
    """Stand up. It is refused while the charging cable locks the robot, until the robot has reported its posture, and while the
    emergency stop holds."""
    return {"ok": True, "seq": await client.motion.stand()}


@motion.post("/sit", responses=error_responses("ROBOT_PAUSED"))
async def api_sit(client: ClientDep) -> dict[str, Any]:
    """Sit down: the robot folds its legs, and stays folded until `/api/motion/stand`. It is refused while the emergency stop
    holds."""
    return {"ok": True, "seq": await client.motion.sit()}


@motion.post("/estop")
async def api_estop(manager: ManagerDep) -> dict[str, Any]:
    """Pause the robot. Sent again, it changes nothing: only `/resume` releases the pause. `is_paused` is what the robot
    reports (None: nothing), `ok` says whether it reports the pause, and if it does not, `hint` says what that means.

    While the robot is out of reach, the stop waits: it goes out as soon as the same robot is connected again, unless `/resume`
    takes it back first or the cockpit ends. One that is asked before the first connection, or while a connection is being made,
    goes to the robot that is then connected.

    While the stop holds, or waits, a request that moves the robot is refused, and nothing is sent to the robot, so that
    `/resume` starts nothing by itself. Over HTTP the answer is a 409 with the code `ROBOT_PAUSED`, for stand, sit, jump, flip,
    a switch to any mission or sub-mode other than Camera Manual (`/mission`, `/ego`, and
    `/api/tracking/follow_mode` for Spotlight), the start, the resume and the restart of a game, a game's input, and the
    replay of a camera trajectory. On `/ws/control`, a stick that is not centred, another height and a `game_input` get no
    answer: they are dropped, and the socket goes on, so that its dead-man switch still works. A half-turn is answered with
    `ok: false` and the same error. What ends a movement goes through: `/estop`, `/resume`, centred sticks and Camera Manual."""
    result = await manager.emergency_stop()
    return {"ok": result["is_paused"] is True, **result}


@motion.post("/resume")
async def api_resume(manager: ManagerDep) -> dict[str, Any]:
    """Release the pause, or take back a stop that the robot never confirmed or that waits for it. Same answer as `/estop`, the
    other way round. No release waits for a robot that is out of reach: if it is paused once it is connected again, resume it
    then."""
    result = await manager.resume()
    return {"ok": result["is_paused"] is False, **result}


@motion.post("/jump", responses=error_responses("CONFIRM_REQUIRED", "ROBOT_PAUSED"))
async def api_jump(manager: ManagerDep, body: JumpBody | None = None) -> dict[str, Any]:
    """Jump on the spot. Nothing is sent without `"confirm": true`."""
    stunt = _require_confirmed(body, "A jump")
    return {"ok": True, "seq": await manager.require_client().motion.jump(height=stunt.height)}


@motion.post("/flip", responses=error_responses("CONFIRM_REQUIRED", "ROBOT_PAUSED"))
async def api_flip(manager: ManagerDep, body: FlipBody | None = None) -> dict[str, Any]:
    """Flip. Nothing is sent without `"confirm": true`."""
    stunt = _require_confirmed(body, "A flip")
    return {"ok": True, "seq": await manager.require_client().motion.flip(direction=stunt.direction)}


@motion.post(
    "/speed_gear",
    responses=error_responses("SPEED_GEAR_UNSUPPORTED"),
    description="Set the speed gear. Only 2, the standard gear, is sent: 1 (soft) and 3 (sport) are refused with the code "
    f"`SPEED_GEAR_UNSUPPORTED`, and nothing is sent. {SPEED_GEAR_REFUSAL_REASON} "
    "See https://github.com/mmaudet/nebi/issues/122, and https://github.com/mmaudet/nebi/issues/10 for the checks on a robot. "
    "The cockpit's page disables the two buttons.",
)
async def api_speed_gear(body: SpeedGearBody, client: ClientDep) -> dict[str, Any]:
    """Set the speed gear, and refuse Soft and Sport: `set_speed_gear` raises for them. The description of the route, in the API
    page, is made from the same `SPEED_GEAR_REFUSAL_REASON` as the error that it raises."""
    return {"ok": True, "seq": await client.motion.set_speed_gear(body.gear)}


@motion.post(
    "/mission",
    responses=error_responses(
        "UNKNOWN_SUB_MODE", "FOLLOW_NOT_AVAILABLE", "DOCK_UNSUPPORTED", "MISSION_REJECTED", "SUB_MODE_NOT_APPLIED", "ROBOT_PAUSED"
    ),
)
async def api_set_mission(body: MissionBody, client: ClientDep) -> dict[str, Any]:
    """Ask the robot for another mission. `result_code` is the robot's answer: 0 when it accepted.

    Of the camera's sub-modes, nebi only sends Manual (0), Spotlight (1) and ego (6). For the first two, the answer also has to
    show that the robot is in the one that was asked for. While the emergency stop holds, only Camera Manual (mission 1,
    sub-mode 0) is sent: it ends what the robot does by itself.

    The Pet mission with sub-mode 1 or 2, which is what the dock and the undock would send, is refused with the code
    `DOCK_UNSUPPORTED` and nothing is sent, also while the emergency stop holds, as `POST /api/motion/dock` and `/undock` refuse
    it. Pet with sub-mode 0 goes out."""
    return await client.motion.set_mission(body.mission_id, body.sub_mode)


@motion.post("/dock", responses=error_responses("DOCK_UNSUPPORTED"), description=DOCK_ROUTE_DESCRIPTION)
async def api_dock(client: ClientDep) -> dict[str, Any]:
    """Refuse to send the robot to its charging dock: `return_to_dock` always raises, before the check of the emergency stop.
    The description of the route, in the API page, is made from the same `DOCK_REFUSAL_REASON` as the error that it raises."""
    return await client.motion.return_to_dock()


@motion.post("/undock", responses=error_responses("DOCK_UNSUPPORTED"), description=DOCK_ROUTE_DESCRIPTION)
async def api_undock(client: ClientDep) -> dict[str, Any]:
    """Refuse to make the robot leave its charging dock: `undock` always raises. The description of the route, in the API page, is
    made from the same `DOCK_REFUSAL_REASON` as the error that it raises."""
    return await client.motion.undock()


@motion.post("/ego", responses=error_responses("EGO_MODE_NEEDS_STANDING", "ROBOT_PAUSED"))
async def api_ego(client: ClientDep) -> dict[str, Any]:
    """Start the robot's pet mode: `EGO_INTERACTION`, a sub-mode of the camera mission. nebi refuses it to a robot that does not
    stand, and the robot only switches while it keeps still (assumption). `entered` says whether it switched: null when it did
    not report its mode. `hint` says what to do when it did not. It is refused while the emergency stop holds."""
    return await client.motion.start_ego_mode()


# --- AI vision tracking & follow ---


@tracking.post("/lock_target", responses=error_responses("TARGET_NOT_IN_VIEW", "SELECTION_REFUSED"))
async def api_lock_target(body: LockTargetBody, client: ClientDep) -> dict[str, Any]:
    """Select a target of `telemetry.targets` by the place of its box. Two targets can share an id: with `x` and `y`, the point
    that was clicked, the nearest one is taken. A target that the robot reports as lost (`target_state` 2) is refused with
    `TARGET_NOT_IN_VIEW`, and nothing is sent. Something has to keep the lock alive, see `POST /api/control/heartbeat`."""
    return await client.tracking.lock_target(body.target_id, body.x, body.y)


@tracking.post("/lock_point", responses=error_responses("SELECTION_REFUSED"))
async def api_lock_point(body: LockPointBody, client: ClientDep) -> dict[str, Any]:
    """Select what is at a point of the picture, as `/api/tracking/lock_target` does with a target."""
    return await client.tracking.lock_point(body.x, body.y)


@tracking.post("/unlock")
async def api_unlock(client: ClientDep) -> dict[str, Any]:
    """Drop the selected target. The robot's acknowledgement comes back as it is."""
    return await client.tracking.unlock_target()


@tracking.post(
    "/follow_mode",
    responses=error_responses(
        "UNKNOWN_SUB_MODE", "FOLLOW_NOT_AVAILABLE", "MISSION_REJECTED", "SUB_MODE_NOT_APPLIED", "ROBOT_PAUSED"
    ),
)
async def api_follow_mode(body: FollowModeBody, client: ClientDep) -> dict[str, Any]:
    """Switch to Spotlight, where the camera keeps the selected target in the picture while the sticks still drive the robot, or
    back to Manual. Follow, which drives the robot, is refused for now. While the emergency stop holds, only Manual is sent."""
    return await client.tracking.set_follow_mode(
        sub_mode=body.sub_mode,
        distance_m=body.distance_m,
        orbit_speed=body.orbit_speed,
    )


@tracking.post("/target_type")
async def api_target_type(body: TargetTypeBody, client: ClientDep) -> dict[str, Any]:
    """Choose what the robot looks for. The command that this route sends, `/cmd/tracking/model_switch_cmd`, is not in Mondo's
    reference, so what its numbers select was not checked (https://github.com/mmaudet/nebi/issues/75). Mondo's reference gives 0
    for a person and 1 for a dog only in the robot's status. The cockpit's page keeps its Detect menu off."""
    return await client.tracking.switch_target_type(body.value)


@tracking.post("/pnl_mode")
async def api_pnl_mode(body: IntValueBody, client: ClientDep) -> dict[str, Any]:
    """Switch the robot's positioning service: 0 for localization, 2 for mapping. Keep the robot still, because every switch seems
    to reset its odometry (assumption). The calibration modes (1, 3 and 4) are refused with a 400."""
    try:
        return await client.tracking.set_pnl_mode(body.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tracking.get("/pnl_mode")
async def api_get_pnl_mode(client: ClientDep) -> dict[str, Any]:
    """The mode of the robot's positioning service: 0 for localization, 2 for mapping, 1, 3 and 4 for calibrations."""
    return await client.tracking.get_pnl_mode()


# --- Games ---


@games.post("/start", responses=error_responses("MISSION_REJECTED", "ROBOT_PAUSED"))
async def api_game_start(body: GameStartBody, client: ClientDep) -> dict[str, Any]:
    """Start one of the robot's games: `games` in `/api/catalog` lists them. It is refused while the emergency stop holds."""
    return await client.games.start_game(body.game_type)


@games.post("/action", responses=error_responses("ROBOT_PAUSED"))
async def api_game_action(body: GameActionBody, client: ClientDep) -> dict[str, Any]:
    """Act on the running game. While the emergency stop holds, `resume` and `restart` are refused, and `pause` and `stop` are
    not."""
    g = client.games
    if body.action == "pause":
        return await g.pause_game()
    if body.action == "resume":
        return await g.resume_game()
    if body.action == "restart":
        return await g.restart_game()
    return await g.stop_game()


@games.post("/input", responses=error_responses("ROBOT_PAUSED"))
async def api_game_input(body: GameInputBody, client: ClientDep) -> dict[str, Any]:
    """Send one sample of a player's tilt and buttons to the running game. A controller that sends many uses the `game_input`
    message of `/ws/control`. It is refused while the emergency stop holds."""
    seq = client.games.send_player_input(
        pitch_deg=body.pitch_deg,
        roll_deg=body.roll_deg,
        yaw_deg=body.yaw_deg,
        jump=body.jump,
        action_pressed=body.action_pressed,
    )
    return {"ok": True, "seq": seq}


# --- Control client liveness ---


@control.post("/heartbeat")
async def api_control_heartbeat(manager: ManagerDep) -> dict[str, Any]:
    """A script's proof of life for the follow watchdog: a lock, Spotlight or follow started through this cockpit is
    released unless a `/ws/control` page answers, or this is called, at least every 2 s."""
    manager.watchdog.alive()
    return {"ok": True, "control": manager.watchdog.status()}


router = APIRouter()
for _sub in (motion, tracking, games, control):
    router.include_router(_sub)
