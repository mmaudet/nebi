"""`nebi track`, `nebi follow` and `nebi unfollow` against the simulator.

A target is selected by the position of its box. The camera sub-mode names follow Mondo Robotics' protocol reference (Manual 0,
Spotlight 1, Follow 2): https://github.com/Mondo-Robotics/Beni-SDK. What a real LZ100 (firmware V26.11.19.01) does is recorded
in https://github.com/mmaudet/nebi/issues/10: a selection by position starts tracking within 0.5 s, and one by id does not. The
simulator does the same, 0.3 s after the selection. A robot that refuses something is a patched simulator handler.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from nebi.exceptions import NebiError
from nebi.sim.topics import TOPIC_HANDLERS
from nebi.types import MissionId
from nebi_cli import locomotion_ops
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


def _spy(monkeypatch, topic: str, seen: list[tuple[Any, ...]], fields: tuple[str, ...], then=None) -> None:
    """Record `fields` of every command on `topic` the simulated robot gets; `then` replaces what the robot does with it."""
    handler, needs_data = TOPIC_HANDLERS[topic]

    def spy(robot: Any, d: Any, seq: int) -> None:
        seen.append((*(getattr(d, f) for f in fields), robot.tracking_enabled))
        (then or handler)(robot, d, seq)

    monkeypatch.setitem(TOPIC_HANDLERS, topic, (spy, needs_data))


def _hold_tracking_status(monkeypatch, sim) -> Callable[[], None]:
    """The robot sends no tracking status until the returned function is called. A real LZ100 sends one per second, so that what
    the server knows of the tracking may be older than its last request."""
    publish = sim.bus.publish
    monkeypatch.setattr(
        sim.bus, "publish", lambda topic, **fields: None if topic == "/status/tracking/status" else publish(topic, **fields)
    )
    return lambda: monkeypatch.setattr(sim.bus, "publish", publish)


def _acknowledge_and_stay_put(robot: Any, _d: Any, seq: int) -> None:
    """A robot that accepts a mission request and stays in the mission and sub-mode it was in."""
    robot.bus.publish(
        "/cmd/mission/request_ack",
        seq_num=seq,
        result_code=0,
        current_mission_id=robot.mission_id,
        current_sub_mode=robot.sub_mode,
    )


def test_track_selects_a_target_by_its_position_and_refuses_one_not_in_view(env) -> None:
    call, sim, _ = env
    r = call("track", target="0")
    assert r["ok"], r
    assert _wait_for(lambda: sim.tracking_enabled and sim.locked_target_id == 0)

    r = call("track", target="99")
    assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
    assert r["error"]["code"] == "TARGET_NOT_IN_VIEW" and "nebi targets" in r["error"]["hint"]
    assert sim.locked_target_id == 0  # nothing was sent: still the target from before


def test_track_fails_when_the_robot_refuses_the_selection(env, monkeypatch) -> None:
    call, sim, _ = env

    def refuse(robot: Any, d: Any, seq: int) -> None:  # 2: the target is not available, in the reference
        robot.bus.publish(
            "/cmd/tracking/ctrl_cmd_ack",
            seq_num=seq,
            result=2,
            selected_id=int(d.selected_id),
            start_tracking=int(d.start_tracking),
        )

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/tracking/ctrl_cmd", (refuse, True))
    for args in ({"target": "7"}, {"target": "0.5,0.5"}):
        r = call("track", **args)
        assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
        assert r["error"]["code"] == "SELECTION_REFUSED" and r["error"]["details"]["result"] == 2, r
    assert not sim.tracking_enabled


def test_follow_spotlight_keeps_a_target_in_frame_and_unfollow_returns(env) -> None:
    call, sim, runtime = env
    assert call("track", target="0")["ok"]
    assert _wait_for(lambda: runtime.manager.client.telemetry.tracking_active)

    r = call("follow", style="spotlight", detach=True)
    assert r["ok"] and r["result"]["following"] == 0 and r["result"]["current_sub_mode"] == 1, r
    assert not any("Auto-locked" in w for w in r.get("warnings", []))  # target 0 is a target: nothing took its place
    assert sim.sub_mode == 1 and sim.locked_target_id == 0
    assert _wait_for(lambda: runtime.manager.client.telemetry.sub_mode_name == "SPOTLIGHT")

    r = call("unfollow")
    assert r["ok"] and r["result"]["current_sub_mode"] == 0, r
    assert sim.sub_mode == 0 and not sim.tracking_enabled


def test_follow_spotlight_with_nothing_locked_waits_for_the_tracking_before_asking_for_spotlight(env, monkeypatch) -> None:
    call, sim, _ = env
    asked: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/mission/request", asked, ("mission_id", "sub_mode"))
    r = call("follow", style="spotlight", detach=True)
    assert r["ok"] and r["result"]["current_sub_mode"] == 1, r
    assert any("Auto-locked" in w for w in r["warnings"]), r
    assert r["result"]["following"] == sim.locked_target_id
    # the robot takes a moment to start tracking after a selection: Spotlight was not asked for before it did
    assert asked == [(1, 1, True)], asked


def test_follow_right_after_a_track_keeps_the_target_of_the_track(env, monkeypatch) -> None:
    call, sim, _ = env
    status_comes = _hold_tracking_status(monkeypatch, sim)
    assert call("track", target="7")["ok"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert _wait_for(lambda: sim.tracking_enabled)
        status_comes()
        r = reply.result(timeout=5.0)
    assert r["ok"] and r["result"]["following"] == 7 and not any("Auto-locked" in w for w in r.get("warnings", [])), r
    assert sim.locked_target_id == 7 and sim.sub_mode == 1


def test_follow_right_after_a_stop_is_a_new_one(env, monkeypatch) -> None:
    """The robot has not said yet that it released the target, and the process that held the first follow says goodbye late."""
    call, sim, _ = env
    first = call("follow", style="spotlight", detach=True)["result"]
    selections: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", selections, ("start_tracking",))
    status_comes = _hold_tracking_status(monkeypatch, sim)
    assert call("stop")["ok"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert _wait_for(lambda: [start for start, _tracking in selections] == [0, 1])
        assert call("follow_end", follow_id=first["follow_id"])["ok"]
        assert _wait_for(lambda: sim.tracking_enabled)
        status_comes()
        r = reply.result(timeout=5.0)
    assert r["ok"] and any("Auto-locked" in w for w in r["warnings"]), r
    assert sim.tracking_enabled and sim.sub_mode == 1 and len(selections) == 2


@pytest.mark.parametrize("end", ["stop", "unfollow"])
def test_a_follow_that_was_ended_does_not_end_what_was_started_since(env, end) -> None:
    """`nebi follow` learns at its next heartbeat that somebody else ended it."""
    call, sim, _ = env
    follow_id = call("follow", style="spotlight", detach=True)["result"]["follow_id"]
    assert call("follow_heartbeat", follow_id=follow_id)["result"]["goes_on"] is True
    assert call(end)["ok"] and call("track", target="7")["ok"]
    assert call("follow_heartbeat", follow_id=follow_id)["result"]["goes_on"] is False
    assert call("follow_end", follow_id=follow_id)["ok"]
    assert _wait_for(lambda: sim.tracking_enabled and sim.locked_target_id == 7, timeout=1.0)


def _acknowledge_only(robot: Any, d: Any, seq: int) -> None:
    """The robot says yes to a selection, and never tracks."""
    robot.bus.publish(
        "/cmd/tracking/ctrl_cmd_ack",
        seq_num=seq,
        result=0,
        selected_id=int(d.selected_id),
        start_tracking=int(d.start_tracking),
    )


def test_follow_gives_up_when_the_tracking_never_starts_and_cancels_the_selection(env, monkeypatch) -> None:
    call, sim, _ = env
    monkeypatch.setattr(locomotion_ops, "TRACKING_START_WAIT_S", 0.3)
    selections: list[tuple[Any, ...]] = []
    asked: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", selections, ("start_tracking",), then=_acknowledge_only)
    _spy(monkeypatch, "/cmd/mission/request", asked, ("mission_id", "sub_mode"))
    r = call("follow", style="spotlight", detach=True)
    assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
    assert r["error"]["code"] == "TRACKING_NOT_STARTED" and "nebi track" in r["error"]["hint"], r
    assert [start for start, _tracking in selections] == [1, 0]  # the selection, then its cancel
    assert asked == [] and sim.sub_mode == 0  # Spotlight was never asked for


@pytest.mark.parametrize("end", ["unfollow", "follow_end", "stop", "estop"])
def test_a_follow_that_is_ended_while_it_waits_for_the_tracking_never_asks_for_spotlight(env, monkeypatch, end) -> None:
    call, sim, _ = env
    selections: list[tuple[Any, ...]] = []
    asked: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", selections, ("start_tracking",), then=_acknowledge_only)
    _spy(monkeypatch, "/cmd/mission/request", asked, ("sub_mode",))
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert _wait_for(lambda: selections)
        assert call(end)["ok"]
        r = reply.result(timeout=5.0)
    assert r["error"]["code"] == "FOLLOW_CANCELLED" and r["exit_code"] == S.EXIT_FAILED, r
    assert 1 not in [sub_mode for sub_mode, _tracking in asked] and sim.sub_mode == 0
    starts = [start for start, _tracking in selections]
    assert starts[0] == 1 and set(starts[1:]) == {0}  # the selection, then its cancel


@pytest.mark.parametrize("args", [{}, {"style": "manual"}, {"style": "nonsense"}])
def test_follow_needs_one_of_its_styles(env, args) -> None:
    call, sim, _ = env
    r = call("follow", **args)
    assert r["ok"] is False and r["exit_code"] == S.EXIT_USAGE, r
    assert r["error"]["code"] == "BAD_ARGUMENT", r
    assert sim.sub_mode == 0 and not sim.tracking_enabled


@pytest.mark.parametrize("style", ["trail", "parallel", "lead", "orbit"])
def test_follow_that_would_drive_the_robot_is_refused_before_anything_is_sent(env, style) -> None:
    call, sim, _ = env
    r = call("follow", style=style)
    assert r["ok"] is False and r["exit_code"] == S.EXIT_FAILED, r
    err = r["error"]
    assert err["code"] == "FOLLOW_NOT_AVAILABLE"
    assert err["message"].startswith("Follow is not available yet: it drives the robot")
    assert "ticket" not in err["message"] and "numbering" not in err["message"]  # not what someone who typed this asked about
    assert "nebi follow spotlight" in err["hint"] and "meant trail" not in err["hint"]
    assert sim.sub_mode == 0 and not sim.tracking_enabled  # no sub-mode, and no target auto-locked either


def test_unfollow_ends_with_the_sticks_centred_when_manual_is_not_applied(env, monkeypatch) -> None:
    call, sim, runtime = env
    assert call("track", target="0")["ok"]
    assert _wait_for(lambda: sim.tracking_enabled)
    assert call("follow", style="spotlight", detach=True)["ok"]

    monkeypatch.setitem(TOPIC_HANDLERS, "/cmd/mission/request", (_acknowledge_and_stay_put, True))
    motion = runtime.manager.client.motion
    centred: list[int] = []
    centre_sticks = motion.neutral

    def spy_on_neutral() -> int:
        centred.append(1)
        return centre_sticks()

    monkeypatch.setattr(motion, "neutral", spy_on_neutral)
    r = call("unfollow")
    assert r["ok"] is False and r["error"]["code"] == "SUB_MODE_NOT_APPLIED", r
    assert not sim.tracking_enabled  # the cancel went out all the same
    assert centred  # and the sticks were centred, although Manual was not applied


def test_stop_releases_the_target_and_leaves_spotlight_without_waiting_for_the_robot(env, monkeypatch) -> None:
    call, sim, _ = env
    assert call("follow", style="spotlight", detach=True)["ok"]
    with monkeypatch.context() as patch:  # the robot does not answer: each request waits 2 s for it
        for topic in ("/cmd/mission/request", "/cmd/tracking/ctrl_cmd"):
            _spy(patch, topic, [], (), then=lambda *_: None)
        started = time.monotonic()
        r = call("stop")
        assert r["ok"] and time.monotonic() - started < 1.0
    assert r["result"]["releasing_target"] is True and "releasing the target" in r["result"]["summary"], r
    assert sim.sub_mode == 1 and sim.tracking_enabled

    assert call("stop")["ok"]  # and now it answers
    assert _wait_for(lambda: sim.sub_mode == 0 and not sim.tracking_enabled, timeout=1.0)  # the watchdog would take 2 s


def test_stop_does_not_end_what_the_next_command_starts(env, monkeypatch) -> None:
    call, _sim, _ = env
    assert call("follow", style="spotlight", detach=True)["ok"]
    asked: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/mission/request", asked, ("mission_id",))
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", [], (), then=lambda *_: None)  # the answer that it would wait for never comes
    assert call("stop")["ok"] and call("mode", mode="companion")["ok"]  # `dock` starts the same mission, and is refused (#122)
    assert [mission for mission, _tracking in asked] == [MissionId.CAMERA, MissionId.PET]


@pytest.mark.parametrize("mode", ["manual", "companion", "ego"])
def test_stop_asks_for_nothing_when_no_target_is_followed(env, monkeypatch, mode) -> None:
    call, _sim, runtime = env
    assert call("stand")["ok"] and call("mode", mode=mode)["ok"]
    expected = {"manual": "MANUAL", "companion": "COMPANION", "ego": "EGO_INTERACTION"}[mode]
    assert _wait_for(lambda: runtime.manager.client.telemetry.sub_mode_name == expected)
    asked: list[tuple[Any, ...]] = []
    for topic in ("/cmd/mission/request", "/cmd/tracking/ctrl_cmd"):
        _spy(monkeypatch, topic, asked, ())
    r = call("stop")
    assert r["ok"] and r["result"]["releasing_target"] is False and "target" not in r["result"]["summary"], r
    time.sleep(0.3)
    assert asked == []


def test_unfollow_goes_back_to_manual_when_the_cancel_fails(env, monkeypatch) -> None:
    call, sim, runtime = env
    assert call("track", target="0")["ok"]
    assert _wait_for(lambda: sim.tracking_enabled)
    assert call("follow", style="spotlight", detach=True)["ok"]

    async def cancel_fails(*_a: Any, **_k: Any) -> None:
        raise NebiError("TEST_CANCEL_FAILED", "the cancel did not get through")

    monkeypatch.setattr(runtime.manager.client.tracking, "unlock_target", cancel_fails)
    r = call("unfollow")
    assert r["ok"] and r["result"]["current_sub_mode"] == 0, r
    assert sim.sub_mode == 0


# An entry that the robot reports as lost (`target_state` 2, see https://github.com/mmaudet/nebi/issues/114): here the person
# nearest to the camera (a box of height 0.9 is about 1.5 m away, one of height 0.5 about 2.7 m), whose entry is the one that a
# follow would pick if it did not look at the state.
LOST_NEAR = {"id": 3, "kind": "person", "cx": 0.30, "cy": 0.55, "w": 0.4, "h": 0.9, "target_state": 2}
PERSON_FAR = {"id": 5, "kind": "person", "cx": 0.70, "cy": 0.50, "w": 0.2, "h": 0.5}


def _see(monkeypatch, sim, runtime, boxes: list[dict[str, Any]]) -> None:
    """The simulator's camera sees exactly `boxes` from now on, and the telemetry holds them with their states."""

    def render(_sim_t):
        sim.latest_boxes = boxes
        return Image.new("RGB", (sim.video_width, sim.video_height))

    monkeypatch.setattr(sim, "render_fpv_frame", render)
    wanted = sorted((b["id"], b.get("target_state", 0)) for b in boxes)
    assert _wait_for(lambda: sorted((t.target_id, t.target_state) for t in runtime.manager.client.telemetry.targets) == wanted)


def test_follow_auto_locks_the_nearest_entry_that_is_not_lost(env, monkeypatch) -> None:
    call, sim, runtime = env
    _see(monkeypatch, sim, runtime, [LOST_NEAR, PERSON_FAR])

    r = call("follow", style="spotlight", detach=True)

    assert r["ok"] and r["result"]["following"] == 5, r
    assert any("Auto-locked nearest target #5" in w for w in r["warnings"]), r
    assert sim.locked_target_id == 5


def test_follow_finds_no_target_when_every_entry_is_lost_and_sends_nothing(env, monkeypatch) -> None:
    call, sim, runtime = env
    _see(monkeypatch, sim, runtime, [LOST_NEAR, {**PERSON_FAR, "target_state": 2}])
    selections: list[tuple[Any, ...]] = []
    asked: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", selections, ("start_tracking",))
    _spy(monkeypatch, "/cmd/mission/request", asked, ("sub_mode",))

    r = call("follow", style="spotlight", detach=True)

    assert r["ok"] is False and r["error"]["code"] == "NO_TARGET", r
    assert selections == [] and asked == []
    assert sim.sub_mode == 0 and not sim.tracking_enabled


def test_track_refuses_an_entry_that_the_robot_reports_lost_and_sends_nothing(env, monkeypatch) -> None:
    call, sim, runtime = env
    _see(monkeypatch, sim, runtime, [LOST_NEAR, PERSON_FAR])
    selections: list[tuple[Any, ...]] = []
    _spy(monkeypatch, "/cmd/tracking/ctrl_cmd", selections, ("start_tracking",))

    r = call("track", target="3")

    assert r["ok"] is False and r["error"]["code"] == "TARGET_NOT_IN_VIEW", r
    assert r["error"]["message"] == "Target 3 was reported lost by the robot (in view: [5])."
    assert selections == [] and not sim.tracking_enabled


def test_targets_leaves_out_an_entry_that_the_robot_reports_lost_and_state_full_keeps_it_with_its_state(env, monkeypatch) -> None:
    call, sim, runtime = env
    _see(monkeypatch, sim, runtime, [LOST_NEAR, PERSON_FAR])

    listed = call("targets")["result"]
    everything = call("state", full=True)["result"]

    assert (listed["count"], [t["id"] for t in listed["targets"]]) == (1, [5])  # what `nebi track` accepts
    assert sorted((t["target_id"], t["target_state"]) for t in everything["targets"]) == [(3, 2), (5, 0)]


def test_targets_lists_nothing_when_every_entry_is_lost(env, monkeypatch) -> None:
    call, sim, runtime = env
    _see(monkeypatch, sim, runtime, [LOST_NEAR, {**PERSON_FAR, "target_state": 2}])

    listed = call("targets")["result"]

    assert (listed["count"], listed["targets"]) == (0, [])
