"""What keeps a lock or Spotlight alive when `nebi` started it: the follow watchdog of the server behind it wants a sign of
life from somebody. `nebi track` returns at once, and its reply says that the lock ends 2 s later when neither a cockpit page
nor a heartbeat is there. `nebi follow` sends the heartbeats itself until it ends, and releases the target then."""

from __future__ import annotations

import asyncio
import functools
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from nebi.domains.tracking import TrackingController
from nebi.sim import topics
from nebi.simulator import MockNebiRobot
from nebi.types import CameraSubMode, MissionId, PetSubMode
from nebi_cli.daemon import create_agent_app

Call = Callable[..., dict[str, Any]]
TIMEOUT_S = 0.5  # the watchdog's 2 s, and the 2 s after which a status shows a request, shortened for the tests
MODE_SHOWN_WITHIN_S = 0.1  # its 0.5 s, the same


@pytest.fixture()
def daemon() -> Iterator[tuple[Call, TestClient, MockNebiRobot]]:
    """`call(command, **args)` on the agent API with the simulator behind it, the HTTP client of the same server, and the
    simulator itself."""
    app, runtime = create_agent_app(port=0)
    watchdog = runtime.manager.watchdog
    watchdog.timeout_s = watchdog.shown_within_s = TIMEOUT_S
    watchdog.mode_shown_within_s = MODE_SHOWN_WITHIN_S
    watchdog.retry_s, watchdog.poll_s = 0.2, 0.02
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        yield call, http, runtime.manager.simulator


def wait_for(pred: Callable[[], object], timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return bool(pred())


def in_manual_without_target(sim: MockNebiRobot) -> bool:
    return not sim.tracking_enabled and sim.mission_id == int(MissionId.CAMERA) and sim.sub_mode == int(CameraSubMode.MANUAL)


def in_spotlight(sim: MockNebiRobot) -> bool:
    return bool(sim.tracking_enabled) and sim.sub_mode == int(CameraSubMode.SPOTLIGHT)


@pytest.fixture()
def spotlight_answers_late(monkeypatch) -> Callable[[float], None]:
    """`spotlight_answers_late(seconds)`: the robot is in Spotlight that long before the server knows it."""
    set_follow_mode = TrackingController.set_follow_mode

    def delay(seconds: float) -> None:
        async def answer_late(self: TrackingController, *args: Any, **kwargs: Any) -> dict[str, Any]:
            ack = await set_follow_mode(self, *args, **kwargs)
            await asyncio.sleep(seconds)
            return ack

        monkeypatch.setattr(TrackingController, "set_follow_mode", answer_late)

    return delay


def test_track_says_that_its_lock_lasts_only_while_a_page_or_a_heartbeat_is_there(daemon) -> None:
    call, _http, sim = daemon
    reply = call("track", target="0.5,0.5")
    assert reply["ok"] and reply["result"]["locked_point"] == [0.5, 0.5]  # what it returned before is unchanged
    (note,) = [w for w in reply["warnings"] if "heartbeat" in w]
    assert "cockpit page" in note and "`nebi follow`" in note and "/api/control/heartbeat" in note and f"{TIMEOUT_S:g} s" in note
    assert wait_for(lambda: sim.tracking_enabled)


def test_a_lock_started_through_the_agent_api_is_released_when_nobody_controls_it(daemon) -> None:
    call, http, sim = daemon
    assert call("track", target="0.5,0.5")["ok"]
    assert wait_for(lambda: sim.tracking_enabled)  # like the robot, it starts a moment after the acknowledgement
    assert wait_for(lambda: in_manual_without_target(sim))
    assert wait_for(lambda: not http.get("/api/status").json()["control"]["armed"])  # the telemetry confirmed it
    assert http.get("/api/status").json()["control"]["last_stop"]["reason"].startswith("no control client answered")


def test_the_release_of_a_lock_leaves_the_robot_in_the_mode_that_somebody_put_it_in_since(daemon) -> None:
    call, http, sim = daemon
    http.app.state.manager.watchdog.timeout_s = 1.0  # the simulator reports its mode every 0.4 s, a real robot every 0.1 s
    assert call("stand")["ok"]  # ego asks for it
    assert call("track", target="0.5,0.5")["ok"]
    assert wait_for(lambda: sim.tracking_enabled)
    assert call("mode", mode="ego")["ok"]
    assert wait_for(lambda: not sim.tracking_enabled)
    time.sleep(1.0)
    assert sim.sub_mode == int(CameraSubMode.EGO_INTERACTION)


def test_a_script_that_heartbeats_keeps_the_lock_of_nebi_track(daemon) -> None:
    call, http, sim = daemon
    assert call("track", target="0.5,0.5")["ok"]
    for _ in range(int(4 * TIMEOUT_S / 0.1)):  # four times the timeout
        assert http.post("/api/control/heartbeat").status_code == 200
        time.sleep(0.1)
    assert sim.tracking_enabled
    assert wait_for(lambda: in_manual_without_target(sim))  # and it is released once the script stops


# --------------------------------------------------------------------- `follow` through the agent API


def test_through_the_agent_api_a_follow_needs_a_duration(daemon) -> None:
    """Nobody can interrupt it there, and a request that returned at once would leave a follow of 2 s behind it."""
    call, _http, sim = daemon
    reply = call("follow", style="spotlight")
    assert reply["error"]["code"] == "BAD_ARGUMENT" and "--for" in reply["error"]["hint"], reply
    for bad in ({"for": 0}, {"for": 3600}, {"for": 5, "detach": True}):
        assert call("follow", style="spotlight", **bad)["error"]["code"] == "BAD_ARGUMENT", bad
    time.sleep(0.2)
    assert in_manual_without_target(sim)  # nothing was sent


def test_a_follow_lasts_for_its_duration_then_releases_the_target(daemon) -> None:
    call, _http, sim = daemon
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", **{"for": 4 * TIMEOUT_S})
        assert wait_for(lambda: in_spotlight(sim))
        assert not wait_for(lambda: not in_spotlight(sim), timeout=3 * TIMEOUT_S)  # the watchdog alone would have ended it
        result = reply.result(timeout=5.0)["result"]
    assert (result["style"], result["stopped_reason"]) == ("spotlight", "duration")
    assert 4 * TIMEOUT_S <= result["held_s"] < 4 * TIMEOUT_S + 1
    assert in_manual_without_target(sim)


def test_a_follow_ends_when_somebody_else_releases_the_target(daemon) -> None:
    call, _http, sim = daemon
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", **{"for": 20})
        assert wait_for(lambda: in_spotlight(sim))
        time.sleep(2 * TIMEOUT_S)  # past its start, whose end is another one
        assert call("unfollow")["ok"]
        result = reply.result(timeout=5.0)["result"]
    assert result["stopped_reason"] == "released" and result["held_s"] < 5


@pytest.mark.parametrize(
    ("mode", "where"),
    [
        ("companion", (MissionId.PET, PetSubMode.COMPANION)),
        ("ego", (MissionId.CAMERA, CameraSubMode.EGO_INTERACTION)),
        ("manual", (MissionId.CAMERA, CameraSubMode.MANUAL)),
    ],
)
def test_a_follow_ends_when_somebody_puts_the_robot_in_another_mode_and_leaves_it_there(daemon, mode, where) -> None:
    """The target is released: the simulator keeps it otherwise."""
    call, _http, sim = daemon
    assert call("stand")["ok"]  # ego asks for it
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", **{"for": 20})
        assert wait_for(lambda: in_spotlight(sim))
        time.sleep(2 * TIMEOUT_S)  # the robot's status has shown Spotlight
        assert call("mode", mode=mode)["ok"]
        assert reply.result(timeout=5.0)["result"]["stopped_reason"] == "released"
    assert not sim.tracking_enabled and (sim.mission_id, sim.sub_mode) == where
    time.sleep(2 * TIMEOUT_S)  # nor does the watchdog take it back
    assert (sim.mission_id, sim.sub_mode) == where


def test_the_watchdog_waits_for_a_follow_whose_robot_is_slow_to_start_tracking(daemon, monkeypatch) -> None:
    call, _http, sim = daemon
    monkeypatch.setattr(topics, "SIM_TRACKING_START_S", 3 * TIMEOUT_S)
    result = call("follow", style="spotlight", **{"for": 1})["result"]
    assert result["stopped_reason"] == "duration" and in_manual_without_target(sim)


@pytest.mark.parametrize("end", ["unfollow", "follow_end", "stop", "estop"])
def test_a_follow_that_is_ended_while_the_robot_enters_spotlight_puts_it_back_in_manual(
    daemon, spotlight_answers_late, end
) -> None:
    """A page keeps the watchdog quiet, so nothing else would."""
    call, http, sim = daemon
    spotlight_answers_late(2 * TIMEOUT_S)
    with http.websocket_connect("/ws/control") as page, ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert wait_for(lambda: in_spotlight(sim))
        assert call(end)["ok"]
        while not reply.done():
            page.receive_text()
            page.send_text('{"type": "heartbeat"}')
        assert reply.result()["error"]["code"] == "FOLLOW_CANCELLED"
        assert in_manual_without_target(sim)


def test_a_follow_that_an_estop_ends_as_it_starts_leaves_the_target_that_somebody_selected_since(
    daemon, spotlight_answers_late
) -> None:
    """It learns about the E-STOP when the robot answers, and the robot holds the new selection by then."""
    call, http, sim = daemon
    spotlight_answers_late(4 * TIMEOUT_S)
    with http.websocket_connect("/ws/control") as page, ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert wait_for(lambda: in_spotlight(sim))
        assert call("estop")["ok"]
        assert call("track", target="202")["ok"]  # the pet, while the follow locked the nearest person
        while not reply.done():
            page.receive_text()
            page.send_text('{"type": "heartbeat"}')
        assert reply.result()["error"]["code"] == "FOLLOW_CANCELLED"
        assert wait_for(lambda: sim.locked_target_id == 202, timeout=1.0) and in_spotlight(sim)


def test_a_follow_that_starts_while_another_runs_takes_its_place(daemon) -> None:
    """The first one used to go on, and its end ended the second one."""
    call, _http, sim = daemon
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(call, "follow", style="spotlight", **{"for": 2})
        assert wait_for(lambda: in_spotlight(sim))
        time.sleep(0.5)  # past its start: one that is still starting is cancelled
        second = call("follow", style="spotlight", **{"for": 4})
        assert first.result(timeout=1.0)["result"]["stopped_reason"] == "released"
    assert second["result"]["stopped_reason"] == "duration" and second["result"]["held_s"] >= 4.0


def test_a_stop_that_does_not_reach_the_robot_is_asked_again_whoever_is_watching(daemon, monkeypatch) -> None:
    """The reply of `nebi stop` does not wait for the robot, and an open page would keep the follow alive."""
    call, http, sim = daemon
    with http.websocket_connect("/ws/control") as page:
        assert call("follow", style="spotlight", detach=True)["ok"]
        with monkeypatch.context() as patch:
            for topic in ("/cmd/mission/request", "/cmd/tracking/ctrl_cmd"):
                patch.setitem(topics.TOPIC_HANDLERS, topic, (lambda *_: None, True))
            assert call("stop")["result"]["releasing_target"] is True
        deadline = time.monotonic() + 8 * TIMEOUT_S
        while not in_manual_without_target(sim) and time.monotonic() < deadline:
            page.receive_text()
            page.send_text('{"type": "heartbeat"}')
        assert in_manual_without_target(sim)


def test_a_follow_that_is_ended_while_it_starts_leaves_the_robot_in_the_mode_that_somebody_put_it_in_since(
    daemon, spotlight_answers_late
) -> None:
    call, _http, sim = daemon
    assert call("stand")["ok"]  # ego asks for it
    spotlight_answers_late(1.5)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reply = pool.submit(call, "follow", style="spotlight", detach=True)
        assert wait_for(lambda: in_spotlight(sim))
        assert call("mode", mode="ego")["ok"] and call("stop")["ok"]
        assert reply.result(timeout=5.0)["error"]["code"] == "FOLLOW_CANCELLED"
    assert not sim.tracking_enabled and sim.sub_mode == int(CameraSubMode.EGO_INTERACTION)


@pytest.mark.parametrize("end", ["unfollow", "follow_end"])
def test_a_release_that_the_robot_answers_late_does_not_end_the_next_follow(daemon, monkeypatch, end) -> None:
    call, _http, sim = daemon
    assert call("follow", style="spotlight", detach=True)["ok"]
    publish = sim.bus.publish

    def answer_the_release_late(topic: str, **fields: Any) -> None:
        if topic == "/cmd/tracking/ctrl_cmd_ack" and not fields["start_tracking"]:
            asyncio.get_running_loop().call_later(1.0, functools.partial(publish, topic, **fields))
        else:
            publish(topic, **fields)

    monkeypatch.setattr(sim.bus, "publish", answer_the_release_late)
    with ThreadPoolExecutor(max_workers=2) as pool:
        release = pool.submit(call, end)
        assert wait_for(lambda: not sim.tracking_enabled)
        follow = pool.submit(call, "follow", style="spotlight", **{"for": 2})
        assert release.result(timeout=5.0)["ok"]
        assert follow.result(timeout=10.0)["result"]["stopped_reason"] == "duration"


def test_the_end_of_a_follow_does_not_stop_whoever_drives(daemon) -> None:
    """Spotlight leaves the sticks to the driver, who may be another `nebi`."""
    call, _http, sim = daemon
    assert call("stand")["ok"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        drive = pool.submit(call, "drive", direction="backward", **{"for": 3})
        assert call("follow", style="spotlight", **{"for": 1})["result"]["stopped_reason"] == "duration"
        assert in_manual_without_target(sim) and not drive.done()
        assert drive.result(timeout=10.0)["result"]["stopped_reason"] == "duration"


def test_a_detached_follow_returns_at_once_and_says_what_keeps_it_alive(daemon) -> None:
    call, _http, sim = daemon
    reply = call("follow", style="spotlight", detach=True)
    assert reply["ok"] and "cockpit page" in reply["result"]["lasts"] and reply["result"]["stop_with"] == "nebi unfollow"
    assert in_spotlight(sim)
    assert wait_for(lambda: in_manual_without_target(sim))


# --------------------------------------------------------------------- `nebi follow`, the process


@pytest.fixture()
def served(tmp_path, monkeypatch) -> Iterator[tuple[Callable[..., subprocess.Popen[str]], MockNebiRobot]]:
    """`nebi(*argv)` starts the real CLI against a real server that has a simulator, with the watchdog's own 2 s."""
    app, runtime = create_agent_app(port=0)
    listener = socket.create_server(("127.0.0.1", 0))
    monkeypatch.setenv("NEBI_PORT", str(listener.getsockname()[1]))
    monkeypatch.setenv("NEBI_CONFIG", str(tmp_path / "agent.json"))
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]})
    thread.start()
    started: list[subprocess.Popen[str]] = []
    # A shell's background job ignores SIGINT, and the processes started here would too.
    old_sigint = signal.signal(signal.SIGINT, signal.default_int_handler)

    def nebi(*argv: str) -> subprocess.Popen[str]:
        command = [sys.executable, "-m", "nebi_cli.cli", *argv]
        started.append(subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        return started[-1]

    try:
        assert wait_for(lambda: server.started, timeout=10.0)
        sys_out, _ = nebi("up", "--sim").communicate(timeout=30.0)
        assert json.loads(sys_out)["ok"], sys_out
        yield nebi, runtime.manager.simulator
    finally:
        for process in started:
            if process.poll() is None:
                process.kill()  # also one that a test froze
            process.communicate()
        signal.signal(signal.SIGINT, old_sigint)
        server.should_exit = True
        thread.join(timeout=15.0)


def start_call(command: str, **args: Any) -> http.client.HTTPConnection:
    """Send a call to the agent API of the `served` server. Its caller can read the reply on the connection, or hang up."""
    caller = http.client.HTTPConnection("127.0.0.1", int(os.environ["NEBI_PORT"]), timeout=10.0)
    body = json.dumps({"command": command, "args": args})
    caller.request("POST", "/agent/call", body, {"Content-Type": "application/json"})
    return caller


def test_a_follow_of_the_agent_api_ends_when_its_caller_hangs_up(served) -> None:
    """The daemon keeps it alive for the caller, so the watchdog would not end it."""
    _nebi, sim = served
    caller = start_call("follow", style="spotlight", **{"for": 60})
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    assert not wait_for(lambda: not in_spotlight(sim), timeout=2.6)
    caller.close()
    assert wait_for(lambda: in_manual_without_target(sim), timeout=1.5)


@pytest.mark.parametrize("hangs_up", [True, False], ids=["whose caller hung up", "whose caller waits"])
def test_a_follow_that_was_stopped_as_it_started_does_not_end_the_next_one(served, spotlight_answers_late, hangs_up) -> None:
    """It learns that it is over when the robot answers, and the next one is there by then."""
    _nebi, sim = served
    spotlight_answers_late(1.5)
    first = start_call("follow", style="spotlight", **{"for": 60})
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    if hangs_up:
        first.close()
    assert json.loads(start_call("stop").getresponse().read())["ok"]
    assert wait_for(lambda: in_manual_without_target(sim))
    second = start_call("follow", style="spotlight", **{"for": 60})
    assert wait_for(lambda: in_spotlight(sim))
    if not hangs_up:
        assert json.loads(first.getresponse().read())["error"]["code"] == "FOLLOW_CANCELLED"
    assert not wait_for(lambda: not in_spotlight(sim), timeout=2.5)
    second.close()


def test_a_follow_whose_caller_hung_up_as_it_started_leaves_the_one_that_the_caller_asked_for_again(
    served, spotlight_answers_late
) -> None:
    """Nothing ended in between, so both used to have the same number."""
    _nebi, sim = served
    spotlight_answers_late(1.5)
    first = start_call("follow", style="spotlight", **{"for": 60})
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    first.close()
    second = start_call("follow", style="spotlight", **{"for": 60})
    assert not wait_for(lambda: not in_spotlight(sim), timeout=3.0)  # past the moment when the first one gives up
    second.close()


def test_nebi_follow_holds_spotlight_for_its_duration(served) -> None:
    nebi, sim = served
    follow = nebi("follow", "spotlight", "--for", "3s")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    assert not wait_for(lambda: not in_spotlight(sim), timeout=2.6)  # more than the watchdog's 2 s
    out, _err = follow.communicate(timeout=10.0)
    reply = json.loads(out)
    assert follow.returncode == 0 and reply["result"]["stopped_reason"] == "duration", reply
    assert 3.0 <= reply["result"]["held_s"] < 4.0 and "lasts" not in reply["result"]
    assert in_manual_without_target(sim) and reply["state"]["mode"] == "MANUAL"


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_nebi_follow_releases_the_target_when_it_is_interrupted(served, sig) -> None:
    nebi, sim = served
    follow = nebi("follow", "spotlight")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    assert not wait_for(lambda: not in_spotlight(sim), timeout=2.6)  # it has no end of its own
    follow.send_signal(sig)
    out, _err = follow.communicate(timeout=10.0)
    assert follow.returncode == 0 and json.loads(out)["result"]["stopped_reason"] == "interrupted", out
    assert in_manual_without_target(sim)


def test_nebi_follow_that_is_interrupted_while_it_starts_releases_the_target_too(served, spotlight_answers_late) -> None:
    nebi, sim = served
    spotlight_answers_late(1.5)
    follow = nebi("follow", "spotlight")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    follow.send_signal(signal.SIGINT)
    out, _err = follow.communicate(timeout=10.0)
    assert follow.returncode == 130 and json.loads(out)["error"]["code"] == "INTERRUPTED", out
    assert in_manual_without_target(sim)


@pytest.mark.parametrize("ended_by", ["unfollow", "stop", "mode companion"])
def test_nebi_follow_says_when_somebody_else_ended_it(served, ended_by) -> None:
    nebi, sim = served
    follow = nebi("follow", "spotlight", "--for", "60s")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    time.sleep(1.0)  # past its start, whose end is another one
    nebi(*ended_by.split()).communicate(timeout=10.0)
    out, _err = follow.communicate(timeout=10.0)
    assert follow.returncode == 0 and json.loads(out)["result"]["stopped_reason"] == "released", out
    assert not sim.tracking_enabled and sim.mission_id == int(MissionId.PET if "mode" in ended_by else MissionId.CAMERA)


def test_nebi_follow_that_somebody_ended_leaves_alone_what_was_started_since(served) -> None:
    nebi, sim = served
    follow = nebi("follow", "spotlight", "--for", "60s")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    time.sleep(1.0)  # past its start, whose end is another one
    out, _err = nebi("run", "stop", "track 0.5,0.5").communicate(timeout=10.0)
    assert json.loads(out)["ok"], out
    server = http.client.HTTPConnection("127.0.0.1", int(os.environ["NEBI_PORT"]), timeout=10.0)

    def ended_without_the_new_lock() -> bool:
        """A script keeps that lock alive meanwhile. The robot starts to track a moment after the selection."""
        server.request("POST", "/api/control/heartbeat")
        server.getresponse().read()
        time.sleep(0.1)
        return follow.poll() is not None and sim.tracking_enabled

    assert wait_for(ended_without_the_new_lock, timeout=5.0)
    assert json.loads(follow.communicate()[0])["result"]["stopped_reason"] == "released"
    server.close()


@pytest.mark.parametrize("sig", [signal.SIGKILL, signal.SIGSTOP])
def test_the_watchdog_ends_a_nebi_follow_that_is_killed_or_frozen(served, sig) -> None:
    nebi, sim = served
    follow = nebi("follow", "spotlight", "--for", "60s")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    os.kill(follow.pid, sig)
    assert wait_for(lambda: in_manual_without_target(sim), timeout=4.0)  # 2 s, then the robot's own time to answer


def test_nebi_follow_that_is_killed_while_the_robot_starts_to_track_never_tracks(served, monkeypatch) -> None:
    """The daemon notices that its caller is gone, instead of keeping the watchdog quiet until the end of the start."""
    nebi, sim = served
    monkeypatch.setattr(topics, "SIM_TRACKING_START_S", 1.5)
    follow = nebi("follow", "spotlight", "--for", "60s")
    assert wait_for(lambda: sim.tracking_start is not None, timeout=10.0)
    follow.kill()
    assert not wait_for(lambda: sim.tracking_enabled, timeout=2.5)


def test_nebi_follow_that_is_killed_while_the_robot_enters_spotlight_leaves_it_at_once(served, spotlight_answers_late) -> None:
    nebi, sim = served
    spotlight_answers_late(1.5)
    follow = nebi("follow", "spotlight", "--for", "60s")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    follow.kill()
    assert wait_for(lambda: in_manual_without_target(sim), timeout=2.7)  # the watchdog alone would take 2 s more


def test_nebi_follow_that_is_cut_short_is_an_error_so_that_a_batch_stops(served) -> None:
    nebi, sim = served
    run = nebi("run", "follow spotlight --for 60s", "track 0.5,0.5")
    assert wait_for(lambda: in_spotlight(sim), timeout=10.0)
    run.send_signal(signal.SIGINT)
    out, _err = run.communicate(timeout=10.0)
    reply = json.loads(out)
    assert run.returncode == 130 and len(reply["result"]["steps"]) == 1, reply
    assert reply["result"]["steps"][0]["error"]["code"] == "INTERRUPTED"
    assert in_manual_without_target(sim)


@pytest.mark.parametrize("duration", ["0s", "-3s"])
def test_nebi_follow_refuses_a_duration_that_is_already_over(served, duration) -> None:
    """Before it selects anybody: there would be a lock, Spotlight and a release for nothing."""
    nebi, sim = served
    out, _err = nebi("follow", "spotlight", f"--for={duration}").communicate(timeout=10.0)
    reply = json.loads(out)
    assert reply["ok"] is False and reply["error"]["code"] in ("BAD_ARGUMENT", "USAGE") and "warnings" not in reply, reply
    assert in_manual_without_target(sim)


def test_in_a_batch_nebi_follow_needs_a_duration(served) -> None:
    nebi, sim = served
    out, _err = nebi("run", "follow spotlight").communicate(timeout=10.0)
    (step,) = json.loads(out)["result"]["steps"]
    assert step["error"]["code"] == "BAD_ARGUMENT" and "--for" in step["error"]["hint"], step
    assert in_manual_without_target(sim)
