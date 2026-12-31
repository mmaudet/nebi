"""AI vision target selection, click-to-track, follow sub-modes, model switching, and PNL localization.

"The reference" is Mondo Robotics' protocol reference, https://github.com/Mondo-Robotics/Beni-SDK
(`protocol-reference.en.md`). What a real LZ100 (firmware V26.11.19.01) does is what https://github.com/mmaudet/nebi/issues/10
records.
"""

from __future__ import annotations

import struct
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from nebi.domains._base import DomainController
from nebi.domains._mission import request_mission, require_applied
from nebi.exceptions import NebiError
from nebi.types import (
    NO_TARGET_ID,
    TARGET_STATE_LOST,
    CameraSubMode,
    DetectedTarget,
    MissionId,
    RetiredCameraSubMode,
    RobotTelemetrySnapshot,
)

if TYPE_CHECKING:
    from nebi.transport.zenoh_ucp import ZenohTopicBus

_CTRL_CMD = ("/cmd/tracking/ctrl_cmd", "/cmd/tracking/ctrl_cmd_ack")
_CTRL_ACK_FIELDS = ("result", "selected_id", "start_tracking")
_TARGET_DATA = "/data/tracking/target_data"
_STATUS = "/status/tracking/status"

# `request_mode` of `/cmd/tracking/ctrl_cmd`: the reference documents 0 (by position) and 1 (assisted Spotlight, by tracking id).
_SELECT_BY_POSITION = 0
# A real LZ100 also starts tracking on 2, which the reference does not define.
_SELECT_POINT = 2

# How old the list of detections may be for `lock_target` to still call a target "in view". The robot sends
# `/data/tracking/target_data` at least 17 times per second (https://github.com/mmaudet/nebi/issues/10), so a list older than 2 s
# is not what it sees now. What it sends while nobody is in view (an empty list, or nothing) is not recorded: either way the
# answer is TARGET_NOT_IN_VIEW, and the message of a list that went quiet says how old the last detections are.
TARGET_LIST_MAX_AGE_S = 2.0
# How long a real LZ100 may take to start tracking after a selection (same issue).
TRACKING_START_S = 0.5


class TrackingController(DomainController):
    """High-level async controller for Nebi's AI target tracking & follow autonomy."""

    def __init__(
        self,
        bus: ZenohTopicBus,
        get_telemetry: Callable[[], RobotTelemetrySnapshot] | None = None,
        *,
        stop_holds: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(bus, stop_holds=stop_holds)
        self._get_telemetry = get_telemetry or RobotTelemetrySnapshot
        self._asked_at = 0.0  # when the last selection or release was sent, then when the robot answered it
        self._selected = False  # it was a selection, and the robot did not refuse it

    @property
    def is_tracking(self) -> bool:
        """The robot says that it tracks a target, and has said so since the last selection or release. A real LZ100 sends its
        tracking status once per second (https://github.com/mmaudet/nebi/issues/10): an older one shows what was before."""
        t = self._get_telemetry()
        return t.tracking_active and t.topic_ts.get(_STATUS, 0.0) >= self._asked_at

    @property
    def has_target(self) -> bool:
        """The robot tracks a target, or may be about to: a selection was sent, and its effect cannot be seen yet."""
        reported_at = self._get_telemetry().topic_ts.get(_STATUS, 0.0)
        return self.is_tracking or (self._selected and reported_at < self._asked_at + TRACKING_START_S)

    async def _ctrl_cmd(
        self, *, selected_id: int, start_tracking: int, x: float, y: float, request_mode: int, timeout: float
    ) -> dict[str, Any]:
        self._asked_at, self._selected = time.monotonic(), start_tracking == 1
        ack = await self._request_ints(
            *_CTRL_CMD,
            _CTRL_ACK_FIELDS,
            timeout=timeout,
            selected_id=selected_id,
            start_tracking=start_tracking,
            selected_pos_x=x,
            selected_pos_y=y,
            request_mode=request_mode,
        )
        self._asked_at = time.monotonic()
        return ack

    def _detections(self) -> tuple[list[DetectedTarget], float | None]:
        """The last list of detected targets and its age in seconds (None: no list was ever received)."""
        tel = self._get_telemetry()
        if _TARGET_DATA not in tel.topic_ts:
            return [], None
        return list(tel.targets), time.monotonic() - tel.topic_ts[_TARGET_DATA]

    def _selection_accepted(self, ack: dict[str, Any], what: str) -> dict[str, Any]:
        """Raise `SELECTION_REFUSED` unless the acknowledgement of a selection has `result` 0."""
        if ack.get("result", 0) != 0:
            self._selected = False
            raise NebiError(
                "SELECTION_REFUSED",
                f"The robot refused to select {what} (result {ack['result']}; the reference gives 1 as an invalid id and "
                "2 as a target that is not available).",
                stage="connected",
                recoverable=True,
                hint="Look at what is in view again, then select a target or a point of the image.",
                details=ack,
            )
        return ack

    async def lock_target(
        self, target_id: int, x: float | None = None, y: float | None = None, timeout: float = 2.0
    ) -> dict[str, Any]:
        """Select a target of `telemetry.targets` (`DetectedTarget.target_id`) by the position of its box.

        Sends the id and the centre of the box with `request_mode` 0, as the reference documents it for a reported box. A
        selection by position starts tracking within 0.5 s on a real LZ100. Selecting target 0 by its id (`request_mode` 1)
        was acknowledged without tracking anything, and no other id was tried by id: nebi never selects by id alone.

        Two targets can share an id: with a point (`x` and `y`), the one with that id nearest to it is taken. The list of
        detections must be recent (`TARGET_LIST_MAX_AGE_S`). A target that is not in it raises `TARGET_NOT_IN_VIEW` and
        nothing is sent, and so does one that the robot reports as lost (`target_state` `TARGET_STATE_LOST`): the reference
        defines that state as the selected target lost, and gives `result` 2 for a target that is unavailable or lost. A non-zero
        `result` in the robot's acknowledgement raises `SELECTION_REFUSED`.
        """
        if (x is None) != (y is None):
            raise ValueError("lock_target: give both x and y, or neither")
        tid = int(target_id)
        detections, age = self._detections()
        if age is None or age > TARGET_LIST_MAX_AGE_S:
            raise NebiError(
                "TARGET_NOT_IN_VIEW",
                f"Target {tid} is not in view: "
                + ("no detection has been received yet." if age is None else f"the last detections are {age:.1f} s old."),
                stage="connected",
                recoverable=True,
                hint="Wait for the camera to report what it sees, then select a target or a point of the image.",
                details={"target_id": tid, "in_view": [], "detections_age_s": None if age is None else round(age, 1)},
            )
        # An entry that the robot reports as lost is neither offered nor accepted: the reference answers the selection of a
        # target that is unavailable or lost with `result` 2, so nebi sends nothing for it.
        in_view = [t for t in detections if t.target_state != TARGET_STATE_LOST]
        same_id = [t for t in in_view if t.target_id == tid]
        if not same_id:
            ids = [t.target_id for t in in_view]
            lost = any(t.target_id == tid for t in detections)
            raise NebiError(
                "TARGET_NOT_IN_VIEW",
                f"Target {tid} {'was reported lost by the robot' if lost else 'is not in view'} "
                f"({'in view: ' + str(ids) if ids else 'no target in view'}).",
                stage="connected",
                recoverable=True,
                hint="Select one of the targets in view, or a point of the image.",
                details={"target_id": tid, "in_view": ids},
            )
        target = same_id[0] if x is None or y is None else min(same_id, key=lambda t: (t.cx - x) ** 2 + (t.cy - y) ** 2)
        ack = await self._ctrl_cmd(
            selected_id=tid,
            start_tracking=1,
            x=float(max(0.0, min(1.0, target.cx))),
            y=float(max(0.0, min(1.0, target.cy))),
            request_mode=_SELECT_BY_POSITION,
            timeout=timeout,
        )
        return self._selection_accepted(ack, f"target {tid}")

    async def lock_point(self, norm_x: float, norm_y: float, timeout: float = 2.0) -> dict[str, Any]:
        """Click-to-track normalized `[0.0 .. 1.0]` point in FPV video viewport.

        Sends `request_mode` 2, which the reference does not define but a real LZ100 starts tracking on within 0.5 s. A
        non-zero `result` in the acknowledgement raises `SELECTION_REFUSED`.
        """
        x = float(max(0.0, min(1.0, norm_x)))
        y = float(max(0.0, min(1.0, norm_y)))
        ack = await self._ctrl_cmd(selected_id=0, start_tracking=1, x=x, y=y, request_mode=_SELECT_POINT, timeout=timeout)
        return self._selection_accepted(ack, f"the point ({x:.2f}, {y:.2f})")

    async def unlock_target(self, timeout: float = 2.0) -> dict[str, Any]:
        """Cancel the selection, as the reference documents it: `start_tracking` 0 with the id of the target the telemetry
        holds (also one that was lost; 0 when there is none) and both coordinates 0.

        The acknowledgement is not checked: nobody tried what the robot answers when it has nothing to cancel.
        """
        locked = self._get_telemetry().locked_target_id
        tracked = locked if locked != NO_TARGET_ID else 0
        return await self._ctrl_cmd(
            selected_id=tracked, start_tracking=0, x=0.0, y=0.0, request_mode=_SELECT_BY_POSITION, timeout=timeout
        )

    async def set_follow_mode(
        self,
        sub_mode: CameraSubMode | RetiredCameraSubMode | int = CameraSubMode.SPOTLIGHT,
        distance_m: float | None = None,
        orbit_speed: float | None = None,
        *,
        parallel: bool = False,
        angle_deg: int = 0,
        orbit_direction: int = 0,
        routing: int = 0,
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        """Switch the camera sub-mode: `SPOTLIGHT` (the default) or `MANUAL` to leave it.

        Spotlight keeps the selected target framed while the joystick still drives the robot: sub-mode 1 with nine zero
        bytes of `mode_params`. Follow (sub-mode 2), or one of the retired `CameraSubMode.FOLLOW_*` names, is not offered yet and
        raises `NebiFollowUnavailableError` before anything is sent. If the robot's acknowledgement shows another
        sub-mode than the requested one, `SUB_MODE_NOT_APPLIED` is raised.

        Follow's 9-byte `mode_params` (kept for its return; Spotlight and Manual ignore the arguments below):
        `[0]=0 (trailing) | 1 (parallel)`, `[1..4]=f32 distance_m`, `[5..6]=i16 angle_deg`, `[7]=orbit_direction`,
        `[8]=routing`. `orbit_speed` is accepted for backward compatibility and ignored.

        While an emergency stop holds, only `MANUAL` goes through, which is how a stop ends Spotlight. Any other sub-mode is
        refused with `ROBOT_PAUSED`.

        Note: `/cmd/tracking/param_update_req` `param_id=1` is reference human height (0.1–3.0 m) and `param_id=2`
        is the UWB follow switch (0.0/1.0) — use `set_reference_height()` / `set_uwb_follow()` for those.
        """
        del orbit_speed
        sub = int(sub_mode)  # a retired CameraSubMode.FOLLOW_* name raises here
        if sub != int(CameraSubMode.MANUAL):
            self._refuse_while_paused("change the mode")
        mode_params = b""
        if sub == int(CameraSubMode.SPOTLIGHT):
            mode_params = bytes(9)
        elif sub == int(CameraSubMode.FOLLOW) and (distance_m is not None or parallel or angle_deg or orbit_direction or routing):
            dist = float(distance_m) if distance_m is not None else 2.0
            mode_params = struct.pack(
                "<BfhBB",
                1 if parallel else 0,
                dist,
                int(angle_deg),
                int(orbit_direction) & 0xFF,
                int(routing) & 0xFF,
            )
        ack = await request_mission(self._bus, int(MissionId.CAMERA), sub, mode_params=mode_params, timeout=timeout)
        return require_applied(ack, int(MissionId.CAMERA), sub)

    async def set_reference_height(self, height_m: float, timeout: float = 2.0) -> dict[str, Any]:
        """Set reference human height for visual tracking (`param_id=1`, clamped to 0.1–3.0 m)."""
        return await self.update_tracking_param(param_id=1, value=max(0.1, min(3.0, float(height_m))), timeout=timeout)

    async def set_uwb_follow(self, enabled: bool, timeout: float = 2.0) -> dict[str, Any]:
        """Enable or disable UWB remote-controller positioning in Follow (`param_id=2`, 0.0 or 1.0)."""
        return await self.update_tracking_param(param_id=2, value=1.0 if enabled else 0.0, timeout=timeout)

    async def switch_target_type(self, target_type: int, timeout: float = 2.0) -> dict[str, Any]:
        """Ask the robot to look for another type of target, with `/cmd/tracking/model_switch_cmd`.

        That topic is not in the reference (see the head of this module), so what 0, 1 and 2 select was not checked on a robot
        (https://github.com/mmaudet/nebi/issues/75). The `target_type` of the tracking status is another matter: the reference
        gives it numbers of its own, and nobody checked that this command takes the same ones.
        """
        return await self._request_ints(
            "/cmd/tracking/model_switch_cmd",
            "/cmd/tracking/model_switch_cmd_ack",
            ("ret_code", "current_target_type"),
            timeout=timeout,
            target_type=int(target_type),
        )

    async def switch_algorithm(self, model_version: int, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/tracking/algo_switch_cmd",
            "/cmd/tracking/algo_switch_cmd_ack",
            ("ret_code", "current_model_version"),
            timeout=timeout,
            model_version=int(model_version),
        )

    async def update_tracking_param(self, param_id: int, value: float, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/tracking/param_update_req",
            "/cmd/tracking/param_update_rsp",
            ("ret_code",),
            timeout=timeout,
            param_id=int(param_id),
            param_value=float(value),
        )

    # Modes of the robot's positioning service
    PNL_LOCALIZATION = 0     # VIO + (if enabled) relocalization against the saved map
    PNL_ONLINE_CALIBRATION = 1   # rewrites the IMU-camera calibration -- never send casually
    PNL_MAPPING = 2          # VIO reset, build a pose graph; leaving the mode saves the map
    PNL_STEREO_CHECK = 3     # stereo extrinsic check -- never send casually
    PNL_SELF_CALIBRATION = 4

    async def set_pnl_mode(self, pnl_mode: int, timeout: float = 3.0, *, allow_calibration: bool = False) -> dict[str, Any]:
        """Switch the positioning-service mode (0=LOCALIZATION, 2=MAPPING; 1/3/4 are calibration modes and are refused
        unless allow_calibration=True). Every switch resets the VIO: do it with the robot still.
        result_code: 0 ok, 1 invalid mode, 3 relocalization not enabled, 4 busy."""
        if int(pnl_mode) not in (self.PNL_LOCALIZATION, self.PNL_MAPPING) and not allow_calibration:
            raise ValueError(f"pnl_mode {pnl_mode} is a calibration mode; refusing (pass allow_calibration=True)")
        rsp = await self._bus.request(
            "/cmd/pnl/mode_ctrl_req",
            "/cmd/pnl/mode_ctrl_rsp",
            timeout=timeout,
            pnl_mode=int(pnl_mode),
        )
        return {
            "result_code": int(rsp.data.result_code),
            "previous_pnl_mode": int(getattr(rsp.data, "previous_pnl_mode", -1)),
            "current_pnl_mode": int(rsp.data.current_pnl_mode),
        }

    async def get_pnl_mode(self, timeout: float = 3.0) -> dict[str, Any]:
        """Read-only positioning-service mode query."""
        return await self._request_ints(
            "/cmd/pnl/mode_query_req", "/cmd/pnl/mode_query_rsp", ("result_code", "current_pnl_mode"), timeout=timeout
        )
