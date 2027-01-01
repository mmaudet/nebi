"""Shared `/cmd/mission/request` helper (used by motion, tracking and games)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nebi.domains._base import int_fields
from nebi.exceptions import NebiError, NebiFollowUnavailableError
from nebi.types import CameraSubMode, MissionId, PetSubMode

if TYPE_CHECKING:
    from nebi.transport.zenoh_ucp import ZenohTopicBus

# The camera sub-modes `request_mission` sends (Follow, 2, is refused apart): the reference defines Manual, Spotlight and Follow
# (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`), and ego (6) is the one nebi already used.
_CAMERA_SUB_MODES_SENT = frozenset(int(m) for m in (CameraSubMode.MANUAL, CameraSubMode.SPOTLIGHT, CameraSubMode.EGO_INTERACTION))

# Why nebi's dock and undock are refused: they are the Pet mission with sub-mode 1 and with sub-mode 2. The reason is written
# once, here: it is the message of the error, and the cockpit's routes and API page give it too. Mondo's reference
# (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`, `/cmd/mission/request`) lists no sub-mode 1 for that
# mission, gives 2 to the docking, and does not say how to leave a base. Nobody has checked either request on an LZ100 with a
# base: the checks on a robot are recorded on https://github.com/mmaudet/nebi/issues/10, and this refusal is
# https://github.com/mmaudet/nebi/issues/122.
DOCK_REFUSAL_REASON = (
    "A dock would send the Pet mission with sub-mode 1 and an undock with sub-mode 2. Mondo's reference lists no sub-mode 1 for "
    "that mission and gives 2 to the docking, so an undock could send a robot that is off its base back to it, and the "
    "reference does not say how to leave a base. Nobody has checked either request on an LZ100 with a base."
)
# Nothing in nebi but a raw request sends either one: the person who checks a robot with a base needs that path.
DOCK_REFUSAL_HINT = (
    "Nothing in nebi sends the robot to its dock or away from it yet, except a raw `nebi req` or `nebi pub` of "
    "`/cmd/mission/request` with `--force`, for whoever is checking a robot with a base. To charge it, fold it and ask a person "
    "to plug in the charging cable."
)
_DOCK_REQUESTS = {"dock": int(PetSubMode.DOCK), "undock": int(PetSubMode.UNDOCK)}  # nebi's names for the Pet sub-modes 1 and 2


def dock_refusal(request: str) -> NebiError:
    """The error of a dock (`"dock"`) or of an undock (`"undock"`): `DOCK_UNSUPPORTED`, with `DOCK_REFUSAL_REASON` as message."""
    return NebiError(
        "DOCK_UNSUPPORTED",
        DOCK_REFUSAL_REASON,
        stage="motion",
        recoverable=False,
        hint=DOCK_REFUSAL_HINT,
        details={"request": request, "mission_id": int(MissionId.PET), "sub_mode": _DOCK_REQUESTS[request]},
    )


def refuse_dock_request(mission_id: int, sub_mode: int) -> None:
    """Raise `DOCK_UNSUPPORTED` for the Pet mission with sub-mode 1 (nebi's dock) or 2 (its undock), and return otherwise.

    `request_mission` calls it before it builds or sends anything, so no caller of the library sends either one, and
    `MotionController.set_mission` calls it before the check of the pause, so a paused robot gets the same answer."""
    if int(mission_id) == int(MissionId.PET):
        for request, number in _DOCK_REQUESTS.items():
            if int(sub_mode) == number:
                raise dock_refusal(request)


async def request_mission(
    bus: ZenohTopicBus,
    mission_id: int,
    sub_mode: int = 0,
    *,
    mode_params: bytes = b"",
    timeout: float = 2.0,
) -> dict[str, Any]:
    """Switch the scheduler mission; returns the ack fields (result_code 0 = accepted).

    `result_code` 0 only says the request was accepted: `require_applied` checks what the robot is in afterwards.
    Only the camera sub-modes nebi knows reach the robot, and the check is made before anything is sent: Manual (0),
    Spotlight (1) and ego (6). Follow (2) drives the robot and is not offered yet (`FOLLOW_NOT_AVAILABLE`); any other number
    is `UNKNOWN_SUB_MODE`, since nobody knows what a firmware does with it.

    The Pet mission with sub-mode 1 or 2, nebi's dock and undock, is refused with `DOCK_UNSUPPORTED` before anything is sent,
    whoever asks (`refuse_dock_request`). The raw `nebi req` and `nebi pub` do not come through here: they publish on the bus.
    """
    mission_id, sub_mode = int(mission_id), int(sub_mode)  # a retired `CameraSubMode.FOLLOW_*` name raises here
    refuse_dock_request(mission_id, sub_mode)
    if mission_id == int(MissionId.CAMERA):
        if sub_mode == int(CameraSubMode.FOLLOW):
            raise NebiFollowUnavailableError()
        if sub_mode not in _CAMERA_SUB_MODES_SENT:
            raise NebiError(
                "UNKNOWN_SUB_MODE",
                f"Camera sub-mode {sub_mode} is not one nebi knows: it sends Manual (0), Spotlight (1) and ego (6).",
                stage="connected",
                recoverable=False,
                hint="Use CameraSubMode.MANUAL, CameraSubMode.SPOTLIGHT or CameraSubMode.EGO_INTERACTION.",
                details={"mission_id": mission_id, "sub_mode": sub_mode},
            )
    kw: dict[str, Any] = {"version": 1, "mission_id": mission_id, "sub_mode": sub_mode}
    if mode_params:
        kw["mode_params"] = mode_params
    rsp = await bus.request("/cmd/mission/request", "/cmd/mission/request_ack", timeout=timeout, **kw)
    ack: dict[str, Any] = int_fields(rsp.data, "result_code", "current_mission_id", "current_sub_mode")
    if rsp.data.HasField("pitch_handoff"):
        ack["pitch_handoff_rad"] = float(rsp.data.pitch_handoff.held_pitch_rad)
    return ack


def require_accepted(ack: dict[str, Any], what: str) -> dict[str, Any]:
    """Raise `MISSION_REJECTED` unless the mission ack's result_code is 0."""
    if ack.get("result_code", 0) != 0:
        raise NebiError(
            "MISSION_REJECTED",
            f"Robot rejected the mission switch for {what} (result_code {ack['result_code']}).",
            stage="connected",
            recoverable=True,
            hint="Check posture/charging state and active faults, then retry.",
            details=ack,
        )
    return ack


def require_applied(ack: dict[str, Any], mission_id: int, sub_mode: int) -> dict[str, Any]:
    """Raise unless the ack shows the robot in `mission_id`/`sub_mode`.

    A nonzero `result_code` raises `MISSION_REJECTED`. With `result_code` 0, the reference
    (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`) asks to compare `current_mission_id` and
    `current_sub_mode` with the request: a difference raises `SUB_MODE_NOT_APPLIED`. On a real LZ100 (firmware V26.11.19.01,
    https://github.com/mmaudet/nebi/issues/10) sub-mode 5, the only undefined number tried, was acknowledged exactly that way:
    accepted, still in Manual. Spotlight was acknowledged with sub-mode 1 once it was entered, and Manual with mission 1 and
    sub-mode 0 (four times), so the comparison does not refuse a change the robot does apply.
    """
    require_accepted(ack, f"mission {mission_id}, sub-mode {sub_mode}")
    now_mission, now_sub_mode = ack.get("current_mission_id"), ack.get("current_sub_mode")
    if now_mission != mission_id or now_sub_mode != sub_mode:
        raise NebiError(
            "SUB_MODE_NOT_APPLIED",
            f"The robot acknowledged mission {mission_id}, sub-mode {sub_mode} but is in mission {now_mission}, "
            f"sub-mode {now_sub_mode}: the change was not applied.",
            stage="connected",
            recoverable=True,
            hint="Check that the robot has this sub-mode and that its state allows it (posture, charging, faults).",
            details=ack,
        )
    return ack
