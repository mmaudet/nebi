"""Shared `/cmd/mission/request` helper (used by motion, tracking and games)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from nebi.domains._base import int_fields
from nebi.exceptions import NebiError, NebiFollowUnavailableError
from nebi.types import CameraSubMode, MissionId

if TYPE_CHECKING:
    from nebi.transport.zenoh_ucp import ZenohTopicBus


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
    Follow (camera sub-mode 2) is refused here, before anything is sent: it drives the robot and is not offered yet.
    """
    mission_id, sub_mode = int(mission_id), int(sub_mode)  # a retired `CameraSubMode.FOLLOW_*` name raises here
    if mission_id == int(MissionId.CAMERA) and sub_mode == int(CameraSubMode.FOLLOW):
        raise NebiFollowUnavailableError()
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

    A nonzero `result_code` raises `MISSION_REJECTED`. With `result_code` 0, the reference asks to compare
    `current_mission_id` and `current_sub_mode` with the request: a difference raises `SUB_MODE_NOT_APPLIED`. A real
    LZ100 (firmware V26.11.19.01) acknowledges an undefined camera sub-mode such as 5 exactly that way: accepted,
    still in Manual.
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
