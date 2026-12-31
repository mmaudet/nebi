"""A reply to a recording request ends the call only as version 2 of the camera's reply says.

See https://github.com/mmaudet/nebi/issues/114. Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK,
`protocol-reference.en.md`) gives the `ret_code` 0 of `/cmd/camera/record_rsp` a meaning that depends on the
`record_response_version` that the camera declares in its status. At version 2 the action is done, and a start needs the
`state` 2 and a stop the `state` 0. At version 1 the request was only admitted, and a camera that declares nothing is a
legacy one. nebi has no path for version 1 and sends no legacy command.

The tests that read the decision hand-build the camera status and the reply, on a bus that takes what it publishes and never
answers, with the request id fixed. The simulator tests run the whole path.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest

from nebi import AsyncNebiClient
from nebi.catalog.registry import CATALOG
from nebi.domains.camera import CameraController
from nebi.exceptions import NebiError
from nebi.sim import topics as sim_topics
from nebi.simulator import MockNebiRobot
from nebi.transport.zenoh_ucp import ZenohTopicBus
from nebi.types import CameraCmdType

CAMERA_STATUS = "/status/camera/status"
RECORD_RSP = "/cmd/camera/record_rsp"
REQUEST_ID = 4242
ACTION = {"start": 1, "stop": 2}


@pytest.fixture(autouse=True)
def the_request_id_is_known(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nebi.domains.camera._request_id_ms", lambda _bits: REQUEST_ID)


def a_bus_that_never_answers() -> ZenohTopicBus:
    class _Sess:
        def put(self, *_a: object, **_kw: object) -> None:
            pass

    bus = ZenohTopicBus(role="app")
    bus._session = _Sess()  # type: ignore[assignment]
    bus._loop = asyncio.get_running_loop()
    return bus


def camera_on_a_silent_bus() -> tuple[CameraController, ZenohTopicBus]:
    bus = a_bus_that_never_answers()
    return CameraController(bus), bus


def hear(bus: ZenohTopicBus, topic: str, **fields: int | None) -> None:
    """Deliver a message of the schema that sets only the given fields (None: left out), as a robot that sends only those."""
    cls = CATALOG.get_proto_class(topic)
    assert cls is not None
    message = cls()
    message.data.SetInParent()
    for name, value in fields.items():
        if value is not None:
            setattr(message.data, name, value)
    bus._dispatch_decoded(f"device{topic}", topic, message.SerializeToString())


def reply(bus: ZenohTopicBus, verb: str, *, state: int | None, ret_code: int = 0) -> None:
    hear(bus, RECORD_RSP, action=ACTION[verb], request_id=REQUEST_ID, ret_code=ret_code, state=state)


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        await asyncio.sleep(0.02)


# What the camera declared in its status, the state of its reply, and whether that reply ends the call.
SAYS_DONE = [
    ("start", 2, 2, True),
    ("stop", 2, 0, True),
]
DOES_NOT_SAY_DONE = [
    # a camera that declares nothing, version 0, version 1 and a version that the reference does not define: the right state
    # in the reply does not make it a confirmation
    ("start", None, 2, False),
    ("start", 0, 2, False),
    ("start", 1, 2, False),
    ("start", 3, 2, False),
    ("stop", None, 0, False),
    ("stop", 0, 0, False),
    ("stop", 1, 0, False),
    ("stop", 3, 0, False),
    # version 2 with a state that does not end the action: starting, stopping, the other end, and a reply without a state
    ("start", 2, 1, False),
    ("start", 2, 3, False),
    ("start", 2, 0, False),
    ("start", 2, None, False),
    ("stop", 2, 1, False),
    ("stop", 2, 3, False),
    ("stop", 2, 2, False),
    ("stop", 2, None, False),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("verb", "declared", "state", "ends_by_reply"), SAYS_DONE + DOES_NOT_SAY_DONE)
async def test_a_reply_with_ret_code_0_ends_the_call_only_as_version_2_says(
    verb: str, declared: int | None, state: int | None, ends_by_reply: bool
) -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=1 if verb == "stop" else 0, record_response_version=declared)
    call = asyncio.create_task(getattr(cam, f"{verb}_recording")(timeout=0.3))
    await asyncio.sleep(0.05)

    reply(bus, verb, state=state)

    if ends_by_reply:
        result = await call
        assert result == {
            "ret_code": 0,
            "state": state,
            "request_id": REQUEST_ID,
            "recording": verb == "start",
            "confirmed_by": "rsp",
        }
        return
    with pytest.raises(NebiError) as raised:
        await call
    assert raised.value.code == "RECORD_STATE_UNCONFIRMED"
    # the error says what the camera declared and what the reply said, so that someone who reads it can tell why
    assert raised.value.details == {
        "action": ACTION[verb],
        "request_id": REQUEST_ID,
        "was_recording": verb == "stop",
        "record_response_version": declared,
        "reply_state": state,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("verb", ["start", "stop"])
async def test_a_camera_that_does_not_answer_leaves_the_details_of_the_error_as_they_were(verb: str) -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=1 if verb == "stop" else 0, record_response_version=2)

    with pytest.raises(NebiError) as raised:
        await getattr(cam, f"{verb}_recording")(timeout=0.3)

    assert raised.value.code == "RECORD_STATE_UNCONFIRMED"
    assert raised.value.details == {"action": ACTION[verb], "request_id": REQUEST_ID, "was_recording": verb == "stop"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verb", "declared", "state"),
    [
        ("start", None, 2),
        ("start", 1, 2),
        ("start", 2, 1),
        ("stop", None, 0),
        ("stop", 1, 0),
        ("stop", 2, 3),
    ],
)
async def test_a_status_that_shows_the_wanted_state_ends_the_wait_after_a_reply_that_did_not_say_done(
    verb: str, declared: int | None, state: int | None
) -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=1 if verb == "stop" else 0, record_response_version=declared)
    call = asyncio.create_task(getattr(cam, f"{verb}_recording")(timeout=3.0))
    await asyncio.sleep(0.05)
    reply(bus, verb, state=state)
    await asyncio.sleep(0.25)  # the reply did not end the call
    assert not call.done()

    hear(bus, CAMERA_STATUS, rec_state=1 if verb == "start" else 0, record_response_version=declared)

    result = await call
    assert result["confirmed_by"] == "status" and result["recording"] is (verb == "start") and result["ret_code"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("verb", "declared", "state", "highlight_accepted"),
    [
        ("start", 2, 2, True),  # the reply ended the call: the camera is taken to be recording
        ("start", None, 2, False),  # it did not: the camera has not been seen recording, and a highlight needs a recording
        ("start", 1, 2, False),
        ("start", 2, 1, False),
        ("stop", 2, 0, False),  # the reply ended the call: the camera is taken to be idle
        ("stop", None, 0, True),  # it did not: the camera was seen recording, and nothing says that it stopped
        ("stop", 1, 0, True),
        ("stop", 2, 3, True),
    ],
)
async def test_a_reply_that_does_not_end_the_call_leaves_what_the_camera_status_said(
    verb: str, declared: int | None, state: int, highlight_accepted: bool
) -> None:
    """Whether a highlight is accepted shows what nebi takes the camera to be doing: it is refused when it is not recording."""
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=1 if verb == "stop" else 0, record_response_version=declared)
    call = asyncio.create_task(getattr(cam, f"{verb}_recording")(timeout=0.3))
    await asyncio.sleep(0.05)
    reply(bus, verb, state=state)
    try:
        await call
    except NebiError as error:
        assert error.code == "RECORD_STATE_UNCONFIRMED"

    if highlight_accepted:
        assert isinstance(await cam.mark_highlight(), int)
    else:
        with pytest.raises(NebiError) as refused:
            await cam.mark_highlight()
        assert refused.value.code == "CAMERA_NOT_RECORDING"


@pytest.mark.asyncio
async def test_a_status_that_leaves_the_version_out_declares_nothing() -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=0, record_response_version=2)
    hear(bus, CAMERA_STATUS, rec_state=0)  # the latest status decides
    call = asyncio.create_task(cam.start_recording(timeout=0.4))
    await asyncio.sleep(0.05)

    reply(bus, "start", state=2)

    with pytest.raises(NebiError) as raised:
        await call
    assert raised.value.code == "RECORD_STATE_UNCONFIRMED"
    assert raised.value.details["record_response_version"] is None


@pytest.mark.asyncio
async def test_a_camera_that_is_given_another_bus_declares_nothing_until_that_bus_hears_a_status() -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=0, record_response_version=2)
    other_bus = a_bus_that_never_answers()
    cam.rebind(other_bus)
    call = asyncio.create_task(cam.start_recording(timeout=0.4))
    await asyncio.sleep(0.05)

    reply(other_bus, "start", state=2)

    with pytest.raises(NebiError) as raised:
        await call
    assert raised.value.code == "RECORD_STATE_UNCONFIRMED"
    assert raised.value.details["record_response_version"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("ret_code", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12])
@pytest.mark.parametrize("declared", [None, 1, 2])
async def test_a_ret_code_other_than_0_is_refused_whatever_the_version_and_the_state_as_before(
    declared: int | None, ret_code: int
) -> None:
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=0, record_response_version=declared)
    call = asyncio.create_task(cam.start_recording(timeout=2.0))
    await asyncio.sleep(0.05)

    reply(bus, "start", state=2, ret_code=ret_code)

    with pytest.raises(NebiError) as raised:
        await call
    assert raised.value.code == "RECORD_START_REJECTED"
    assert raised.value.details["ret_code"] == ret_code and raised.value.details["action"] == 1


@pytest.mark.asyncio
async def test_a_stop_that_the_camera_refuses_because_it_is_idle_is_still_taken_as_done_by_the_status() -> None:
    """The state conflict of a stop on a camera that is not recording: the status already shows what the stop wanted."""
    cam, bus = camera_on_a_silent_bus()
    hear(bus, CAMERA_STATUS, rec_state=0, record_response_version=2)
    call = asyncio.create_task(cam.stop_recording(timeout=2.0))
    await asyncio.sleep(0.05)

    reply(bus, "stop", state=0, ret_code=2)

    result = await call
    assert result["confirmed_by"] == "status" and result["recording"] is False and result["ret_code"] == 2


# --- the simulator -------------------------------------------------------------------------------------------------------


async def camera_that_declares(robot: AsyncNebiClient, version: int | None) -> None:
    """Wait until the client has heard a camera status of the simulator, and check that it declares `version` (None: nothing)."""
    seen: list[Any] = []
    robot.bus.subscribe_topic(CAMERA_STATUS, lambda _topic, msg, _seq: seen.append(msg.data))
    await wait_until(lambda: seen and robot.camera._status_recording() is False)
    assert seen[-1].HasField("record_response_version") is (version is not None)
    if version is not None:
        assert seen[-1].record_response_version == version


@pytest.mark.asyncio
async def test_the_simulator_declares_version_2_and_answers_with_the_state_that_it_is_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sim_topics, "_RECORD_STOP_RSP_DELAY_S", 0.0)
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            await camera_that_declares(robot, 2)

            started = await robot.bus.request(
                "/cmd/camera/record_req", "/cmd/camera/record_rsp", timeout=2.0, action=1, request_id=7
            )
            assert (int(started.data.ret_code), int(started.data.state), int(started.data.request_id)) == (0, 2, 7)
            assert sim.recording

            stopped = await robot.bus.request(
                "/cmd/camera/record_req", "/cmd/camera/record_rsp", timeout=2.0, action=2, request_id=8
            )
            assert (int(stopped.data.ret_code), int(stopped.data.state), int(stopped.data.request_id)) == (0, 0, 8)
            assert not sim.recording
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_on_the_simulator_a_start_and_a_stop_end_with_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sim_topics, "_RECORD_STOP_RSP_DELAY_S", 0.0)
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            await camera_that_declares(robot, 2)

            started = await robot.camera.start_recording()
            assert (started["confirmed_by"], started["state"], started["recording"]) == ("rsp", 2, True)
            assert sim.recording

            stopped = await robot.camera.stop_recording()
            assert (stopped["confirmed_by"], stopped["state"], stopped["recording"]) == ("rsp", 0, False)
            assert not sim.recording
    finally:
        await sim.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [None, 0, 1])
async def test_on_a_camera_that_does_not_declare_version_2_the_status_ends_the_call_and_no_legacy_command_is_sent(
    monkeypatch: pytest.MonkeyPatch, version: int | None
) -> None:
    """The simulator records on the request alone, whatever it declares, so the status shows the recording. A real camera of
    version 1 would wait for the legacy command (`CameraCmdType.RECORD_INTENT`), which nebi does not send: it has no path for
    that version, and this test says so."""
    monkeypatch.setattr(sim_topics, "_RECORD_STOP_RSP_DELAY_S", 0.0)
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    sim.record_response_version = version
    received: list[tuple[str, Any]] = []
    await sim.start()
    try:
        sim.bus.subscribe_all(lambda topic, msg, _seq: received.append((topic, msg)))
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            await camera_that_declares(robot, version)

            # The `state` of a result that the status ends is nebi's own, 1 and 0, as it was before #114 (see `_record_txn`)
            started = await robot.camera.start_recording()
            assert (started["confirmed_by"], started["state"], started["recording"]) == ("status", 1, True)

            stopped = await robot.camera.stop_recording()
            assert (stopped["confirmed_by"], stopped["state"], stopped["recording"]) == ("status", 0, False)
        topics = [topic for topic, _msg in received]
        assert sum(topic.endswith("/cmd/camera/record_req") for topic in topics) == 2, "the simulator heard both requests"
        legacy = [
            msg
            for topic, msg in received
            if topic.endswith("/cmd/camera/unified_cmd") and int(msg.data.cmd_type) & CameraCmdType.RECORD_INTENT
        ]
        assert legacy == []
    finally:
        await sim.stop()
