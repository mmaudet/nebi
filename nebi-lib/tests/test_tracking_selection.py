"""Target selection against the simulator: a target is selected by the position of its box (`request_mode` 0), as Mondo
Robotics' protocol reference documents it (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`).

Real LZ100 (firmware V26.11.19.01): a selection by position starts tracking within 0.5 s, target 0 included, and the
documented cancel (`start_tracking` 0, both coordinates 0) leaves the robot with no target (`tracking_id` 255). Selecting
target 0 by its id (`request_mode` 1) is acknowledged with `result` 0 but never starts tracking. The simulator does the same.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from PIL import Image

from nebi import AsyncNebiClient
from nebi.exceptions import NebiError
from nebi.sim.topics import TOPIC_HANDLERS
from nebi.simulator import MockNebiRobot

NO_TARGET = 255  # `/status/tracking/status` tracking_id while nothing is selected


async def _wait_until(predicate: Callable[[], object], timeout: float = 3.0) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(0.02)
    return True


def _box(target_id: int, cx: float, cy: float, kind: str = "person") -> dict[str, Any]:
    return {"id": target_id, "kind": kind, "cx": cx, "cy": cy, "w": 0.2, "h": 0.5}


@contextlib.asynccontextmanager
async def _connected(
    monkeypatch: pytest.MonkeyPatch, boxes: list[dict[str, Any]] | None = None
) -> AsyncIterator[tuple[MockNebiRobot, AsyncNebiClient]]:
    """A simulator and its client; with `boxes`, the simulator's camera sees exactly these detection boxes."""
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    if boxes is not None:

        def render(_sim_t: float) -> Image.Image:
            sim.latest_boxes = boxes
            return Image.new("RGB", (sim.video_width, sim.video_height))

        monkeypatch.setattr(sim, "render_fpv_frame", render)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            if boxes is not None:
                assert await _wait_until(lambda: len(robot.telemetry.targets) == len(boxes))
            yield sim, robot
    finally:
        await sim.stop()


@pytest.fixture()
def ctrl_cmds(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int, float, float, int]]:
    """`(selected_id, start_tracking, x, y, request_mode)` of every `/cmd/tracking/ctrl_cmd` the simulated robot gets."""
    seen: list[tuple[int, int, float, float, int]] = []
    handler, needs_data = TOPIC_HANDLERS["/cmd/tracking/ctrl_cmd"]

    def spy(robot: Any, d: Any, seq: int) -> None:
        seen.append(
            (int(d.selected_id), int(d.start_tracking), float(d.selected_pos_x), float(d.selected_pos_y), int(d.request_mode))
        )
        handler(robot, d, seq)

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/tracking/ctrl_cmd", (spy, needs_data))
    return seen


@pytest.mark.asyncio
async def test_a_target_is_selected_by_the_position_of_its_box_target_0_included(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55), _box(7, 0.70, 0.50)]) as (_sim, robot):
        ack = await robot.tracking.lock_target(0)
        assert ack["start_tracking"] == 1 and ack["selected_id"] == 0
        assert ctrl_cmds == [(0, 1, pytest.approx(0.30), pytest.approx(0.55), 0)]
        assert await _wait_until(lambda: robot.telemetry.tracking_active)
        assert robot.telemetry.locked_target_id == 0  # target 0 is a target, not "no target"

        await robot.tracking.lock_target(7)
        assert ctrl_cmds[-1] == (7, 1, pytest.approx(0.70), pytest.approx(0.50), 0)
        assert await _wait_until(lambda: robot.telemetry.locked_target_id == 7)


@pytest.mark.asyncio
async def test_a_target_the_telemetry_does_not_hold_is_an_error_not_a_guess(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55), _box(7, 0.70, 0.50)]) as (_sim, robot):
        with pytest.raises(NebiError) as exc:
            await robot.tracking.lock_target(99)
        assert exc.value.code == "TARGET_NOT_IN_VIEW"
        assert exc.value.details == {"target_id": 99, "in_view": [0, 7]}
        assert ctrl_cmds == []  # nothing was sent


@pytest.mark.asyncio
async def test_a_selection_by_a_point_picks_the_box_nearest_to_it(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55), _box(7, 0.70, 0.50)]) as (_sim, robot):
        await robot.tracking.lock_point(0.66, 0.5)
        assert await _wait_until(lambda: robot.telemetry.tracking_active and robot.telemetry.locked_target_id == 7)


@pytest.mark.asyncio
async def test_the_documented_cancel_keeps_the_target_id_and_zeroes_the_coordinates(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55), _box(7, 0.70, 0.50)]) as (_sim, robot):
        assert await _wait_until(lambda: "/status/tracking/status" in robot.telemetry.topic_ts)
        assert not robot.telemetry.tracking_active and robot.telemetry.locked_target_id == NO_TARGET

        await robot.tracking.lock_target(7)
        assert await _wait_until(lambda: robot.telemetry.tracking_active)
        await robot.tracking.unlock_target()
        assert ctrl_cmds[-1] == (7, 0, 0.0, 0.0, 0)
        assert await _wait_until(lambda: not robot.telemetry.tracking_active)
        assert robot.telemetry.locked_target_id == NO_TARGET  # no target left, as on the robot

        await robot.tracking.unlock_target()  # nothing is tracked any more: still a plain cancel
        assert ctrl_cmds[-1] == (0, 0, 0.0, 0.0, 0)


@pytest.mark.asyncio
async def test_the_simulator_acknowledges_a_selection_by_id_but_never_tracks(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55)]) as (_sim, robot):
        rsp = await robot.bus.request(
            "/cmd/tracking/ctrl_cmd",
            "/cmd/tracking/ctrl_cmd_ack",
            timeout=2.0,
            selected_id=0,
            start_tracking=1,
            selected_pos_x=0.0,
            selected_pos_y=0.0,
            request_mode=1,
        )
        assert int(rsp.data.result) == 0
        await asyncio.sleep(0.6)  # the robot starts tracking within 0.5 s of a selection by position
        assert not robot.telemetry.tracking_active and robot.telemetry.locked_target_id == NO_TARGET
