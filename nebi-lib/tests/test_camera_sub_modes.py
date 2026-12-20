"""Camera sub-modes against the simulator: the numbers of Mondo Robotics' protocol reference (Manual 0, Spotlight 1,
Follow 2), and a sub-mode change that counts only when the acknowledgement reports the sub-mode that was asked for.

Reference: https://github.com/Mondo-Robotics/Beni-SDK (`protocol-reference.en.md`). Real LZ100 (firmware V26.11.19.01),
https://github.com/mmaudet/nebi/issues/10: Spotlight sent as 1 is acknowledged with `current_sub_mode` 1 and held; sent as 5,
nebi's former number, it is acknowledged with `result_code` 0 and `current_sub_mode` 0 and the robot stays in Manual. 5 is the
only undefined number that was tried, so the library sends no undefined number at all. The simulator acknowledges and ignores
5 like the robot; what it does with the other undefined numbers is its own choice.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import operator
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import pytest

import nebi
from nebi import AsyncNebiClient, CameraSubMode, MissionId
from nebi.domains._mission import request_mission, require_applied
from nebi.exceptions import NebiError, NebiFollowUnavailableError
from nebi.sim.topics import TOPIC_HANDLERS
from nebi.simulator import MockNebiRobot

RETIRED_NAMES = ["FOLLOW_TRAIL", "FOLLOW_PARALLEL", "FOLLOW_LEAD", "FOLLOW_ORBIT"]
CAMERA = int(MissionId.CAMERA)


async def _wait_until(predicate: Callable[[], object], timeout: float = 3.0) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(0.02)
    return True


@contextlib.asynccontextmanager
async def _connected() -> AsyncIterator[tuple[MockNebiRobot, AsyncNebiClient]]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            yield sim, robot
    finally:
        await sim.stop()


@pytest.fixture()
def mission_requests(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int, bytes]]:
    """`(mission_id, sub_mode, mode_params)` of every `/cmd/mission/request` that reaches the simulated robot."""
    seen: list[tuple[int, int, bytes]] = []
    handler, needs_data = TOPIC_HANDLERS["/cmd/mission/request"]

    def spy(robot: Any, d: Any, seq: int) -> None:
        seen.append((int(d.mission_id), int(d.sub_mode), bytes(d.mode_params)))
        handler(robot, d, seq)

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/mission/request", (spy, needs_data))
    return seen


def test_camera_sub_modes_are_numbered_like_the_robot() -> None:
    assert {m.name: int(m) for m in CameraSubMode} == {"MANUAL": 0, "SPOTLIGHT": 1, "FOLLOW": 2, "EGO_INTERACTION": 6}
    assert CameraSubMode(1).name == "SPOTLIGHT"
    assert CameraSubMode(2).name == "FOLLOW"
    with pytest.raises(ValueError):
        CameraSubMode(5)  # nebi's former number for Spotlight: the reference defines no sub-mode 5


@pytest.mark.parametrize("name", RETIRED_NAMES)
def test_a_retired_follow_name_stays_importable_but_never_becomes_a_number(name: str) -> None:
    retired = getattr(CameraSubMode, name)
    assert retired not in list(CameraSubMode)
    assert retired != CameraSubMode.SPOTLIGHT and retired != CameraSubMode.FOLLOW
    for to_number in (int, operator.index):
        with pytest.raises(NebiError) as exc:
            to_number(retired)
        assert exc.value.code == "FOLLOW_NOT_AVAILABLE"
        assert name in exc.value.message
        assert "numbering" in exc.value.message and "ticket" not in exc.value.message


def test_the_follow_error_speaks_to_whoever_asked_for_follow() -> None:
    err = NebiFollowUnavailableError()
    assert err.code == "FOLLOW_NOT_AVAILABLE"
    assert err.message.startswith("Follow is not available yet: it drives the robot")
    assert "ticket" not in err.message and "numbering" not in err.message and err.details == {}
    old = NebiFollowUnavailableError("FOLLOW_ORBIT")  # the sentence about the old name only when an old name was used
    assert old.message.endswith(err.message) and "FOLLOW_ORBIT" in old.message and "numbering" in old.message


def test_the_follow_error_is_exported_like_its_siblings() -> None:
    assert nebi.NebiFollowUnavailableError is NebiFollowUnavailableError
    assert "NebiFollowUnavailableError" in nebi.__all__


@pytest.mark.asyncio
async def test_spotlight_is_sent_as_sub_mode_1_with_nine_zero_bytes(mission_requests: list[tuple[int, int, bytes]]) -> None:
    async with _connected() as (_sim, robot):
        ack = await robot.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT, distance_m=2.0)
        assert ack["result_code"] == 0 and ack["current_sub_mode"] == 1
        assert mission_requests == [(CAMERA, 1, bytes(9))]  # a follow distance means nothing to Spotlight

        assert await _wait_until(lambda: robot.telemetry.sub_mode == 1)
        assert robot.telemetry.sub_mode_name == "SPOTLIGHT"

        await robot.motion.start_manual_camera_mode()
        assert await _wait_until(lambda: robot.telemetry.sub_mode_name == "MANUAL")


@pytest.mark.asyncio
async def test_nothing_sends_a_follow_while_it_is_not_offered(mission_requests: list[tuple[int, int, bytes]]) -> None:
    async with _connected() as (_sim, robot):
        asked: list[Callable[[], Any]] = [
            lambda: robot.tracking.set_follow_mode(CameraSubMode.FOLLOW),
            lambda: robot.tracking.set_follow_mode(2),
            lambda: robot.tracking.set_follow_mode(CameraSubMode.FOLLOW, distance_m=2.0, parallel=True),
            lambda: robot.motion.set_mission(MissionId.CAMERA, int(CameraSubMode.FOLLOW)),
            *[(lambda name=name: robot.tracking.set_follow_mode(getattr(CameraSubMode, name))) for name in RETIRED_NAMES],
            *[
                (lambda name=name: robot.motion.set_mission(MissionId.CAMERA, getattr(CameraSubMode, name)))
                for name in RETIRED_NAMES
            ],
        ]
        for ask in asked:
            with pytest.raises(NebiError) as exc:
                await ask()
            assert exc.value.code == "FOLLOW_NOT_AVAILABLE"
        assert mission_requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("number", [3, 4, 5, 7, 255, -1])
async def test_a_camera_sub_mode_nobody_knows_is_refused_before_it_is_sent(
    number: int, mission_requests: list[tuple[int, int, bytes]]
) -> None:
    # nebi's old 3, 4 and 5 meant Lead, Orbit and Spotlight; nobody knows what a firmware does with another number
    async with _connected() as (_sim, robot):
        for ask in (
            lambda: robot.tracking.set_follow_mode(number),
            lambda: robot.motion.set_mission(MissionId.CAMERA, number),
        ):
            with pytest.raises(NebiError) as exc:
                await ask()
            assert exc.value.code == "UNKNOWN_SUB_MODE" and str(number) in exc.value.message
        assert mission_requests == []


@pytest.mark.asyncio
async def test_only_the_camera_mission_has_its_sub_modes_checked() -> None:
    class Bus:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def request(self, _topic: str, _ack: str, *, timeout: float, **fields: Any) -> Any:
            self.sent.append(fields)
            ack = {"result_code": 0, "current_mission_id": fields["mission_id"], "current_sub_mode": fields["sub_mode"]}
            return SimpleNamespace(data=SimpleNamespace(HasField=lambda _name: False, **ack))

    bus = Bus()
    await request_mission(bus, int(MissionId.PET), 5)  # 5 is another mission's sub-mode, not a camera one
    assert [(f["mission_id"], f["sub_mode"]) for f in bus.sent] == [(int(MissionId.PET), 5)]


@pytest.mark.asyncio
async def test_the_simulator_acknowledges_sub_mode_5_and_stays_in_manual() -> None:
    async with _connected() as (sim, robot):
        # on the bus, since the library no longer sends it
        rsp = await robot.bus.request(
            "/cmd/mission/request", "/cmd/mission/request_ack", timeout=2.0, version=1, mission_id=CAMERA, sub_mode=5
        )
        assert (int(rsp.data.result_code), int(rsp.data.current_sub_mode)) == (0, 0)
        assert sim.mission_id == CAMERA and sim.sub_mode == int(CameraSubMode.MANUAL)


@pytest.fixture()
def robot_that_enters_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A simulated robot that acknowledges every mission request with the sub-mode it is already in."""

    def handler(robot: Any, _d: Any, seq: int) -> None:
        robot.bus.publish(
            "/cmd/mission/request_ack",
            seq_num=seq,
            result_code=0,
            current_mission_id=robot.mission_id,
            current_sub_mode=robot.sub_mode,
        )

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/mission/request", (handler, True))


@pytest.mark.asyncio
async def test_a_robot_that_does_not_enter_spotlight_is_an_error(robot_that_enters_nothing: None) -> None:
    async with _connected() as (sim, robot):
        for ask in (
            lambda: robot.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT),
            lambda: robot.motion.set_mission(MissionId.CAMERA, int(CameraSubMode.SPOTLIGHT)),
        ):
            with pytest.raises(NebiError) as exc:
                await ask()
            assert exc.value.code == "SUB_MODE_NOT_APPLIED"
            # the acknowledgement is part of the error: accepted (0), but the robot is still in Manual
            assert exc.value.details["result_code"] == 0 and exc.value.details["current_sub_mode"] == 0
        assert sim.mission_id == CAMERA and sim.sub_mode == int(CameraSubMode.MANUAL)


@pytest.mark.parametrize(
    ("ack", "code"),
    [
        ({"result_code": 0, "current_mission_id": 1, "current_sub_mode": 1}, None),
        ({"result_code": 0, "current_mission_id": 1, "current_sub_mode": 0}, "SUB_MODE_NOT_APPLIED"),
        ({"result_code": 0, "current_mission_id": 3, "current_sub_mode": 1}, "SUB_MODE_NOT_APPLIED"),
        ({"result_code": 2, "current_mission_id": 1, "current_sub_mode": 1}, "MISSION_REJECTED"),
    ],
)
def test_a_mission_ack_counts_only_when_it_shows_the_requested_sub_mode(ack: dict[str, int], code: str | None) -> None:
    if code is None:
        assert require_applied(ack, CAMERA, 1) == ack
        return
    with pytest.raises(NebiError) as exc:
        require_applied(ack, CAMERA, 1)
    assert exc.value.code == code and exc.value.details == ack


@pytest.mark.asyncio
async def test_spotlight_turns_the_camera_but_does_not_drive() -> None:
    async with _connected() as (sim, robot):
        await robot.tracking.lock_point(0.5, 0.5)
        await robot.tracking.set_follow_mode(CameraSubMode.SPOTLIGHT)
        await asyncio.sleep(1.2)  # the person stands about 3 m away: a follow would have driven the robot about a metre
        assert math.hypot(sim.pos_x, sim.pos_y) < 0.05
        assert robot.telemetry.sub_mode_name == "SPOTLIGHT"
