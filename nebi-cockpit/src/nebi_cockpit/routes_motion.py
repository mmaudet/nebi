"""Motion, autonomy, AI tracking/follow and games routes."""

from __future__ import annotations

from typing import Any, TypeVar

from fastapi import APIRouter, HTTPException

from nebi.exceptions import NebiError
from nebi_cockpit.deps import ClientDep, ManagerDep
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
)

motion = APIRouter(prefix="/api/motion", tags=["motion"])
tracking = APIRouter(prefix="/api/tracking", tags=["tracking"])
games = APIRouter(prefix="/api/games", tags=["games"])
control = APIRouter(prefix="/api/control", tags=["control"])

# --- Motion & autonomy ---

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


@motion.post("/stand")
async def api_stand(client: ClientDep) -> dict[str, Any]:
    return {"ok": True, "seq": await client.motion.stand()}


@motion.post("/sit")
async def api_sit(client: ClientDep) -> dict[str, Any]:
    return {"ok": True, "seq": await client.motion.sit()}


@motion.post("/estop")
async def api_estop(client: ClientDep) -> dict[str, Any]:
    """Pause the robot. Sent again, it changes nothing: only `/resume` releases the pause. `is_paused` is what the robot
    reports (None: nothing), `ok` says whether it reports the pause, and if it does not, `hint` says what that means."""
    result = await client.motion.emergency_stop()
    return {"ok": result["is_paused"] is True, **result}


@motion.post("/resume")
async def api_resume(client: ClientDep) -> dict[str, Any]:
    """Release the pause, or take back a stop that the robot never confirmed. Same answer as `/estop`, the other way round."""
    result = await client.motion.resume()
    return {"ok": result["is_paused"] is False, **result}


@motion.post("/jump")
async def api_jump(manager: ManagerDep, body: JumpBody | None = None) -> dict[str, Any]:
    stunt = _require_confirmed(body, "A jump")
    return {"ok": True, "seq": await manager.require_client().motion.jump(height=stunt.height)}


@motion.post("/flip")
async def api_flip(manager: ManagerDep, body: FlipBody | None = None) -> dict[str, Any]:
    stunt = _require_confirmed(body, "A flip")
    return {"ok": True, "seq": await manager.require_client().motion.flip(direction=stunt.direction)}


@motion.post("/turn_around")
async def api_turn_around(client: ClientDep) -> dict[str, Any]:
    return {"ok": True, "seq": await client.motion.turn_around()}


@motion.post("/speed_gear")
async def api_speed_gear(body: SpeedGearBody, client: ClientDep) -> dict[str, Any]:
    return {"ok": True, "seq": await client.motion.set_speed_gear(body.gear)}


@motion.post("/mission")
async def api_set_mission(body: MissionBody, client: ClientDep) -> dict[str, Any]:
    return await client.motion.set_mission(body.mission_id, body.sub_mode)


@motion.post("/dock")
async def api_dock(client: ClientDep) -> dict[str, Any]:
    return await client.motion.return_to_dock()


@motion.post("/undock")
async def api_undock(client: ClientDep) -> dict[str, Any]:
    return await client.motion.undock()


@motion.post("/ego")
async def api_ego(client: ClientDep) -> dict[str, Any]:
    return await client.motion.start_ego_mode()


# --- AI vision tracking & follow ---


@tracking.post("/lock_target")
async def api_lock_target(body: LockTargetBody, client: ClientDep) -> dict[str, Any]:
    return await client.tracking.lock_target(body.target_id, body.x, body.y)


@tracking.post("/lock_point")
async def api_lock_point(body: LockPointBody, client: ClientDep) -> dict[str, Any]:
    return await client.tracking.lock_point(body.x, body.y)


@tracking.post("/unlock")
async def api_unlock(client: ClientDep) -> dict[str, Any]:
    return await client.tracking.unlock_target()


@tracking.post("/follow_mode")
async def api_follow_mode(body: FollowModeBody, client: ClientDep) -> dict[str, Any]:
    return await client.tracking.set_follow_mode(
        sub_mode=body.sub_mode,
        distance_m=body.distance_m,
        orbit_speed=body.orbit_speed,
    )


@tracking.post("/target_type")
async def api_target_type(body: IntValueBody, client: ClientDep) -> dict[str, Any]:
    return await client.tracking.switch_target_type(body.value)


@tracking.post("/pnl_mode")
async def api_pnl_mode(body: IntValueBody, client: ClientDep) -> dict[str, Any]:
    try:
        return await client.tracking.set_pnl_mode(body.value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@tracking.get("/pnl_mode")
async def api_get_pnl_mode(client: ClientDep) -> dict[str, Any]:
    return await client.tracking.get_pnl_mode()


# --- Games ---


@games.post("/start")
async def api_game_start(body: GameStartBody, client: ClientDep) -> dict[str, Any]:
    return await client.games.start_game(body.game_type)


@games.post("/action")
async def api_game_action(body: GameActionBody, client: ClientDep) -> dict[str, Any]:
    g = client.games
    if body.action == "pause":
        return await g.pause_game()
    if body.action == "resume":
        return await g.resume_game()
    if body.action == "restart":
        return await g.restart_game()
    return await g.stop_game()


@games.post("/input")
async def api_game_input(body: GameInputBody, client: ClientDep) -> dict[str, Any]:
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
