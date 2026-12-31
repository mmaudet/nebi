"""Target selection against the simulator: a target is selected by the position of its box (`request_mode` 0), as Mondo
Robotics' protocol reference documents it (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`).

Real LZ100 (firmware V26.11.19.01), https://github.com/mmaudet/nebi/issues/10: a selection by position starts tracking
within 0.5 s, and the documented cancel (`start_tracking` 0, both coordinates 0) leaves the robot with no target
(`tracking_id` 255). Selecting target 0 by its id (`request_mode` 1) is acknowledged with `result` 0 but never starts
tracking; no other id was tried by id. What the simulator does beyond that is its own choice: it starts tracking 0.3 s after a
selection, and it tracks the person (101) when a selection finds no box in view.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from collections.abc import AsyncIterator, Callable
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from nebi import AsyncNebiClient
from nebi.domains.tracking import TARGET_LIST_MAX_AGE_S, TRACKING_START_S, TrackingController
from nebi.exceptions import NebiError
from nebi.sim.topics import TOPIC_HANDLERS
from nebi.simulator import MockNebiRobot
from nebi.types import DetectedTarget, RobotTelemetrySnapshot, TargetState

NO_TARGET = 255  # `/status/tracking/status` tracking_id while nothing is selected
TARGET_DATA = "/data/tracking/target_data"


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


def _robot_refusing_every_command(monkeypatch: pytest.MonkeyPatch, result: int) -> None:
    """The simulated robot acknowledges every `/cmd/tracking/ctrl_cmd` with `result` and does nothing (1 invalid id, 2 target
    unavailable in the reference)."""

    def handler(robot: Any, d: Any, seq: int) -> None:
        robot.bus.publish(
            "/cmd/tracking/ctrl_cmd_ack",
            seq_num=seq,
            result=result,
            selected_id=int(d.selected_id),
            start_tracking=int(d.start_tracking),
        )

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/tracking/ctrl_cmd", (handler, True))


def test_no_target_is_selected_before_the_robot_has_said_anything() -> None:
    assert RobotTelemetrySnapshot().locked_target_id == NO_TARGET  # not 0, which is a target id


@pytest.mark.asyncio
async def test_a_target_is_selected_by_the_position_of_its_box(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(0, 0.30, 0.55), _box(7, 0.70, 0.50)]) as (_sim, robot):
        ack = await robot.tracking.lock_target(0)
        assert ack["start_tracking"] == 1 and ack["selected_id"] == 0
        assert ctrl_cmds == [(0, 1, pytest.approx(0.30), pytest.approx(0.55), 0)]
        assert await _wait_until(lambda: robot.telemetry.tracking_active)
        assert robot.telemetry.locked_target_id == 0  # 0 is an id like another, not "no target"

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
async def test_a_box_that_the_robot_reports_as_lost_is_stored_with_its_state_and_is_not_selected(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    """The simulator never loses a target by itself: a box that carries `target_state` 2 is sent with it (see
    https://github.com/mmaudet/nebi/issues/114)."""
    lost = {**_box(3, 0.30, 0.55), "target_state": 2}
    async with _connected(monkeypatch, [lost, _box(7, 0.70, 0.50)]) as (_sim, robot):
        assert await _wait_until(
            lambda: sorted((t.target_id, t.target_state) for t in robot.telemetry.targets) == [(3, 2), (7, 0)]
        )

        with pytest.raises(NebiError) as exc:
            await robot.tracking.lock_target(3)
        assert exc.value.code == "TARGET_NOT_IN_VIEW"
        assert exc.value.details == {"target_id": 3, "in_view": [7]}
        assert ctrl_cmds == []  # nothing was sent

        await robot.tracking.lock_target(7)
        assert [cmd[0] for cmd in ctrl_cmds] == [7]


@pytest.mark.asyncio
async def test_with_two_targets_of_the_same_id_the_point_picks_the_nearest(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(7, 0.20, 0.50), _box(7, 0.80, 0.50)]) as (_sim, robot):
        await robot.tracking.lock_target(7, x=0.75, y=0.5)
        await robot.tracking.lock_target(7, x=0.10, y=0.4)
        await robot.tracking.lock_target(7)  # no point: the first one listed
        assert ctrl_cmds == [
            (7, 1, pytest.approx(0.80), pytest.approx(0.50), 0),
            (7, 1, pytest.approx(0.20), pytest.approx(0.50), 0),
            (7, 1, pytest.approx(0.20), pytest.approx(0.50), 0),
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [1, 2])
async def test_a_selection_the_robot_refuses_is_an_error(monkeypatch: pytest.MonkeyPatch, result: int) -> None:
    async with _connected(monkeypatch, [_box(7, 0.70, 0.50)]) as (sim, robot):
        _robot_refusing_every_command(monkeypatch, result)
        for ask in (lambda: robot.tracking.lock_target(7), lambda: robot.tracking.lock_point(0.7, 0.5)):
            with pytest.raises(NebiError) as exc:
                await ask()
            assert exc.value.code == "SELECTION_REFUSED" and exc.value.details["result"] == result
        assert not sim.tracking_enabled
        # not for a cancel: nobody checked what the robot answers when it has nothing to cancel
        assert (await robot.tracking.unlock_target())["result"] == result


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
async def test_the_cancel_names_a_target_that_was_lost_as_well(
    monkeypatch: pytest.MonkeyPatch, ctrl_cmds: list[tuple[int, int, float, float, int]]
) -> None:
    async with _connected(monkeypatch, [_box(7, 0.70, 0.50)]) as (sim, robot):
        await robot.tracking.lock_target(7)
        assert await _wait_until(lambda: robot.telemetry.tracking_active)
        sim.tracking_enabled = False  # lost: the status stops saying "tracking" but still names the target
        assert await _wait_until(lambda: not robot.telemetry.tracking_active)
        assert robot.telemetry.locked_target_id == 7

        await robot.tracking.unlock_target()
        assert ctrl_cmds[-1] == (7, 0, 0.0, 0.0, 0)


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


@pytest.mark.asyncio
async def test_the_simulator_starts_tracking_a_moment_after_the_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _connected(monkeypatch, [_box(7, 0.70, 0.50)]) as (sim, robot):
        await robot.tracking.lock_target(7)
        assert not sim.tracking_enabled  # the acknowledgement comes first (on the robot, tracking follows within 0.5 s)
        assert await _wait_until(lambda: sim.tracking_enabled and sim.locked_target_id == 7, timeout=1.0)


@pytest.mark.asyncio
async def test_a_cancel_before_the_tracking_has_started_leaves_no_target(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _connected(monkeypatch, [_box(7, 0.70, 0.50)]) as (sim, robot):
        await robot.tracking.lock_target(7)
        await robot.tracking.unlock_target()
        await asyncio.sleep(0.6)
        assert not sim.tracking_enabled and sim.locked_target_id == NO_TARGET


class _Bus:
    """The part of the bus the tracking controller uses: records what it is sent and acknowledges it with `result`."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.result = 0

    async def request(self, _topic: str, _ack_topic: str, *, timeout: float, **fields: Any) -> Any:
        self.sent.append(fields)
        ack = {"result": self.result, "selected_id": fields["selected_id"], "start_tracking": fields["start_tracking"]}
        return SimpleNamespace(data=SimpleNamespace(**ack))


def _controller(
    bus: _Bus,
    *,
    detections_age_s: float | None,
    tel: RobotTelemetrySnapshot | None = None,
    targets: list[DetectedTarget] | None = None,
) -> TrackingController:
    """A controller whose telemetry holds `targets` (the person 7 by default), detected `detections_age_s` ago (None: never)."""
    tel = tel or RobotTelemetrySnapshot()
    tel.targets = targets if targets is not None else [DetectedTarget(7, "person", None, 0.7, 0.5, 0.2, 0.5)]
    if detections_age_s is not None:
        tel.topic_ts[TARGET_DATA] = time.monotonic() - detections_age_s
    return TrackingController(bus, get_telemetry=lambda: tel)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_list_of_detections_that_is_too_old_is_not_a_view() -> None:
    bus = _Bus()
    with pytest.raises(NebiError) as exc:
        await _controller(bus, detections_age_s=TARGET_LIST_MAX_AGE_S + 3.0).lock_target(7)
    assert exc.value.code == "TARGET_NOT_IN_VIEW"
    age = re.search(r"(\d+(?:\.\d+)?) s old", exc.value.message)
    assert age and float(age.group(1)) >= TARGET_LIST_MAX_AGE_S + 3.0, exc.value.message  # says how old they are
    assert bus.sent == []

    with pytest.raises(NebiError) as exc:
        await _controller(bus, detections_age_s=None).lock_target(7)  # nothing ever received
    assert exc.value.code == "TARGET_NOT_IN_VIEW" and "no detection" in exc.value.message
    assert bus.sent == []

    await _controller(bus, detections_age_s=TARGET_LIST_MAX_AGE_S / 2).lock_target(7)  # a recent list is a view
    assert len(bus.sent) == 1


def _report(tel: RobotTelemetrySnapshot, *, tracking: bool, in_s: float = 0.0) -> None:
    tel.tracking_active = tracking
    tel.topic_ts["/status/tracking/status"] = time.monotonic() + in_s


@pytest.mark.asyncio
async def test_what_the_robot_reported_before_the_last_request_does_not_count() -> None:
    """A real LZ100 sends its tracking status once per second, and starts tracking up to 0.5 s after a selection."""
    tel = RobotTelemetrySnapshot()
    tracking = _controller(_Bus(), detections_age_s=0.0, tel=tel)
    assert (tracking.has_target, tracking.is_tracking) == (False, False)
    await tracking.lock_target(7)
    assert (tracking.has_target, tracking.is_tracking) == (True, False)
    _report(tel, tracking=False, in_s=TRACKING_START_S / 2)  # not yet
    assert (tracking.has_target, tracking.is_tracking) == (True, False)
    _report(tel, tracking=True, in_s=TRACKING_START_S / 2)
    assert (tracking.has_target, tracking.is_tracking) == (True, True)

    _report(tel, tracking=True)
    await tracking.unlock_target()
    assert tel.tracking_active
    assert (tracking.has_target, tracking.is_tracking) == (False, False)
    _report(tel, tracking=True)  # somebody selects one with the phone app
    assert (tracking.has_target, tracking.is_tracking) == (True, True)


@pytest.mark.asyncio
async def test_a_selection_that_came_to_nothing_leaves_no_target() -> None:
    tel, bus = RobotTelemetrySnapshot(), _Bus()
    tracking = _controller(bus, detections_age_s=0.0, tel=tel)
    await tracking.lock_point(0.7, 0.5)
    assert tracking.has_target
    _report(tel, tracking=False, in_s=TRACKING_START_S * 1.1)  # it has had the time to start
    assert not tracking.has_target

    bus.result = 2
    with pytest.raises(NebiError):
        await tracking.lock_target(7)
    assert not tracking.has_target


# An entry that the robot reports as lost (https://github.com/mmaudet/nebi/issues/114) is not in view for `lock_target`: the robot
# has a refusal of its own for it, and nebi sends nothing to get it. These tests hold hand-built entries, as the list above does.


def _person(target_id: int, cx: float, state: TargetState = TargetState.CANDIDATE) -> DetectedTarget:
    return DetectedTarget(target_id, "person", None, cx, 0.5, 0.2, 0.5, target_state=state)


def _seeing(bus: _Bus, *targets: DetectedTarget) -> TrackingController:
    """A controller whose telemetry holds exactly these targets, which were detected just now."""
    return _controller(bus, detections_age_s=0.0, targets=list(targets))


@pytest.mark.asyncio
@pytest.mark.parametrize("point", [None, (0.7, 0.5), (0.0, 0.0)])
async def test_a_lost_entry_is_refused_as_a_target_that_is_not_in_view_and_nothing_is_sent(
    point: tuple[float, float] | None,
) -> None:
    bus = _Bus()
    controller = _seeing(bus, _person(7, 0.7, TargetState.LOST))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(7, *(point or (None, None)))

    assert exc.value.code == "TARGET_NOT_IN_VIEW"
    assert exc.value.message == "Target 7 was reported lost by the robot (no target in view)."
    assert exc.value.details == {"target_id": 7, "in_view": []}
    assert bus.sent == []


@pytest.mark.asyncio
async def test_the_other_entries_stay_selectable_and_the_lost_one_is_not_listed_as_in_view() -> None:
    bus = _Bus()
    controller = _seeing(bus, _person(3, 0.2, TargetState.LOST), _person(5, 0.5), _person(8, 0.8, TargetState.TRACKED))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(3)
    assert exc.value.message == "Target 3 was reported lost by the robot (in view: [5, 8])."
    assert exc.value.details == {"target_id": 3, "in_view": [5, 8]}
    assert bus.sent == []

    await controller.lock_target(5)
    await controller.lock_target(8)  # the target that the user selected is in view
    assert [(sent["selected_id"], sent["start_tracking"]) for sent in bus.sent] == [(5, 1), (8, 1)]


@pytest.mark.asyncio
async def test_a_target_that_is_not_in_the_list_at_all_is_still_not_in_view() -> None:
    bus = _Bus()
    controller = _seeing(bus, _person(3, 0.2, TargetState.LOST), _person(5, 0.5))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(99)

    assert exc.value.message == "Target 99 is not in view (in view: [5])."
    assert exc.value.details == {"target_id": 99, "in_view": [5]}
    assert bus.sent == []


@pytest.mark.asyncio
async def test_two_entries_of_the_same_id_select_the_one_that_is_not_lost_whatever_the_point() -> None:
    bus = _Bus()
    controller = _seeing(bus, _person(7, 0.2, TargetState.LOST), _person(7, 0.8))

    await controller.lock_target(7)  # no point: the first one that is in view, not the first one listed
    await controller.lock_target(7, x=0.2, y=0.5)  # the point is nearer to the lost entry

    assert [(sent["selected_id"], round(sent["selected_pos_x"], 2), round(sent["selected_pos_y"], 2)) for sent in bus.sent] == [
        (7, 0.8, 0.5),
        (7, 0.8, 0.5),
    ]
