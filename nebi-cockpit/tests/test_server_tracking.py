"""Tracking routes against the simulator: a click on a box selects its target by position, target 0 included, and the
camera sub-mode buttons fail when the robot does not apply the sub-mode.

Real LZ100 (firmware V26.11.19.01), https://github.com/Mondo-Robotics/Beni-SDK for the reference: a selection by position
starts tracking within 0.5 s; selecting target 0 by its id is acknowledged but never tracks. The simulator does the same.
"""

from __future__ import annotations

import re
import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from nebi_cockpit.app import create_app

BOXES = [
    {"id": 0, "kind": "person", "cx": 0.30, "cy": 0.55, "w": 0.2, "h": 0.5},
    {"id": 7, "kind": "person", "cx": 0.70, "cy": 0.50, "w": 0.2, "h": 0.5},
]


def _wait_for(pred, timeout: float = 3.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


@pytest.fixture()
def app_client(monkeypatch):
    """The cockpit on the simulator, whose camera sees exactly `BOXES` (so a click can hit target 0)."""
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        sim = app.state.manager.simulator

        def render(_sim_t):
            sim.latest_boxes = BOXES
            return Image.new("RGB", (sim.video_width, sim.video_height))

        monkeypatch.setattr(sim, "render_fpv_frame", render)
        assert _wait_for(lambda: {t.target_id for t in app.state.manager.client.telemetry.targets} == {0, 7})
        yield app, client


def test_a_click_on_a_box_starts_tracking_its_target_target_0_included(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    assert client.post("/api/tracking/lock_target", json={"target_id": 0}).status_code == 200
    assert _wait_for(lambda: sim.tracking_enabled and sim.locked_target_id == 0)
    assert client.post("/api/tracking/lock_target", json={"target_id": 7}).status_code == 200
    assert _wait_for(lambda: sim.locked_target_id == 7)

    assert client.post("/api/tracking/unlock").status_code == 200
    assert _wait_for(lambda: not sim.tracking_enabled)


def test_a_target_that_is_not_in_view_is_refused_not_guessed(app_client) -> None:
    app, client = app_client
    r = client.post("/api/tracking/lock_target", json={"target_id": 99})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "TARGET_NOT_IN_VIEW" and err["details"] == {"target_id": 99, "in_view": [0, 7]}
    assert not app.state.manager.simulator.tracking_enabled


def test_the_page_offers_manual_and_spotlight_only() -> None:
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        buttons = re.findall(r'data-submode="(\d+)"><strong>([^<]+)</strong>', client.get("/").text)
    assert buttons == [("0", "Manual"), ("1", "Spotlight")]


def test_spotlight_is_entered_and_a_sub_mode_the_robot_does_not_apply_is_a_failure(app_client) -> None:
    app, client = app_client
    sim = app.state.manager.simulator
    r = client.post("/api/tracking/follow_mode", json={"sub_mode": 1})
    assert r.status_code == 200 and r.json()["current_sub_mode"] == 1 and sim.sub_mode == 1
    r = client.post("/api/tracking/follow_mode", json={"sub_mode": 0})
    assert r.status_code == 200 and sim.sub_mode == 0

    # nebi's former Spotlight number: the robot acknowledges it and stays in Manual, so the cockpit must not say it worked
    for path, body in (
        ("/api/tracking/follow_mode", {"sub_mode": 5}),
        ("/api/motion/mission", {"mission_id": 1, "sub_mode": 5}),
    ):
        r = client.post(path, json=body)
        assert r.status_code == 502, (path, r.text)
        err = r.json()["error"]
        assert err["code"] == "SUB_MODE_NOT_APPLIED" and err["details"]["current_sub_mode"] == 0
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
