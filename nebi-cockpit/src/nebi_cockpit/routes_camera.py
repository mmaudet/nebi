"""Camera control and live-video REST routes (snapshot, MJPEG fallback)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import StreamingResponse

from nebi.domains.camera import PHOTO_REFUSAL_REASON, ZOOM_MAX_X, ZOOM_MIN_X
from nebi_cockpit.deps import ClientDep, ManagerDep
from nebi_cockpit.errors import error_responses
from nebi_cockpit.schemas import (
    EisBody,
    ProExposureBody,
    ProfileBody,
    StreamConfigBody,
    ToggleBody,
    TrajectoryPlayBody,
    ZoomBody,
)

video = APIRouter(prefix="/api/video", tags=["video"])
camera = APIRouter(prefix="/api/camera", tags=["camera"])

# --- Live video ---


@video.get("/snapshot.jpg")
async def api_video_snapshot(manager: ManagerDep) -> Response:
    """The latest frame of the live video, as a JPEG. 503 when there is none."""
    jpg = manager.video_hub.latest_jpeg
    if jpg is None:
        raise HTTPException(status_code=503, detail="No video frame available")
    return Response(content=jpg, media_type="image/jpeg")


@video.get("/mjpeg")
async def api_video_mjpeg(manager: ManagerDep) -> StreamingResponse:
    """The live video as MJPEG (`multipart/x-mixed-replace`), for a viewer that cannot use `/ws/video`."""
    manager.request_keyframe()
    return StreamingResponse(
        manager.video_hub.mjpeg_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


# --- Camera ---


@camera.post(
    "/photo",
    responses=error_responses("CAMERA_PHOTO_UNSUPPORTED"),
    description=f"Always refused. {PHOTO_REFUSAL_REASON} Whether an LZ100 acts on that command was not checked "
    "(https://github.com/mmaudet/nebi/issues/75). Use `/api/video/snapshot.jpg`, or record a clip.",
)
async def api_photo(client: ClientDep) -> dict[str, Any]:
    """Refuse a photo: `take_photo` always raises. The description of the route, in the API page, is made from the same
    `PHOTO_REFUSAL_REASON` as the error that it raises."""
    return {"ok": True, "seq": await client.camera.take_photo()}


@camera.post("/record/start", responses=error_responses("RECORD_START_REJECTED", "RECORD_STATE_UNCONFIRMED"))
async def api_rec_start(client: ClientDep) -> dict[str, Any]:
    """Start recording a video on the robot. The answer comes once the robot confirmed: `confirmed_by` is `rsp` for a reply that
    says the recording is on, which only a camera that declared `record_response_version` 2 gives, and `status` for what the
    camera reports. Any other reply keeps the wait for the camera status, and without it in time the error is
    `RECORD_STATE_UNCONFIRMED`."""
    return await client.camera.start_recording()


@camera.post("/record/stop", responses=error_responses("RECORD_STOP_REJECTED", "RECORD_STATE_UNCONFIRMED"))
async def api_rec_stop(client: ClientDep) -> dict[str, Any]:
    """Stop the recording. The answer is the one of `/api/camera/record/start`."""
    return await client.camera.stop_recording()


@camera.post("/highlight", responses=error_responses("CAMERA_NOT_RECORDING"))
async def api_highlight(client: ClientDep) -> dict[str, Any]:
    """Mark this moment in the running recording."""
    return {"ok": True, "seq": await client.camera.mark_highlight()}


@camera.post("/zoom")
async def api_zoom(body: ZoomBody, client: ClientDep) -> dict[str, Any]:
    """Set the digital zoom, from 1.0 to 2.0 in steps of 0.1. A value outside that range is brought back into it."""
    zoom_x = max(ZOOM_MIN_X, min(ZOOM_MAX_X, body.zoom_x))
    return {"ok": True, "seq": await client.camera.set_zoom(zoom_x), "zoom_x": zoom_x}


@camera.post("/eis")
async def api_eis(body: EisBody, client: ClientDep) -> dict[str, Any]:
    """Set how strong the image stabilization is. `"enabled": false` sends level 0, and some robots keep stabilizing all the same
    (https://github.com/Mondo-Robotics/Beni-SDK)."""
    return {"ok": True, "seq": await client.camera.set_eis(body.enabled, body.level)}


@camera.post("/horizon_lock", responses=error_responses("CAMERA_HORIZON_LOCK_UNSUPPORTED"))
async def api_horizon(body: ToggleBody, client: ClientDep) -> dict[str, Any]:
    """Always refused: the robot has no horizon lock (https://github.com/Mondo-Robotics/Beni-SDK)."""
    return {"ok": True, "seq": await client.camera.set_horizon_lock(body.enabled)}


@camera.post("/profile")
async def api_profile(body: ProfileBody, client: ClientDep) -> dict[str, Any]:
    """Choose the resolution and frame rate of the recordings: `camera_profiles` in `/api/catalog` lists them. The camera seems to
    refuse while it records, or while the pre-recording is on (assumption), and the answer does not say so."""
    return {"ok": True, "seq": await client.camera.set_profile(body.profile_id)}


@camera.post("/pro_exposure")
async def api_pro_exp(body: ProExposureBody, client: ClientDep) -> dict[str, Any]:
    """Set the exposure by hand, or give it back to the camera with `"pro_mode": false`."""
    return await client.camera.set_pro_exposure(
        pro_mode=body.pro_mode,
        shutter_ns=body.shutter_ns,
        iso=body.iso,
        wb_kelvin=body.wb_kelvin,
        ev_compensation=body.ev_compensation,
    )


@camera.post("/pre_record")
async def api_pre_rec(body: ToggleBody, client: ClientDep) -> dict[str, Any]:
    """Turn the camera's pre-recording on or off. nebi asks for 15 seconds of it."""
    return await client.camera.set_pre_record(body.enabled)


@camera.post("/stream")
async def api_stream_cfg(body: StreamConfigBody, client: ClientDep) -> dict[str, Any]:
    """Change the live video. Only the fields that are given count."""
    cam = client.camera
    if body.streaming is True:
        await cam.start_live_stream()
    elif body.streaming is False:
        await cam.stop_live_stream()
    if body.bitrate_kbps is not None:
        cam.set_stream_bitrate(body.bitrate_kbps)
    if body.fps is not None:
        cam.set_stream_fps(body.fps)
    if body.request_idr:
        cam.request_keyframe()
    return {"ok": True}


@camera.get("/trajectories")
async def api_trajectories(client: ClientDep) -> dict[str, Any]:
    """The trajectories that the robot can replay, each with its `id`, its `name` and its number of samples."""
    return {"trajectories": await client.camera.list_trajectory_replays()}


@camera.post("/trajectories/play", responses=error_responses("ROBOT_PAUSED"))
async def api_trajectory_play(body: TrajectoryPlayBody, client: ClientDep) -> dict[str, Any]:
    """Replay one of the trajectories of `/api/camera/trajectories`. It is refused while the emergency stop holds."""
    return {"ok": True, "seq": await client.camera.play_trajectory_replay(body.trajectory_id)}


@camera.post("/trajectories/stop")
async def api_trajectory_stop(client: ClientDep) -> dict[str, Any]:
    """Stop the replay."""
    return {"ok": True, "seq": await client.camera.stop_trajectory_replay()}


router = APIRouter()
router.include_router(video)
router.include_router(camera)
