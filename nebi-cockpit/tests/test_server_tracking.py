"""Tracking routes against the simulator: a click on a box selects its target by position, and the camera sub-mode buttons
fail when the robot does not enter the sub-mode.

Real LZ100 (firmware V26.11.19.01), https://github.com/mmaudet/nebi/issues/10: a selection by position starts tracking within
0.5 s; target 0 selected by its id is acknowledged but never tracks; Spotlight sent as 1 is entered, sent as 5 (nebi's former
number, the only undefined one tried) it is acknowledged and the robot stays in Manual. The reference is Mondo Robotics'
https://github.com/Mondo-Robotics/Beni-SDK. The simulator does the same; a robot that refuses is a patched simulator handler.
"""

from __future__ import annotations

import contextlib
import re
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from nebi.sim.topics import TOPIC_HANDLERS
from nebi_cockpit.app import create_app

BOXES = [
    {"id": 0, "kind": "person", "cx": 0.30, "cy": 0.55, "w": 0.2, "h": 0.5},
    {"id": 7, "kind": "person", "cx": 0.70, "cy": 0.50, "w": 0.2, "h": 0.5},
]
TWINS = [  # two targets with the same id
    {"id": 7, "kind": "person", "cx": 0.20, "cy": 0.50, "w": 0.2, "h": 0.5},
    {"id": 7, "kind": "person", "cx": 0.80, "cy": 0.50, "w": 0.2, "h": 0.5},
]


def _wait_for(pred, timeout: float = 3.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


@contextlib.contextmanager
def _cockpit(monkeypatch, boxes):
    """The cockpit on the simulator, whose camera sees exactly `boxes`."""
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        sim = app.state.manager.simulator

        def render(_sim_t):
            sim.latest_boxes = boxes
            return Image.new("RGB", (sim.video_width, sim.video_height))

        monkeypatch.setattr(sim, "render_fpv_frame", render)
        assert _wait_for(lambda: [t.target_id for t in app.state.manager.client.telemetry.targets] == [b["id"] for b in boxes])
        yield app, client


@pytest.fixture()
def app_client(monkeypatch):
    with _cockpit(monkeypatch, BOXES) as pair:
        yield pair


def _spy_on_selections(monkeypatch) -> list[tuple[int, int, float, float]]:
    """`(selected_id, start_tracking, x, y)` of every `/cmd/tracking/ctrl_cmd` the simulated robot gets."""
    seen: list[tuple[int, int, float, float]] = []
    handler, needs_data = TOPIC_HANDLERS["/cmd/tracking/ctrl_cmd"]

    def spy(robot: Any, d: Any, seq: int) -> None:
        seen.append((int(d.selected_id), int(d.start_tracking), float(d.selected_pos_x), float(d.selected_pos_y)))
        handler(robot, d, seq)

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/tracking/ctrl_cmd", (spy, needs_data))
    return seen


def test_a_click_on_a_box_starts_tracking_its_target(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    assert client.post("/api/tracking/lock_target", json={"target_id": 0}).status_code == 200
    assert _wait_for(lambda: sim.tracking_enabled and sim.locked_target_id == 0)
    assert client.post("/api/tracking/lock_target", json={"target_id": 7}).status_code == 200
    assert _wait_for(lambda: sim.locked_target_id == 7)

    assert client.post("/api/tracking/unlock").status_code == 200
    assert _wait_for(lambda: not sim.tracking_enabled)


def test_the_click_sends_the_box_it_hit_so_that_targets_sharing_an_id_are_told_apart(monkeypatch) -> None:
    seen = _spy_on_selections(monkeypatch)
    with _cockpit(monkeypatch, TWINS) as (_app, client):
        assert client.post("/api/tracking/lock_target", json={"target_id": 7, "x": 0.8, "y": 0.5}).status_code == 200
        assert client.post("/api/tracking/lock_target", json={"target_id": 7, "x": 0.2, "y": 0.5}).status_code == 200
        assert [(i, round(x, 2)) for i, _start, x, _y in seen] == [(7, 0.8), (7, 0.2)]
        assert client.post("/api/tracking/lock_target", json={"target_id": 7, "x": 0.8}).status_code == 422  # x and y go together


def test_a_target_that_is_not_in_view_is_refused_not_guessed(app_client) -> None:
    app, client = app_client
    r = client.post("/api/tracking/lock_target", json={"target_id": 99})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "TARGET_NOT_IN_VIEW" and err["details"] == {"target_id": 99, "in_view": [0, 7]}
    assert not app.state.manager.simulator.tracking_enabled


def test_a_selection_the_robot_refuses_is_a_conflict_not_a_toast_of_success(app_client, monkeypatch) -> None:
    app, client = app_client

    def refuse(robot: Any, d: Any, seq: int) -> None:  # 2: the target is not available, in the reference
        robot.bus.publish(
            "/cmd/tracking/ctrl_cmd_ack",
            seq_num=seq,
            result=2,
            selected_id=int(d.selected_id),
            start_tracking=int(d.start_tracking),
        )

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/tracking/ctrl_cmd", (refuse, True))
    for path, body in (("/api/tracking/lock_target", {"target_id": 7}), ("/api/tracking/lock_point", {"x": 0.7, "y": 0.5})):
        r = client.post(path, json=body)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["error"]["code"] == "SELECTION_REFUSED" and r.json()["error"]["details"]["result"] == 2
    assert not app.state.manager.simulator.tracking_enabled


def test_the_page_offers_manual_and_spotlight_only() -> None:
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        buttons = re.findall(r'data-submode="(\d+)"><strong>([^<]+)</strong>', client.get("/").text)
    assert buttons == [("0", "Manual"), ("1", "Spotlight")]


def test_spotlight_is_entered_and_left(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    r = client.post("/api/tracking/follow_mode", json={"sub_mode": 1})
    assert r.status_code == 200 and r.json()["current_sub_mode"] == 1 and sim.sub_mode == 1
    r = client.post("/api/tracking/follow_mode", json={"sub_mode": 0})
    assert r.status_code == 200 and sim.sub_mode == 0


def test_a_robot_that_does_not_enter_spotlight_is_a_failure(app_client, monkeypatch) -> None:
    app, client = app_client
    sim = app.state.manager.simulator

    def enter_nothing(robot: Any, _d: Any, seq: int) -> None:  # accepted, and still in the sub-mode it was in
        robot.bus.publish(
            "/cmd/mission/request_ack",
            seq_num=seq,
            result_code=0,
            current_mission_id=robot.mission_id,
            current_sub_mode=robot.sub_mode,
        )

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/mission/request", (enter_nothing, True))
    for path, body in (
        ("/api/tracking/follow_mode", {"sub_mode": 1}),
        ("/api/motion/mission", {"mission_id": 1, "sub_mode": 1}),
    ):
        r = client.post(path, json=body)
        assert r.status_code == 502, (path, r.text)
        err = r.json()["error"]
        assert err["code"] == "SUB_MODE_NOT_APPLIED" and err["details"]["current_sub_mode"] == 0
    assert sim.sub_mode == 0


def test_a_sub_mode_nobody_knows_is_a_bad_request_and_reaches_nothing(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    for path, body in (
        ("/api/tracking/follow_mode", {"sub_mode": 5}),  # nebi's former Spotlight
        ("/api/motion/mission", {"mission_id": 1, "sub_mode": 5}),
    ):
        r = client.post(path, json=body)
        assert r.status_code == 400 and r.json()["error"]["code"] == "UNKNOWN_SUB_MODE", (path, r.text)
    assert sim.sub_mode == 0


def test_follow_is_refused_until_it_is_offered(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    for path, body in (
        ("/api/tracking/follow_mode", {"sub_mode": 2}),  # Follow itself
        ("/api/motion/mission", {"mission_id": 1, "sub_mode": 2}),
    ):
        r = client.post(path, json=body)
        assert r.status_code == 501 and r.json()["error"]["code"] == "FOLLOW_NOT_AVAILABLE", (path, r.text)
    assert sim.sub_mode == 0  # nothing reached the robot
