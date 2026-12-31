"""Camera domain against the simulator, which mirrors the LZ110 firmware's camera behaviour.

Firmware facts the simulator encodes (see `nebi.domains.camera`): `unified_cmd` is dropped if it carries a
header, zoom is in tenths (10..20), there is no still-photo capture, highlights need an active recording, and
`record_req` uses action 1 = start / 2 = stop with a late stop reply (confirmed from camera status instead).
"""

from __future__ import annotations

import asyncio
import time

import pytest

from nebi import AsyncNebiClient
from nebi.domains.camera import PHOTO_REFUSAL_REASON, CameraController
from nebi.exceptions import NebiError
from nebi.sim.topics import dispatch_app_topic
from nebi.simulator import MockNebiRobot
from nebi.transport.zenoh_bus import HEADERLESS_TOPICS
from nebi.transport.zenoh_ucp import ZenohTopicBus
from nebi.types import CameraCmdType


async def _wait(cond, timeout: float = 2.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        await asyncio.sleep(0.05)
    return bool(cond())


def test_unified_cmd_is_headerless_and_dropped_with_header() -> None:
    assert "/cmd/camera/unified_cmd" in HEADERLESS_TOPICS
    assert "/cmd/camera/relative_trajectory_replay" in HEADERLESS_TOPICS
    from nebi.catalog.registry import CATALOG

    cls = CATALOG.get_proto_class("/cmd/camera/unified_cmd")
    assert cls is not None

    class _Robot:
        zoom_x = 1.0
        recording = False

    robot = _Robot()
    msg = cls()
    msg.data.cmd_type = int(CameraCmdType.ZOOM)
    msg.data.zoom_data = 15
    msg.header.seq_num = 7  # firmware drops this
    dispatch_app_topic(robot, "/cmd/camera/unified_cmd", msg, 7)  # type: ignore[arg-type]
    assert robot.zoom_x == 1.0
    msg.ClearField("header")
    dispatch_app_topic(robot, "/cmd/camera/unified_cmd", msg, 0)  # type: ignore[arg-type]
    assert robot.zoom_x == 1.5


def test_the_reason_for_refusing_a_photo_is_in_nebis_words_and_names_mondos_reference() -> None:
    assert PHOTO_REFUSAL_REASON == (
        "Mondo's reference lists the still-photo command as reserved and not yet active: the robot would neither take the photo "
        "nor report an error, so nebi does not send it."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [False, True])
async def test_a_photo_is_refused_with_that_reason_and_nothing_is_published(raw: bool) -> None:
    """Nobody has checked a photo request on an LZ100, so the refusal must not say that this robot's camera has no handler."""
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            published: list[str] = []
            robot.add_publish_listener(lambda topic, _msg: published.append(topic))
            with pytest.raises(NebiError) as exc_info:
                await robot.camera.take_photo(raw=raw)
            err = exc_info.value
            assert err.code == "CAMERA_PHOTO_UNSUPPORTED"
            assert err.recoverable is False
            assert err.details == {"raw_requested": raw}
            assert err.message == PHOTO_REFUSAL_REASON
            assert "no photo handler" not in err.message  # what an LZ110 did on V26.10.28 is not known of the LZ100
            assert "/api/video/snapshot.jpg" in err.hint
            assert published == []
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_camera_zoom_photo_highlight_and_recording() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            cam = robot.camera
            assert cam.photo_supported is False

            # Zoom: tenths on the wire, clamped to the firmware's 1.0..2.0x
            await cam.set_zoom(1.5)
            assert await _wait(lambda: sim.zoom_x == 1.5)
            assert await _wait(lambda: robot.telemetry.zoom_x == 1.5)
            await cam.set_zoom(4.0)
            assert await _wait(lambda: sim.zoom_x == 2.0)
            await cam.set_zoom(1.0)
            assert await _wait(lambda: sim.zoom_x == 1.0)

            # nebi sends no still-photo request: clear, LLM-friendly error
            with pytest.raises(NebiError) as exc:
                await cam.take_photo()
            assert exc.value.code == "CAMERA_PHOTO_UNSUPPORTED" and exc.value.hint and not exc.value.recoverable
            with pytest.raises(NebiError) as exc:
                await cam.set_horizon_lock(True)
            assert exc.value.code == "CAMERA_HORIZON_LOCK_UNSUPPORTED"

            # Highlight outside a recording is refused once camera status is known
            assert await _wait(lambda: cam._status_recording() is False)
            with pytest.raises(NebiError) as exc:
                await cam.mark_highlight()
            assert exc.value.code == "CAMERA_NOT_RECORDING"

            start = await cam.start_recording()
            assert start["recording"] is True and start["ret_code"] == 0
            assert sim.recording
            await asyncio.sleep(0.3)
            await cam.mark_highlight()
            assert await _wait(lambda: len(sim.rec_highlights) == 1)

            # Stop uses action=2; the simulated reply is late (like the robot), so status confirms it
            t0 = time.monotonic()
            stop = await cam.stop_recording()
            assert stop["recording"] is False and stop["confirmed_by"] == "status"
            assert time.monotonic() - t0 < 2.5
            assert not sim.recording
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_record_req_invalid_action_is_rejected() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            rsp = await robot.bus.request(
                "/cmd/camera/record_req", "/cmd/camera/record_rsp", timeout=2.0, action=0, request_id=1
            )
            assert int(rsp.data.ret_code) == 1  # action 0 is not "stop" on this firmware
            assert not sim.recording
    finally:
        await sim.stop()


def _camera_on_a_silent_bus() -> tuple[CameraController, ZenohTopicBus]:
    """A camera controller whose bus takes what it publishes and never hears back: no reply, no camera status."""

    class _Sess:
        def put(self, *_a: object, **_kw: object) -> None:
            pass

    bus = ZenohTopicBus(role="app")
    bus._session = _Sess()  # type: ignore[assignment]
    bus._loop = asyncio.get_running_loop()
    return CameraController(bus), bus


# What Mondo Robotics' reference says of a recording request that times out: the outcome is unknown, the robot may take up to
# 80 s to answer, and neither the request nor its opposite is sent again (https://github.com/Mondo-Robotics/Beni-SDK,
# `protocol-reference.en.md`, `/cmd/camera/record_req`).
UNCONFIRMED_HINT = (
    "The outcome is unknown: the robot may take up to 80 s to answer. Watch telemetry `recording` (camera status rec_state), "
    "and send nothing again until it is stable."
)


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["start", "stop"])
async def test_the_hint_of_an_unconfirmed_recording_says_the_outcome_is_unknown_and_to_send_nothing_again(verb: str) -> None:
    cam, _bus = _camera_on_a_silent_bus()
    with pytest.raises(NebiError) as exc_info:
        await getattr(cam, f"{verb}_recording")(timeout=0.3)
    assert exc_info.value.code == "RECORD_STATE_UNCONFIRMED"
    assert exc_info.value.hint == UNCONFIRMED_HINT


@pytest.mark.asyncio
async def test_late_record_reply_for_other_request_id_does_not_confirm() -> None:
    """Regression (H1): a late `record_rsp` from an earlier transaction (other request_id, no seq echo) must not
    confirm this one; without a matching reply or camera status the transaction stays unconfirmed."""
    from nebi.catalog.registry import CATALOG

    cam, bus = _camera_on_a_silent_bus()
    txn = asyncio.create_task(cam.stop_recording(timeout=0.6))
    await asyncio.sleep(0.05)
    cls = CATALOG.get_proto_class("/cmd/camera/record_rsp")
    assert cls is not None
    late = cls()
    late.data.ret_code = 0
    late.data.request_id = 12345  # not ours
    late.data.state = 1
    bus._dispatch_decoded("device/cmd/camera/record_rsp", "/cmd/camera/record_rsp", late.SerializeToString())
    with pytest.raises(NebiError) as exc_info:
        await txn
    assert exc_info.value.code == "RECORD_STATE_UNCONFIRMED"
