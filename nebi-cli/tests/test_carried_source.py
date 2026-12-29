"""nebi's own carried-state source, tried on the simulator: off until a setting turns it on, then it tells from the robot's status
reports when the robot is tipped, jolted, shaken or pushed, `nebi status` names it, body moves and stunts are refused while it
says so, and it lets go after a calm spell. A robot that is commanded to move, that brakes or that stands up or sits down is not
carried.

The simulator's hands (`MockNebiRobot.tilt`, `shake`, `push`, `put_down`) do what a person does to a robot. Its status reports come
about 12 times a second, and everything below waits for the answer of `nebi status` instead of for a number of seconds. The numbers
that the texts say are the ones of those hands: a tilt of 30 degrees, a jolt of 14, a push at 0.5 m/s.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cli import cli as nebi_cli
from nebi_cli import cockpit_ext, pet_ops
from nebi_cli import spec as S
from nebi_cli.carried_source import OWNER
from nebi_cli.cli import build_parser
from nebi_cli.daemon import create_agent_app
from nebi_cli.runtime import AgentRuntime
from nebi_cockpit.cli import main as cockpit_main

OWNER_TEXT = "nebi-cli (--carried-source)"


@dataclass
class Env:
    """The daemon on the simulator, through the same call that `nebi` makes."""

    call: Callable[..., dict[str, Any]]
    runtime: AgentRuntime
    sim: MockNebiRobot

    def carried(self) -> dict[str, Any]:
        """The `carried_state` of `nebi status`."""
        reply = self.call("status")
        assert reply["ok"], reply
        return reply["result"]["carried_state"]

    def until(self, wanted: bool | None, timeout: float = 10.0) -> dict[str, Any]:
        """Poll `nebi status` until the robot is carried (True), free (False) or unknown (None); the state that it gave."""
        deadline = time.monotonic() + timeout
        while True:
            seen = self.carried()
            if seen["carried"] is wanted:
                return seen
            assert time.monotonic() < deadline, f"carried is still {seen['carried']} after {timeout} s: {seen['detail']}"
            time.sleep(0.05)

    def posture(self) -> str:
        """The posture that every reply carries in its `state`."""
        return self.call("status")["state"]["posture"]

    def wait_for_posture(self, name: str, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while self.posture() != name:
            assert time.monotonic() < deadline, f"the posture is {self.posture()}, not {name}"
            time.sleep(0.05)


def _daemon(tmp_path, monkeypatch, extensions) -> tuple[FastAPI, AgentRuntime]:
    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    extensions()  # none: the core only, so the carried state is nebi's own or nobody's
    return create_agent_app(port=0)


@pytest.fixture()
def env(tmp_path, monkeypatch, extensions) -> Iterator[Env]:
    """A daemon on the simulator that `nebi up --sim --carried-source` has started, standing."""
    app, runtime = _daemon(tmp_path, monkeypatch, extensions)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        reply = call("connect", sim=True, carried_source=True)
        assert reply["ok"] and reply["result"]["carried_source"] is True, reply
        assert call("stand")["ok"]
        sim = runtime.manager.simulator
        assert sim is not None
        seen = Env(call, runtime, sim)
        seen.until(False)  # the first status reports have come
        yield seen


# ------------------------------------------------------------------ off by default, and what turns it on


def test_the_carried_state_is_unknown_until_nebi_up_turns_the_source_on(tmp_path, monkeypatch, extensions) -> None:
    app, runtime = _daemon(tmp_path, monkeypatch, extensions)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"] and call("stand")["ok"]
        assert runtime.carried_source is None
        unknown = call("status")["result"]["carried_state"]
        assert unknown["source"] is None and unknown["carried"] is None
        assert unknown["detail"].startswith("no carried-state source") and "--carried-source" in unknown["detail"]

        again = call("connect", sim=True, carried_source=True)  # the link stays, and the source starts
        assert again["ok"] and again["result"]["already_connected"] is True and again["result"]["carried_source"] is True
        for _ in range(100):
            if call("status")["result"]["carried_state"]["carried"] is False:
                break
            time.sleep(0.05)
        free = call("status")["result"]["carried_state"]
        assert free == {"source": OWNER_TEXT, "carried": False, "detail": "interlock: no sign of being carried"}
    assert runtime.carried_source is not None and not runtime.carried_source.running  # the daemon's end ended it


def test_an_extension_that_tells_the_carried_state_keeps_its_place(tmp_path, monkeypatch, extensions) -> None:
    from fake_extension import FakeExtension

    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    fake = FakeExtension()
    extensions(fake)
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        reply = http.post("/agent/call", json={"command": "connect", "args": {"sim": True, "carried_source": True}}).json()
        assert reply["ok"] and reply["result"]["carried_source"] is False
        assert any("--carried-source ignored" in w and "fake" in w for w in reply["warnings"]), reply
        assert runtime.carried_source is None
        status = http.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]["carried_state"]
        assert status["source"] == "fake" and status["detail"] == "fake"


def test_the_option_is_one_of_nebi_up_and_goes_to_the_daemon_without_being_saved(monkeypatch) -> None:
    ns = build_parser().parse_args(["up", "--sim", "--carried-source"])
    assert ns.carried_source is True
    assert build_parser().parse_args(["up", "--sim"]).carried_source is False

    sent: list[dict[str, Any]] = []
    saved: list[dict[str, Any]] = []
    monkeypatch.setattr(nebi_cli, "load_config", lambda: {})
    monkeypatch.setattr(nebi_cli, "save_config", saved.append)
    monkeypatch.setattr(nebi_cli, "daemon_alive", lambda _port: True)
    monkeypatch.setattr(nebi_cli, "call", lambda _port, _cmd, args, **_kw: sent.append(args) or {"ok": True, "result": {}})
    assert nebi_cli.cmd_up(ns, 18999, [])["ok"]
    assert sent == [{"sim": True, "carried_source": True}]
    assert saved == [{"target": {"sim": True}}]  # the target, and not the option: it is asked for each time

    sent.clear()
    assert nebi_cli.cmd_up(build_parser().parse_args(["up", "--sim"]), 18999, [])["ok"]
    assert sent == [{"sim": True}]


def test_nebi_cockpit_serve_takes_the_option_and_turns_the_source_on(monkeypatch, extensions) -> None:
    extensions(cockpit_ext.extension)
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    cockpit_main(["serve", "--sim", "--port", "18899", "--carried-source"])
    cockpit_main(["serve", "--sim", "--port", "18899"])
    on, off = served
    assert on.state.carried_source is True and off.state.carried_source is False
    assert on.state.agent.carried_source is not None and off.state.agent.carried_source is None
    with TestClient(on, base_url="http://127.0.0.1:18899") as tc:
        status = tc.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]["carried_state"]
        assert status["source"] == OWNER_TEXT
    with TestClient(off, base_url="http://127.0.0.1:18899") as tc:
        status = tc.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]["carried_state"]
        assert status["source"] is None and status["carried"] is None


def test_the_source_has_a_name_that_nebi_status_gives() -> None:
    assert OWNER == OWNER_TEXT


# ------------------------------------------------------------------ the four triggers, on the simulator


def test_a_robot_that_is_tipped_to_30_degrees_is_carried(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    seen = env.until(True)
    assert seen["source"] == OWNER_TEXT
    assert seen["detail"] == "interlock: picked up or tipped (pitch 30.0, roll 0.0 degrees)"
    assert env.runtime.carried_source is not None and env.runtime.carried_source.interlock.engagements == 1


def test_a_robot_that_is_jolted_by_14_degrees_is_carried(env: Env) -> None:
    env.sim.tilt(pitch_deg=14.0)  # in one report, from level: a step of 14 degrees, to a tilt of 14
    assert env.until(True)["detail"] == "interlock: jolted (14.0 degrees in one report, to pitch 14.0, roll 0.0)"


def test_a_robot_that_is_shaken_is_carried(env: Env) -> None:
    env.sim.shake(amplitude_deg=7.0, hz=3.0, seconds=4.0)  # a tilt of 7 degrees at most: neither a tilt nor a jolt
    detail = env.until(True)["detail"]
    found = re.fullmatch(r"interlock: carried or shaken \((\d+) swings in 1\.6 s\)", detail)
    assert found and int(found[1]) >= 3, detail


def test_a_robot_that_is_pushed_at_half_a_metre_a_second_is_carried(env: Env) -> None:
    env.sim.push(0.5, seconds=4.0)
    assert env.until(True)["detail"] == "interlock: moving at 0.50 m/s that nobody commanded (pushed, or carried level)"


# ------------------------------------------------------------------ the release, and what a carried robot is refused


def test_the_robot_is_let_go_after_2_5_seconds_of_calm_and_not_before(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    env.until(True)
    env.sim.put_down()
    put_down_at = time.monotonic()
    time.sleep(1.0)
    assert env.carried()["carried"] is True  # a second of calm is not enough
    env.until(False)
    assert time.monotonic() - put_down_at >= 2.5
    assert env.runtime.carried_source is not None and env.runtime.carried_source.interlock.engagements == 1


def test_body_moves_and_stunts_are_refused_while_the_robot_is_carried_and_say_why(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    env.until(True)
    for cmd, args in (
        ("drive", {"direction": "forward", "distance": 0.2}),
        ("turn", {"direction": "left", "degrees": 10}),
        ("jump", {}),
        ("flip", {"force": True}),
    ):
        reply = env.call(cmd, **args)
        assert reply["error"]["code"] == "BEING_CARRIED" and reply["exit_code"] == S.EXIT_SAFETY, (cmd, reply)
        assert reply["error"]["message"] == (
            "Refusing to move: the robot is being carried / held in the air "
            "(interlock: picked up or tipped (pitch 30.0, roll 0.0 degrees))."
        )
    assert env.call("tilt", direction="up", **{"for": 0.2})["ok"]  # the camera only: allowed while carried
    moved = env.call("drive", direction="forward", distance=0.1, ignore_carried=True)
    assert moved["ok"], moved
    assert any("(interlock: picked up or tipped" in w and "--ignore-carried" in w for w in moved["warnings"]), moved


# ------------------------------------------------------------------ what is not carried


def test_a_robot_that_drives_turns_and_brakes_is_not_carried(env: Env) -> None:
    driven = env.call(
        "drive", direction="forward", **{"for": 1.5}, speed=0.5
    )  # half a stick: 1 m/s on the simulator, 3 times the limit
    assert driven["ok"], driven
    turned = env.call("turn", direction="left", degrees=45)
    assert turned["ok"], turned
    end = time.monotonic() + 3.0  # the robot brakes, and 1.8 s after the last stick the speed counts again
    while time.monotonic() < end:
        assert env.carried()["carried"] is False
        time.sleep(0.1)
    assert env.runtime.carried_source is not None and env.runtime.carried_source.interlock.engagements == 0


@pytest.mark.parametrize("command", ["sit", "stand"])
def test_a_robot_that_sits_down_or_stands_up_may_lean_for_3_seconds(env: Env, command: str) -> None:
    """beni-lab lets the tilt limit rise from 22 to 44 degrees for 3 seconds after the posture changes. The simulator does not lean
    when its posture changes, so the hands lean it once the posture has changed: a lean of 35 degrees is no tilt for 3 seconds
    after the change, and counts as one when they are over."""
    if command == "stand":
        assert env.call("sit")["ok"]
        env.wait_for_posture("FOLDED")
    assert env.call(command)["ok"]
    env.wait_for_posture("FOLDED" if command == "sit" else "BALANCING")
    env.sim.tilt(pitch_deg=35.0)
    leaning_since = time.monotonic()
    time.sleep(1.0)
    assert env.carried()["carried"] is False and env.runtime.carried_source.interlock.engagements == 0  # type: ignore[union-attr]
    seen = env.until(True)
    assert time.monotonic() - leaning_since >= 2.0  # the grace of 3 s began before the lean did
    assert seen["detail"] == "interlock: picked up or tipped (pitch 35.0, roll 0.0 degrees)"


def test_the_carried_state_is_unknown_once_the_link_to_the_robot_is_ended(env: Env) -> None:
    source = env.runtime.carried_source
    assert source is not None and source.running
    assert env.call("disconnect")["ok"]
    assert env.until(None)["detail"] == "interlock: no link to the robot"
