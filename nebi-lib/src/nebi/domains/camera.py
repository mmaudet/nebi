"""Camera capture, video recording, VT live streaming, zoom, EIS, horizon lock, pro exposure, and trajectory replay."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from typing import TYPE_CHECKING, Any, NoReturn

from nebi.catalog.registry import CATALOG, CameraProfileSpec
from nebi.domains._base import DomainController, decode_fixed_str, int_fields
from nebi.exceptions import NebiError, NebiRpcTimeoutError
from nebi.types import CameraCmdType

if TYPE_CHECKING:
    from collections.abc import Callable

    from nebi.transport.zenoh_ucp import ZenohTopicBus

logger = logging.getLogger(__name__)

_RECORD_ACK_FIELDS = ("ret_code", "state", "request_id")
_CAMERA_STATUS_TOPIC = "/status/camera/status"

RECORD_ACTION_START = 1  # camera service record txn: (action - 1) <= 1 accepted, 1 = start
RECORD_ACTION_STOP = 2  # 2 = stop (legacy trigger path maps "not start" to 2 as well)

# What a `ret_code` of 0 in `/cmd/camera/record_rsp` proves depends on the `record_response_version` that the camera declares in
# its status (https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/status/camera/status). Absent
# or 0: the camera predates the versions, and nothing says that its reply is more than an acknowledgement. 1: the camera only
# accepted the request, and the caller still has the older command to send. 2: the camera did the work, and its reply carries
# the state that it ended in. nebi has a path for version 2 alone.
RECORD_RESPONSE_VERSION_FINAL_STATE = 2
# The numbers of `state` in that reply: 0 idle, 1 starting, 2 recording, 3 stopping
# (https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/camera/record_rsp). With version 2,
# only where the action ends proves that it is done: 2 after a start, 0 after a stop. The two states in between prove nothing yet.
RECORD_STATE_IDLE = 0
RECORD_STATE_RECORDING = 2

ZOOM_MIN_X = 1.0  # camera service accepts zoom_data 10..20 (tenths)
ZOOM_MAX_X = 2.0

# Why `take_photo` refuses. It is written once: the message of the error is this text, and the cockpit's route says it too.
PHOTO_REFUSAL_REASON = (
    "Mondo's reference lists the still-photo command as reserved and not yet active: the robot would neither take the photo "
    "nor report an error, so nebi does not send it."
)


def _request_id_ms(bits: int) -> int:
    """Millisecond wall-clock request id truncated to `bits` (what the app sends)."""
    return int(time.time() * 1000) & ((1 << bits) - 1)


class CameraController(DomainController):
    """High-level async controller for Nebi's camera service and video transmission."""

    def __init__(self, bus: ZenohTopicBus, *, stop_holds: Callable[[], bool] | None = None) -> None:
        super().__init__(bus, stop_holds=stop_holds)
        self._rec_state = False
        self._status_at = 0.0
        self._record_version: int | None = None  # `record_response_version` of the latest status; None: it declared nothing
        self._unsub_status = bus.subscribe_topic(_CAMERA_STATUS_TOPIC, self._on_camera_status)

    def rebind(self, bus: ZenohTopicBus) -> None:
        self._unsub_status()
        super().rebind(bus)
        self._status_at = 0.0
        self._record_version = None
        self._unsub_status = bus.subscribe_topic(_CAMERA_STATUS_TOPIC, self._on_camera_status)

    @property
    def profiles(self) -> list[CameraProfileSpec]:
        return CATALOG.camera_profiles

    # --- Video Transmission ---

    async def query_stream_status(self, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/vt/status_req",
            "/cmd/vt/status_rsp",
            ("ready", "target_fps", "target_kbps", "target_resolution"),
            timeout=timeout,
            version=1,
        )

    async def start_live_stream(self, mode: int = 1, timeout: float = 2.0) -> dict[str, Any]:
        res = await self._request_ints(
            "/cmd/vt/set_mode_req", "/cmd/vt/set_mode_rsp", ("ret_code",), timeout=timeout, mode=int(mode)
        )
        self.request_keyframe()
        return res

    async def stop_live_stream(self, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/vt/set_mode_req", "/cmd/vt/set_mode_rsp", ("ret_code",), timeout=timeout, mode=0
        )

    async def reset_stream_connection(self, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/vt/reset_conn_req", "/cmd/vt/reset_conn_rsp", ("ret_code",), timeout=timeout
        )

    def request_keyframe(self) -> int:
        """Request immediate H.265 IDR keyframe on UCP Channel 1."""
        return self._bus.publish("/cmd/vt/req_iframe", version=1)

    def set_stream_bitrate(self, kbps: int) -> int:
        return self._bus.publish("/cmd/vt/set_bitrate_req", bitrate=int(kbps))

    def set_stream_fps(self, fps: int) -> int:
        return self._bus.publish("/cmd/vt/set_fps_req", fps=int(fps))

    def set_stream_resolution(self, resolution: int) -> int:
        return self._bus.publish("/cmd/vt/set_resolution_req", resolution=int(resolution))

    # --- Unified Camera Commands & Recording (camera service on the A3 camera SoC) ---
    #
    # Firmware facts (LZ110 V26.10.28):
    # * `/cmd/camera/unified_cmd` must be sent WITHOUT `header` and with all 16 data fields present: the robot's
    #   bridge rejects a header and any missing field, and then drops the message silently. The
    #   transport strips the header (`HEADERLESS_TOPICS`) and `normalize_proto_for_videotrans` fills every field.
    # * The camera acts on ZOOM (zoom_data in tenths, 10..20), HIGHLIGHT (only while recording),
    #   EIS level, RECORD_PROFILE, RAW dump and legacy record/exposure bits. It has no still-photo handler at all.
    # * `/cmd/camera/record_req` actions: 1 = start, 2 = stop (anything else -> ret_code 1). Start/stop run on worker
    #   threads; the robot allows the reply up to 80 s, so the reply may come late or not within our wait. We
    #   therefore also confirm the transition from `/status/camera/status` (`rec_state` / `recording_state`).

    @property
    def photo_supported(self) -> bool:
        """False: nebi sends no still-photo request (see `take_photo`)."""
        return False

    def _on_camera_status(self, _topic: str, msg: Any, _seq: int) -> None:
        d = msg.data
        self._rec_state = bool(int(d.rec_state) == 1 or int(d.recording_state) == 1)
        # The status says what the latest status says: one that leaves the field out declares nothing.
        self._record_version = int(d.record_response_version) if d.HasField("record_response_version") else None
        self._status_at = time.monotonic()

    def _reply_says_done(self, reply: Any, want_recording: bool) -> bool:
        """Whether a `record_rsp` with `ret_code` 0 says that the start or the stop is done.

        Only a camera that declared `record_response_version` 2 does the work before it answers, and then the `state` of its
        reply is where the work ended: `RECORD_STATE_RECORDING` after a start, `RECORD_STATE_IDLE` after a stop. A reply that
        leaves `state` out says nothing of it. Neither does the reply of a camera of version 1, which only took the request,
        or of one that declared nothing and may predate the versions.
        """
        if self._record_version != RECORD_RESPONSE_VERSION_FINAL_STATE or not reply.HasField("state"):
            return False
        return int(reply.state) == (RECORD_STATE_RECORDING if want_recording else RECORD_STATE_IDLE)

    def _note_rec_state(self, recording: bool) -> None:
        """Record a transition the camera just acknowledged (status messages may lag behind the reply)."""
        self._rec_state = recording
        self._status_at = time.monotonic()

    def _status_recording(self, max_age_s: float = 5.0) -> bool | None:
        """Recording flag from the latest camera status, or None if no fresh status was received."""
        if self._status_at <= 0.0 or time.monotonic() - self._status_at > max_age_s:
            return None
        return self._rec_state

    def _publish_unified(self, cmd_type: int, **fields: Any) -> int:
        """Publish one `CameraUnifiedCmd` (headerless; unset fields are sent as explicit zeros by the transport)."""
        return self._bus.publish("/cmd/camera/unified_cmd", cmd_type=int(cmd_type), **fields)

    async def take_photo(self, raw: bool = False) -> NoReturn:
        """Always raises `NebiError(CAMERA_PHOTO_UNSUPPORTED)`, with `PHOTO_REFUSAL_REASON` as its message.

        nebi sends no still-photo request. It would be `cmd_type` 0x0001 of `/cmd/camera/unified_cmd` (Mondo Robotics' reference,
        https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`), and nobody has checked it on an LZ100. Upstream's
        own reading of an LZ110 on V26.10.28, with no date, was that its camera has no still-photo handler (the "Firmware facts"
        comment above) and reports `cur_snap_width=0`. Grab a frame from the live video stream instead (cockpit:
        `GET /api/video/snapshot.jpg`) or record a short clip.
        """
        raise NebiError(
            "CAMERA_PHOTO_UNSUPPORTED",
            PHOTO_REFUSAL_REASON,
            stage="camera",
            recoverable=False,
            hint="Save a frame from the live video stream instead (cockpit: GET /api/video/snapshot.jpg), "
            "or record a short video with start_recording()/stop_recording().",
            details={"raw_requested": bool(raw)},
        )

    async def _record_txn(self, action: int, want_recording: bool, timeout: float) -> dict[str, Any]:
        """Send `record_req(action)` and return once the reply OR the camera status confirms the new state.

        A reply with `ret_code` 0 ends the call only when `_reply_says_done`: the camera declared `record_response_version` 2 and
        the `state` of its reply is the one that ends the action. Any other reply with `ret_code` 0 is not taken for a
        confirmation: the wait goes on for the camera status, and without it in time the call ends in `RECORD_STATE_UNCONFIRMED`.
        A `ret_code` other than 0 is handled as it always was.
        """
        was_recording = self._status_recording()
        request_id = _request_id_ms(48)
        sent_at = time.monotonic()
        req = asyncio.ensure_future(
            self._bus.request(
                "/cmd/camera/record_req",
                "/cmd/camera/record_rsp",
                timeout=timeout,
                action=int(action),
                request_id=request_id,
            )
        )
        verb = "start" if want_recording else "stop"
        replied = False  # the reply is read once, however long the wait for the camera status goes on
        # What a reply with `ret_code` 0 that did not end the call said: the version that the camera had declared, and the state
        # that the reply carried (None for either: left out). It goes into the details of `RECORD_STATE_UNCONFIRMED`.
        uncounted_reply: dict[str, int | None] = {}
        try:
            while True:
                if req.done() and not replied:
                    replied = True
                    exc = req.exception()
                    if exc is not None:
                        if not isinstance(exc, NebiRpcTimeoutError):
                            raise exc
                    else:
                        reply = req.result().data
                        ack = int_fields(reply, *_RECORD_ACK_FIELDS)
                        if ack["request_id"] != request_id:
                            # A late reply to an earlier record transaction (e.g. the previous start's): it says
                            # nothing about this one, so ignore it and wait for the camera status instead.
                            logger.debug("Ignoring record_rsp for request_id=%s (sent %s)", ack["request_id"], request_id)
                        elif ack["ret_code"] != 0:
                            if self._status_recording() is want_recording:  # e.g. already stopped
                                return {**ack, "recording": want_recording, "confirmed_by": "status"}
                            raise NebiError(
                                f"RECORD_{verb.upper()}_REJECTED",
                                f"The camera rejected the recording {verb} request (ret_code={ack['ret_code']}).",
                                stage="camera",
                                hint="Check storage (SD card / internal space) and that no other recording "
                                "transition is in progress, then retry.",
                                details={**ack, "action": action},
                            )
                        elif self._reply_says_done(reply, want_recording):
                            self._note_rec_state(want_recording)
                            return {**ack, "recording": want_recording, "confirmed_by": "rsp"}
                        else:
                            # The reply does not say that it is done (see `_reply_says_done`): the camera status decides, so
                            # `_note_rec_state` is not called
                            uncounted_reply = {
                                "record_response_version": self._record_version,
                                "reply_state": int(reply.state) if reply.HasField("state") else None,
                            }
                            logger.info(
                                "record_rsp for the %s has ret_code 0 and does not say that it is done "
                                "(record_response_version %s, state %s): waiting for the camera status",
                                verb,
                                uncounted_reply["record_response_version"],
                                uncounted_reply["reply_state"],
                            )
                if self._status_at > sent_at and self._rec_state is want_recording:
                    return {
                        "ret_code": 0,
                        # What nebi put here before #114 for this path (1 after a start, 0 after a stop), kept so that its
                        # callers get the same result. It is not a `RECORD_STATE_*` of a camera that answered: one that records
                        # is in `RECORD_STATE_RECORDING`, which is what the reply of a camera of version 2 carries.
                        "state": 1 if want_recording else 0,
                        "request_id": request_id,
                        "recording": want_recording,
                        "confirmed_by": "status",
                    }
                if time.monotonic() - sent_at > timeout:
                    break
                await asyncio.sleep(0.1)
        finally:
            if not req.done():
                req.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await req
        raise NebiError(
            "RECORD_STATE_UNCONFIRMED",
            f"Recording {verb} was sent but neither a reply nor the camera status confirmed it within {timeout:.1f}s.",
            stage="camera",
            # The unknown outcome and the 80 s come from Mondo's reference (`record_req`), which asks only that the request or its
            # opposite is not sent again automatically. The rest of the hint is nebi's own advice, decided on issue 75.
            hint="The outcome is unknown: the robot may take up to 80 s to answer. Watch telemetry `recording` "
            "(camera status rec_state), and send nothing again until it is stable.",
            # `record_response_version` and `reply_state` are there only when a reply with `ret_code` 0 came and was not taken
            # for a confirmation (see `uncounted_reply`)
            details={"action": action, "request_id": request_id, "was_recording": was_recording, **uncounted_reply},
        )

    async def start_recording(self, timeout: float = 6.0) -> dict[str, Any]:
        """Start MP4 recording on robot storage (`record_req action=1`), confirmed by reply or camera status.

        The reply confirms it only for a camera that declared `record_response_version` 2, when its `state` is 2 (recording);
        any other reply with `ret_code` 0 leaves the confirmation to the camera status (see `_record_txn`).

        Returns `{ret_code, state, request_id, recording: True, confirmed_by: "rsp"|"status"}`; raises
        `NebiError(RECORD_START_REJECTED | RECORD_STATE_UNCONFIRMED)` otherwise.
        """
        return await self._record_txn(RECORD_ACTION_START, True, timeout)

    async def stop_recording(self, timeout: float = 8.0) -> dict[str, Any]:
        """Stop MP4 recording (`record_req action=2`; action 0 is rejected by this firmware).

        The camera finalizes the file on a worker thread and often answers later than we wait (or not at all), so
        the stop is also confirmed from `/status/camera/status` going idle. The reply confirms it only for a camera that declared
        `record_response_version` 2, when its `state` is 0 (idle). Returns
        `{ret_code, state, request_id, recording: False, confirmed_by: "rsp"|"status"}`; raises
        `NebiError(RECORD_STOP_REJECTED | RECORD_STATE_UNCONFIRMED)` otherwise.
        """
        return await self._record_txn(RECORD_ACTION_STOP, False, timeout)

    async def mark_highlight(self) -> int:
        """Tag a highlight in the ACTIVE recording (`CameraCmdType.HIGHLIGHT_TAG`).

        The camera ignores highlights when not recording, so this raises `NebiError(CAMERA_NOT_RECORDING)` if the
        latest camera status says no recording is running.
        """
        if self._status_recording() is False:
            raise NebiError(
                "CAMERA_NOT_RECORDING",
                "Highlights can only be marked during a recording; the camera is not recording.",
                stage="camera",
                hint="Start a recording first (start_recording()), then mark highlights.",
            )
        return self._publish_unified(CameraCmdType.HIGHLIGHT_TAG, trigger_flags=1)

    async def set_zoom(self, zoom_x: float) -> int:
        """Set digital zoom, clamped to `ZOOM_MIN_X`..`ZOOM_MAX_X` (1.0x..2.0x) in 0.1 steps.

        Wire value: `zoom_data = round(zoom_x * 10)` (tenths; camera status reports the same unit, 10 = 1.0x). The
        camera ignores values outside 10..20.
        """
        z = float(zoom_x)
        if not math.isfinite(z):
            z = ZOOM_MIN_X
        zoom_data = max(round(ZOOM_MIN_X * 10), min(round(ZOOM_MAX_X * 10), round(z * 10.0)))
        return self._publish_unified(CameraCmdType.ZOOM, zoom_data=zoom_data)

    async def set_eis(self, enabled: bool, level: int = 1) -> int:
        """Set Electronic Image Stabilization level (`eis_level`: `0=off, 1=standard, 2=enhanced`).

        Note: the camera service keeps EIS always on and ignores `eis_enable`; only the level is applied.
        """
        return self._publish_unified(
            CameraCmdType.EIS,
            eis_enable=1 if enabled else 0,
            eis_level=int(level) if enabled else 0,
        )

    async def set_recording_audio(self, enabled: bool) -> int:
        """Enable or mute audio capture for subsequent MP4 recordings (`CameraCmdType.RECORD_AUDIO`, bit 11).

        Takes effect on the next recording; confirm state via `/status/mic/status` (`record_audio_enabled`).
        """
        return self._publish_unified(CameraCmdType.RECORD_AUDIO, reserved=1 if enabled else 0)

    async def set_horizon_lock(self, enabled: bool) -> int:
        """Horizon lock is NOT implemented by this firmware's camera pipeline: raises `CAMERA_HORIZON_LOCK_UNSUPPORTED`."""
        raise NebiError(
            "CAMERA_HORIZON_LOCK_UNSUPPORTED",
            "Horizon lock is not supported by this robot firmware (the camera logs it as 'not yet supported').",
            stage="camera",
            recoverable=False,
            hint="EIS stays on automatically; use set_eis(level=...) to adjust stabilization.",
            details={"requested": bool(enabled)},
        )

    async def set_profile(self, profile_id: int) -> int:
        """Switch sensor/recording profile (ids in `nebi.catalog.camera_profiles`).

        The camera service rejects the switch while recording or while pre-record is enabled.
        """
        self._bus.publish("/cmd/camera/config_switch_cmd", profile_id=int(profile_id))
        return self._publish_unified(CameraCmdType.RECORD_PROFILE, record_profile_id=int(profile_id))

    async def set_pro_exposure(
        self,
        *,
        pro_mode: bool = True,
        shutter_ns: int = 0,
        iso: int = 0,
        wb_kelvin: int = 5500,
        ev_compensation: float = 0.0,
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        """Configure manual Pro exposure controls via `CaptureControlsSetReq` (the camera's current API).

        The legacy `CameraUnifiedCmd` PRO_EXPOSURE bit is deliberately not sent: it applies index-based exposure
        fields, which would all be zero here.
        """
        rsp = await self._bus.request(
            "/cmd/camera/capture_controls_set_req",
            "/cmd/camera/capture_controls_set_rsp",
            timeout=timeout,
            update_mask=0x1F,
            is_pro_mode=bool(pro_mode),
            shutter_mode=1 if (pro_mode and shutter_ns > 0) else 0,
            shutter_ns=int(shutter_ns),
            iso_mode=1 if (pro_mode and iso > 0) else 0,
            iso=int(iso),
            wb_mode=1 if (pro_mode and wb_kelvin > 0) else 0,
            wb_kelvin=int(wb_kelvin),
            ev_compensation=float(ev_compensation),
        )
        return int_fields(rsp.data, "result", "applied_mask")

    async def set_pre_record(self, enabled: bool, duration_s: int = 15, timeout: float = 2.0) -> dict[str, Any]:
        return await self._request_ints(
            "/cmd/camera/pre_record_set_req",
            "/cmd/camera/pre_record_set_rsp",
            ("error_code",),
            timeout=timeout,
            enabled=1 if enabled else 0,
            duration_s=int(duration_s),
        )

    async def set_snapback(self, enabled: bool, manual_capture: bool = True) -> int:
        return self._bus.publish(
            "/cmd/snapback/capture_control",
            enabled=1 if enabled else 0,
            manual_capture_enabled=1 if manual_capture else 0,
            capture_version=1,
        )

    # --- Relative Trajectory Replay ---

    async def list_trajectory_replays(self, timeout: float = 2.0) -> list[dict[str, Any]]:
        rsp = await self._bus.request(
            "/cmd/camera/relative_trajectory_replay_catalog_query_req",
            "/cmd/camera/relative_trajectory_replay_catalog_query_rsp",
            timeout=timeout,
            version=1,
            client_request_id=_request_id_ms(32),
        )
        items: list[dict[str, Any]] = []
        for desc in rsp.data.descriptors:
            tid = decode_fixed_str(desc.id, desc.id_len)
            name = decode_fixed_str(desc.name, desc.name_len)
            items.append({"id": tid, "name": name, "sample_count": int(desc.sample_count)})
        return items

    async def play_trajectory_replay(self, trajectory_id: str) -> int:
        """Replay a trajectory of the camera. Refused with `ROBOT_PAUSED` while an emergency stop holds: nobody knows whether a
        replay moves more than the camera."""
        self._refuse_while_paused("replay a camera trajectory")
        raw_id = trajectory_id.encode("utf-8")
        return self._bus.publish(
            "/cmd/camera/relative_trajectory_replay",
            version=1,
            action=1,
            trajectory_id_len=len(raw_id),
            trajectory_id=raw_id,
            client_request_id=_request_id_ms(32),
        )

    async def stop_trajectory_replay(self) -> int:
        return self._bus.publish(
            "/cmd/camera/relative_trajectory_replay",
            version=1,
            action=2,
            trajectory_id_len=0,
            trajectory_id=b"",
            client_request_id=_request_id_ms(32),
        )
