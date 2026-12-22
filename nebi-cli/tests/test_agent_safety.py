"""Agent safety + dispatch rules: carried check vs --force/--ignore-carried (unknown without a provider), people speed
cap, stop vs idle, speech while carried, structured error mapping. Simulator + the test extension (fake_extension)
providing the carried state and people through the public extension API."""
from __future__ import annotations

import math
import threading
import time

import pytest
from fastapi.testclient import TestClient

from fake_extension import FakeExtension
from nebi.exceptions import NebiRobotPausedError
from nebi.simulator import MockNebiRobot
from nebi_cli import cli, pet_ops
from nebi_cli import spec as S
from nebi_cli.daemon import create_agent_app


def _app(tmp_path, monkeypatch, extensions, *objs):
    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    extensions(*objs)
    return create_agent_app(port=0)


@pytest.fixture()
def env(tmp_path, monkeypatch, extensions):
    fake = FakeExtension()
    app, runtime = _app(tmp_path, monkeypatch, extensions, fake)
    with TestClient(app) as http:

        def call(cmd: str, **args):
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        assert call("stand")["ok"]
        yield call, runtime, fake, http


def _carry(runtime, fake, carried) -> None:
    fake.sensing.carried = carried


def test_force_never_bypasses_carried_check(env) -> None:
    call, runtime, fake, _ = env
    _carry(runtime, fake, True)
    for cmd, args in (("drive", {"direction": "forward", "distance": 0.2, "force": True}),
                      ("move", {"forward": 0.2, "for": 0.2, "force": True}),
                      ("jump", {"force": True}),
                      ("flip", {"force": True}),
                      ("body", {"gesture": "wiggle", "force": True, "silent": True}),
                      ("turn", {"direction": "left", "degrees": 10, "force": True})):
        r = call(cmd, **args)
        assert r["error"]["code"] == "BEING_CARRIED" and r["exit_code"] == S.EXIT_SAFETY, (cmd, r)
    r = call("drive", direction="forward", distance=0.1, ignore_carried=True)
    assert r["ok"], r
    assert any("ignore-carried" in w for w in r["warnings"])
    # sitting (safe resting pose) and gimbal tilt stay allowed while carried
    assert call("tilt", direction="up", **{"for": 0.2})["ok"]
    _carry(runtime, fake, False)


def test_unknown_carried_state_warns_and_blocks_stunts(tmp_path, monkeypatch, extensions) -> None:
    app, _runtime = _app(tmp_path, monkeypatch, extensions)  # core only: no carried-state source at all
    with TestClient(app) as http:

        def call(cmd: str, **args):
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"] and call("stand")["ok"]
        r = call("drive", direction="forward", distance=0.1)
        assert r["ok"] and any(w.startswith("carried-check unavailable: no carried-state source") for w in r["warnings"]), r
        r = call("flip", force=True)
        assert r["error"]["code"] == "CARRIED_UNKNOWN" and r["exit_code"] == S.EXIT_SAFETY
        r = call("jump")
        assert r["error"]["code"] == "CARRIED_UNKNOWN"
        r = call("jump", ignore_carried=True)
        assert r.get("error", {}).get("code") != "CARRIED_UNKNOWN"
        r = call("move", forward=0.8, **{"for": 0.2})
        assert r["ok"] and r["result"]["axes"]["ly"] == pytest.approx(0.8)  # nobody known around: no cap


def test_provider_reporting_unknown(env) -> None:
    call, runtime, fake, _ = env
    _carry(runtime, fake, None)
    r = call("drive", direction="forward", distance=0.1)
    assert r["ok"] and "carried-check unavailable: fake sensor unknown" in r["warnings"], r
    assert call("jump")["error"]["code"] == "CARRIED_UNKNOWN"
    _carry(runtime, fake, False)


def test_move_speed_cap_near_people(env) -> None:
    call, _runtime, _fake, _ = env  # FakeSensing reports a person 0.8 m ahead
    r = call("move", forward=0.8, strafe=-0.6, yaw=0.5, **{"for": 0.2})
    assert r["ok"], r
    axes = r["result"]["axes"]
    assert axes["ly"] == pytest.approx(0.3) and axes["lx"] == pytest.approx(-0.3) and axes["rx"] == 0.5
    assert any("speed capped to 0.3" in w for w in r["warnings"])
    r = call("move", forward=0.2, **{"for": 0.2})
    assert r["ok"] and not any("capped" in w for w in r.get("warnings", [])), r  # no false warning
    r = call("drive", direction="forward", distance=0.1, speed=0.2)
    assert r["ok"] and not any("capped" in w for w in r.get("warnings", [])), r


def test_stop_stops_idle(env) -> None:
    call, _runtime, _fake, http = env
    assert call("idle", action="start", silent=True)["result"]["idle"] == "running"
    r = call("stop")
    assert r["ok"] and r["result"]["idle_stopped"] is True and "idle start" in r["result"]["idle_resume"]
    assert http.get("/agent/activity").json()["idle_running"] is False
    assert call("stop")["result"]["idle_stopped"] is False


def test_speech_and_eyes_allowed_while_carried(env) -> None:
    call, runtime, fake, _ = env
    _carry(runtime, fake, True)
    assert call("eyes", what="happy")["ok"]
    assert call("sound", name="meow")["ok"]
    r = call("emote", emotion="happy")
    assert r["ok"], r
    assert "motion" not in r["result"]  # emote never moves the body; eyes/voice played
    r = call("say", babble=True, emotion="happy", to="robot", no_wait=True)
    assert r["ok"], r
    call("stop")
    _carry(runtime, fake, False)


def test_error_mapping(env) -> None:
    call, runtime, _fake, _ = env
    r = call("drive", direction="forward", distance="far")
    assert r["error"]["code"] == "BAD_ARGUMENT" and r["exit_code"] == S.EXIT_USAGE and "distance" in r["error"]["message"]
    r = call("drive", distance=1)
    assert r["error"]["code"] == "BAD_ARGUMENT" and "direction" in r["error"]["message"]
    r = call("drive", direction="up", distance=1)
    assert r["error"]["code"] == "BAD_ARGUMENT"
    assert call("track", target="a,b")["error"]["code"] == "BAD_ARGUMENT"
    assert call("pub", topic="/cmd/x", fields="{nope")["error"]["code"] == "BAD_ARGUMENT"

    async def boom(a):
        return {}["missing"]

    runtime.handlers["info"] = boom
    r = call("info")
    assert r["error"]["code"] == "INTERNAL_ERROR" and "KeyError" in r["error"]["message"] and r["exit_code"] == S.EXIT_FAILED
    # internal keys cannot be injected from outside
    r = call("move", forward=0.8, _speed_cap=[1.0, "x"], **{"for": 0.1})
    assert r["ok"] and r["result"]["axes"]["ly"] == pytest.approx(0.3)


def test_idle_gating(env) -> None:
    from types import SimpleNamespace

    from nebi_cli.idle_ops import IdleConfig, autonomy_reason

    _call, runtime, _fake, _ = env

    def tel(**kw):
        base = dict(docked=False, tracking_active=False, locked_target_id=0, active_game=0,
                    mission_name="CAMERA", sub_mode_name="MANUAL")
        base.update(kw)
        return SimpleNamespace(telemetry=SimpleNamespace(**base))

    assert autonomy_reason(tel()) is None
    assert autonomy_reason(tel(locked_target_id=255)) is None  # the robot's tracking_id while it has no target
    assert autonomy_reason(tel(sub_mode_name="SPOTLIGHT"))
    assert autonomy_reason(tel(mission_name="PET", sub_mode_name="DOCK"))
    assert autonomy_reason(tel(tracking_active=True))
    assert autonomy_reason(tel(docked=True))

    # busy (say/listen) and running commands block idle entirely
    tok = runtime.activity.begin_busy("listen")
    assert runtime.idle.blocked()
    runtime.activity.end_busy(tok)
    assert runtime.idle.blocked() is None

    # without body permission a wave gets eyes only, no nod
    c = runtime.manager.client
    calls: list[str] = []
    orig = runtime.invoke

    async def spy(command, args, **kw):
        calls.append(command)
        return await orig(command, args, **kw)

    runtime.invoke = spy  # type: ignore[method-assign]
    cfg = IdleConfig(quiet=None, level="calm", speak=False)
    portal_result = _run_in_app_loop(env, runtime.idle.react(c, {"kind": "gesture", "gesture": "palm"}, False, cfg, False))
    assert portal_result == "waved back (wink)" and "body" not in calls
    runtime.invoke = orig  # type: ignore[method-assign]


def _run_in_app_loop(env, coro):
    _call, _runtime, _fake, http = env
    return http.portal.call(lambda: coro)


def test_estop_pauses_the_robot_and_no_command_releases_it(env) -> None:
    call, runtime, _fake, http = env
    for _ in range(2):
        r = call("estop")
        assert r["ok"] and r["result"]["is_paused"] is True, r
        assert "Resume in the cockpit" in r["result"]["summary"]
        assert not r.get("warnings")
    for cmd, args in (("drive", {"direction": "forward", "distance": 0.1}), ("turn", {"direction": "left", "degrees": 10}),
                      ("move", {"forward": 0.2, "for": 0.2}), ("body", {"gesture": "nod"}), ("jump", {}), ("flip", {}),
                      ("stand", {})):
        r = call(cmd, **args, force=True, ignore_carried=True)
        assert r["error"]["code"] == "ROBOT_PAUSED" and r["exit_code"] == S.EXIT_SAFETY, (cmd, r)
    # nor one that ends the link or takes another: a new session starts with the stop's bit at 0
    for cmd, args in (("connect", {"sim": True, "reconnect": True}), ("connect", {"host": "192.0.2.1"}), ("disconnect", {}), ("shutdown", {})):
        r = call(cmd, **args)
        assert r["error"]["code"] == "ROBOT_PAUSED" and r["exit_code"] == S.EXIT_SAFETY, (cmd, r)
    assert call("connect", sim=True)["result"]["already_connected"] is True
    assert runtime.manager.simulator.paused
    assert call("mode", mode="manual")["ok"]  # ends what the robot does by itself, such as docking, before Resume
    assert runtime.idle.blocked() == "the emergency stop is on"
    assert call("stop")["ok"]  # what stills the robot is never refused
    r = call("sit", no_wait=True)  # folding is a movement: nebi-lib refuses it, as it does for any caller (issue 93)
    assert r["error"]["code"] == "ROBOT_PAUSED" and r["exit_code"] == S.EXIT_SAFETY and "Resume" in r["error"]["hint"], r
    assert call("state")["state"]["is_paused"] is True

    assert http.post("/api/motion/resume").json()["is_paused"] is False
    assert runtime.idle.blocked() is None
    assert call("stand")["ok"] and call("drive", direction="forward", distance=0.1)["ok"]


def test_a_command_and_the_library_refuse_with_the_same_words(env) -> None:
    """`nebi drive` is refused by the command line, `nebi sit` by nebi-lib: one refusal, one text, whoever gives it."""
    call, _runtime, _fake, _http = env
    assert call("estop")["result"]["is_paused"] is True
    drive = call("drive", direction="forward", distance=0.1)["error"]
    sit = call("sit", no_wait=True)["error"]
    assert (drive["code"], sit["code"]) == ("ROBOT_PAUSED", "ROBOT_PAUSED")
    assert drive["message"] == NebiRobotPausedError("move").message
    assert sit["message"] == NebiRobotPausedError("fold").message
    assert drive["hint"] == sit["hint"]
    assert drive["hint"].startswith(NebiRobotPausedError("move").hint), "the hint of nebi-lib comes first"
    assert drive["hint"].endswith("No command releases it.")


def test_an_estop_that_the_robot_does_not_confirm_warns(env, monkeypatch) -> None:
    call, _runtime, _fake, _ = env
    monkeypatch.setattr(MockNebiRobot, "apply_joystick_state", lambda self, state, **kwargs: None)
    r = call("estop")
    assert r["result"]["is_paused"] is False and "not confirmed" in r["result"]["summary"], r
    assert any("may still move" in w for w in r["warnings"]), r
    assert call("drive", direction="forward", distance=0.1)["error"]["code"] == "ROBOT_PAUSED"


def _cut_the_link(runtime, http) -> None:
    assert http.post("/api/sim/link_drop", json={"duration_sec": 20}).status_code == 200
    deadline = time.monotonic() + 10.0
    while runtime.manager.client.connected:
        assert time.monotonic() < deadline, "the link did not drop"
        time.sleep(0.05)


def test_an_estop_out_of_reach_waits_for_the_robot(env) -> None:
    call, runtime, _fake, http = env
    _cut_the_link(runtime, http)
    r = call("estop")
    assert r["ok"] and r["result"]["is_paused"] is None, r
    assert "goes out as soon as it is connected again" in r["result"]["summary"], r
    assert any("out of reach" in w for w in r["warnings"]), r
    assert runtime.manager.stop_asked


def test_a_paused_robot_out_of_reach_can_be_left_but_not_by_the_process_that_keeps_its_stop(env) -> None:
    """Its session is over already, and the stop waits in the daemon, which a new connection finds again."""
    call, runtime, _fake, http = env
    assert call("estop")["result"]["is_paused"] is True
    _cut_the_link(runtime, http)
    r = call("shutdown")
    assert r["error"]["code"] == "ROBOT_PAUSED" and r["exit_code"] == S.EXIT_SAFETY, r
    assert call("disconnect")["ok"]
    assert call("shutdown")["error"]["code"] == "ROBOT_PAUSED"
    assert http.post("/api/motion/resume").status_code == 200  # somebody takes the stop back
    assert call("shutdown")["ok"]


def test_nebi_down_passes_on_a_refusal_and_does_not_wait_for_the_daemon_to_stop(monkeypatch) -> None:
    refusal = {"ok": False, "command": "shutdown", "error": {"code": "ROBOT_PAUSED"}, "exit_code": S.EXIT_SAFETY}
    monkeypatch.setattr(cli, "ping", lambda port: {"agent": True, "pid": 1})
    monkeypatch.setattr(cli, "call", lambda port, command, args, timeout: dict(refusal))
    started = time.monotonic()
    assert cli.cmd_down(1) == {**refusal, "command": "down"}
    assert time.monotonic() - started < 1.0


def test_an_estop_from_the_cockpit_ends_a_running_move_for_good(env) -> None:
    call, runtime, _fake, http = env
    simulator = runtime.manager.simulator
    results: list[dict] = []
    move = threading.Thread(target=lambda: results.append(call("move", yaw=0.5, **{"for": 8})))
    move.start()
    deadline = time.monotonic() + 5.0
    while abs(simulator.yaw_rate_rps) < 0.05:
        assert time.monotonic() < deadline, "the move did not start"
        time.sleep(0.02)
    assert http.post("/api/motion/estop").json()["is_paused"] is True
    move.join(timeout=5.0)
    assert not move.is_alive() and results[0]["result"]["stopped_reason"] == "stopped", results

    assert http.post("/api/motion/resume").json()["is_paused"] is False
    heading = simulator.yaw_rad
    time.sleep(0.5)
    assert simulator.yaw_rad == pytest.approx(heading, abs=0.02)


def test_an_estop_during_a_gesture_that_changes_the_height_ends_it_and_says_that_the_height_stays(env) -> None:
    call, runtime, _fake, http = env
    joystick = runtime.manager.client.motion.joystick
    results: list[dict] = []
    gesture = threading.Thread(target=lambda: results.append(call("body", gesture="cower", silent=True)))
    gesture.start()
    deadline = time.monotonic() + 5.0
    while joystick.height > 0.2:
        assert time.monotonic() < deadline, "the gesture did not start"
        time.sleep(0.02)
    assert http.post("/api/motion/estop").json()["is_paused"] is True
    gesture.join(timeout=5.0)
    assert not gesture.is_alive() and results[0]["ok"], results
    assert "interrupted" in results[0]["result"]["summary"], results
    assert any("height" in w and "Resume" in w for w in results[0]["warnings"]), results
    assert joystick.height == pytest.approx(0.1, abs=0.02)  # restoring it is a movement, which nebi-lib refuses during the stop


def _headings(simulator, stop: threading.Event) -> float:
    """How far the simulator turns until `stop` is set, in degrees and to the left. Its own heading wraps at 180."""
    turned, last = 0.0, simulator.yaw_rad
    while not stop.is_set() or abs(simulator.yaw_rate_rps) > 0.01:
        time.sleep(0.01)
        turned += math.degrees((simulator.yaw_rad - last + math.pi) % (2 * math.pi) - math.pi)
        last = simulator.yaw_rad
    return turned


def test_turn_around_is_a_left_turn_of_180_degrees(env) -> None:
    call, runtime, _fake, _ = env
    simulator = runtime.manager.simulator
    answers = []
    for args in ({"direction": "around"}, {"direction": "left", "degrees": 180}):
        done, turned = threading.Event(), []
        watch = threading.Thread(target=lambda t=turned, d=done: t.append(_headings(simulator, d)))
        watch.start()
        answers.append(call("turn", **args))
        done.set()
        watch.join(timeout=5.0)
        assert turned[0] == pytest.approx(180, rel=0.15), answers[-1]
        assert simulator.joystick.rx == 0.0
    assert answers[0]["ok"] and answers[0]["result"] == answers[1]["result"], answers
    assert answers[0]["result"]["stopped_reason"] == "reached"
    assert (answers[0]["result"]["direction"], answers[0]["result"]["requested_deg"]) == ("left", 180.0)


def test_turn_around_goes_through_the_same_checks_as_any_turn(env) -> None:
    call, runtime, fake, _ = env
    _carry(runtime, fake, True)
    refused = call("turn", direction="left")["error"]["code"]
    assert refused and call("turn", direction="around")["error"]["code"] == refused
    _carry(runtime, fake, False)
    assert call("sit")["ok"]
    assert call("turn", direction="around")["error"]["code"] == "NOT_STANDING"
    for degrees in (0, 721):
        assert call("turn", direction="left", degrees=degrees, force=True)["error"]["code"] == "BAD_ARGUMENT"


def test_idle_life_waits_for_a_half_turn_asked_in_the_cockpit(env) -> None:
    """Its gestures push the sticks, which would end the turn."""
    _call, runtime, _fake, http = env
    with http.websocket_connect("/ws/control") as page:
        page.send_json({"type": "turn", "action": "start"})
        deadline = time.monotonic() + 5.0
        while not runtime.manager.client.motion.is_turning:
            assert time.monotonic() < deadline, "the turn did not start"
            time.sleep(0.01)
        assert runtime.idle.blocked() == "a motion is running"
    while runtime.idle.blocked() is not None:
        assert time.monotonic() < deadline, "idle life stays blocked"
        time.sleep(0.01)


def _push_a_stick(_call, http) -> None:
    with http.websocket_connect("/ws/control") as page:
        page.send_json({"type": "joystick", "ly": 0.3})
        time.sleep(0.2)


@pytest.mark.parametrize(
    ("end_it", "reason"),
    [
        (lambda _call, http: http.post("/api/motion/estop"), "emergency_stop"),
        (lambda call, _http: call("stop"), "stopped"),
        (_push_a_stick, "taken_over"),
    ],
    ids=["E-STOP", "nebi stop", "a stick of the cockpit"],
)
def test_turn_around_ends_early_and_the_reply_says_why(env, end_it, reason) -> None:
    call, runtime, _fake, http = env
    simulator = runtime.manager.simulator
    results: list[dict] = []
    turn = threading.Thread(target=lambda: results.append(call("turn", direction="around")))
    turn.start()
    deadline = time.monotonic() + 5.0
    while abs(simulator.yaw_rate_rps) < 0.3:
        assert time.monotonic() < deadline, "the turn did not start"
        time.sleep(0.02)
    end_it(call, http)
    turn.join(timeout=3.0)
    assert not turn.is_alive()
    assert results[0]["ok"] and results[0]["result"]["stopped_reason"] == reason, results
    assert results[0]["result"]["estimated_deg"] < 90 and reason in results[0]["result"]["summary"]
    assert runtime.manager.client.motion.joystick.rx == 0.0
