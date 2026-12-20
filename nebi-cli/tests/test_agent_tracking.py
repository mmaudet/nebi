"""`nebi track` and `nebi follow` against the simulator.

A target is selected by the position of its box (target 0 included); the camera sub-mode names follow Mondo Robotics'
protocol reference (Manual 0, Spotlight 1, Follow 2): https://github.com/Mondo-Robotics/Beni-SDK. Real-robot facts: a
real LZ100 (firmware V26.11.19.01) tracks after a selection by position and does not after one by id.
"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from nebi_cli import spec as S
from nebi_cli.daemon import create_agent_app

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
def env(monkeypatch):
    """`call(command, **args)` on a daemon connected to the simulator, whose camera sees exactly `BOXES`."""
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:

        def call(cmd: str, **args):
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        sim = runtime.manager.simulator

        def render(_sim_t):
            sim.latest_boxes = BOXES
            return Image.new("RGB", (sim.video_width, sim.video_height))

        monkeypatch.setattr(sim, "render_fpv_frame", render)
        assert _wait_for(lambda: {t.target_id for t in runtime.manager.client.telemetry.targets} == {0, 7})
        yield call, sim, runtime


def test_track_selects_a_target_by_its_position_and_refuses_one_not_in_view(env) -> None:
    call, sim, _ = env
    r = call("track", target="0")
    assert r["ok"], r
    assert _wait_for(lambda: sim.tracking_enabled and sim.locked_target_id == 0)

    r = call("track", target="99")
    assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
    assert r["error"]["code"] == "TARGET_NOT_IN_VIEW" and "nebi targets" in r["error"]["hint"]
    assert sim.locked_target_id == 0  # nothing was sent: still the target from before


def test_follow_spotlight_keeps_a_target_in_frame_and_manual_returns(env) -> None:
    call, sim, runtime = env
    assert call("track", target="0")["ok"]
    assert _wait_for(lambda: runtime.manager.client.telemetry.tracking_active)

    r = call("follow", style="spotlight")
    assert r["ok"] and r["result"]["following"] == 0 and r["result"]["current_sub_mode"] == 1, r
    assert not any("Auto-locked" in w for w in r.get("warnings", []))  # target 0 is a target: nothing took its place
    assert sim.sub_mode == 1 and sim.locked_target_id == 0
    assert _wait_for(lambda: runtime.manager.client.telemetry.sub_mode_name == "SPOTLIGHT")

    r = call("follow", style="manual")
    assert r["ok"] and r["result"]["current_sub_mode"] == 0, r
    assert sim.sub_mode == 0


@pytest.mark.parametrize("style", ["trail", "parallel", "lead", "orbit", None])
def test_follow_that_would_drive_the_robot_is_refused_before_anything_is_sent(env, style) -> None:
    call, sim, _ = env
    r = call("follow") if style is None else call("follow", style=style)  # a bare `nebi follow` meant trail
    assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
    err = r["error"]
    assert err["code"] == "FOLLOW_NOT_AVAILABLE" and "numbering" in err["message"] and "ticket" in err["message"]
    assert "nebi follow spotlight" in err["hint"]
    assert sim.sub_mode == 0 and not sim.tracking_enabled  # no sub-mode, and no target auto-locked either
