"""nebi's own carried-state source, tried on the simulator: off until a setting turns it on, then it tells from the robot's status
reports when the robot is tipped, jolted, shaken or pushed, `nebi status` names it, body moves and stunts are refused while it
says so, and it lets go after a calm spell. A robot that is commanded to move (a stick, a jump, a flip), that brakes or that
stands up or sits down is not carried.

The source only locks: it answers that the robot is carried, or that it does not know, and never that the robot is free. So with
the robot calm, turning it on changes nothing that was refused or allowed before, except what `nebi status` says.

The simulator's hands (`MockNebiRobot.tilt`, `shake`, `push`, `put_down`) do what a person does to a robot. Its status reports
come about 12 times a second, and everything below waits for the answer of `nebi status` instead of for a number of seconds. The
numbers that the texts say are the ones of those hands: a tilt of 30 degrees, a jolt of 14, a push at 0.5 m/s.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_extension import FakeEvents, FakeExtension
from nebi.simulator import MockNebiRobot
from nebi.types import RobotPostureState
from nebi_cli import cockpit_ext, pet_ops
from nebi_cli import spec as S
from nebi_cli.carried_source import CARRIED_SOURCE_OWNER, NO_SIGN_REASON, REASON_PREFIX
from nebi_cli.daemon import create_agent_app
from nebi_cli.extensions import AgentExtensionContext
from nebi_cli.runtime import AgentRuntime
from nebi_cockpit.cli import main as cockpit_main

OWNER_TEXT = "nebi-cli (--carried-source)"
FREE = f"{REASON_PREFIX}: {NO_SIGN_REASON}"  # what the source says of a robot that gives no sign of being carried
ISSUE_10 = "https://github.com/mmaudet/nebi/issues/10"


@dataclass
class Env:
    """The daemon on the simulator, through the same call that `nebi` makes."""

    call: Callable[..., dict[str, Any]]
    runtime: AgentRuntime
    sim: MockNebiRobot
    run: Callable[[Awaitable[Any]], Any]  # runs a coroutine in the daemon's loop, as a route of the cockpit does

    def carried(self) -> dict[str, Any]:
        """The `carried_state` of `nebi status`."""
        reply = self.call("status")
        assert reply["ok"], reply
        return reply["result"]["carried_state"]

    def until(self, wanted: Callable[[dict[str, Any]], bool], timeout: float = 10.0) -> dict[str, Any]:
        """Poll `nebi status` until its `carried_state` is one that `wanted` accepts; the state that it gave."""
        deadline = time.monotonic() + timeout
        while True:
            seen = self.carried()
            if wanted(seen):
                return seen
            assert time.monotonic() < deadline, (
                f"the carried state is still {seen['carried']} after {timeout} s: {seen['detail']}"
            )
            time.sleep(0.05)

    def until_carried(self, timeout: float = 10.0) -> dict[str, Any]:
        return self.until(lambda seen: seen["carried"] is True, timeout)

    def until_free(self, timeout: float = 10.0) -> dict[str, Any]:
        """The source has reports, and none of them is a sign of being carried: its answer is unknown, with that reason."""
        return self.until(lambda seen: seen["detail"] == FREE, timeout)

    def stays_uncarried_for(self, seconds: float) -> None:
        """Ask `nebi status` every 0.1 s: the robot is never carried. A lock lasts 2.5 s at least, so none is missed."""
        end = time.monotonic() + seconds
        while True:
            seen = self.carried()
            assert seen["carried"] is not True, seen["detail"]
            if time.monotonic() >= end:
                return
            time.sleep(0.1)

    def posture(self) -> str:
        """The posture that every reply carries in its `state`."""
        return self.call("status")["state"]["posture"]

    def wait_for_posture(self, name: str, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while self.posture() != name:
            assert time.monotonic() < deadline, f"the posture is {self.posture()}, not {name}"
            time.sleep(0.05)


class GestureExtension:
    """An extension with an event source and nothing else, so that it takes no part in the carried state: the idle life reacts to
    the gestures that a test pushes."""

    name = "gestures"

    def __init__(self) -> None:
        self.events = FakeEvents()

    def setup_agent(self, ctx: AgentExtensionContext) -> None:
        ctx.add_event_source(self.events)


def _daemon(tmp_path, monkeypatch, extensions, *installed: Any) -> tuple[FastAPI, AgentRuntime]:
    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    extensions(*installed)  # none, or only the ones that a test brings: the carried state is nebi's own or nobody's
    return create_agent_app(port=0)


@contextmanager
def _running(tmp_path, monkeypatch, extensions, *installed: Any) -> Iterator[Env]:
    """A daemon on the simulator that `nebi up --sim --carried-source` has started, standing, with a robot that gives no sign."""
    app, runtime = _daemon(tmp_path, monkeypatch, extensions, *installed)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        reply = call("connect", sim=True, carried_source=True)
        assert reply["ok"] and reply["result"]["carried_source"] is True, reply
        assert call("stand")["ok"]
        sim = runtime.manager.simulator
        assert sim is not None
        env = Env(call, runtime, sim, lambda coro: http.portal.call(lambda: coro))
        env.until_free()  # the first status reports have come
        yield env


@pytest.fixture()
def env(tmp_path, monkeypatch, extensions) -> Iterator[Env]:
    with _running(tmp_path, monkeypatch, extensions) as running:
        yield running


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
            if call("status")["result"]["carried_state"]["detail"] == FREE:
                break
            time.sleep(0.05)
        assert call("status")["result"]["carried_state"] == {"source": OWNER_TEXT, "carried": None, "detail": FREE}
    assert runtime.carried_source is not None and not runtime.carried_source.running  # the daemon's end ended it


def test_an_extension_that_tells_the_carried_state_keeps_its_place(tmp_path, monkeypatch, extensions) -> None:
    fake = FakeExtension()
    app, runtime = _daemon(tmp_path, monkeypatch, extensions, fake)
    with TestClient(app) as http:
        reply = http.post("/agent/call", json={"command": "connect", "args": {"sim": True, "carried_source": True}}).json()
        assert reply["ok"] and reply["result"]["carried_source"] is False
        assert any("--carried-source ignored" in w and "fake" in w for w in reply["warnings"]), reply
        assert runtime.carried_source is None
        status = http.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]["carried_state"]
        assert status["source"] == "fake" and status["detail"] == "fake"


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
    assert CARRIED_SOURCE_OWNER == OWNER_TEXT


# ------------------------------------------------------------------ a source that only locks: a robot that is calm


def test_a_robot_that_gives_no_sign_is_unknown_and_never_free_and_the_reason_says_why(env: Env) -> None:
    seen = env.carried()
    assert seen["carried"] is None  # not False: nobody checked on an LZ100 what its reports are when it is lifted
    assert seen["source"] == OWNER_TEXT and seen["detail"] == FREE
    assert seen["detail"].startswith("interlock: no sign of being carried")
    assert "does not say that the robot is free" in seen["detail"] and ISSUE_10 in seen["detail"]


@pytest.mark.parametrize(("stunt", "args"), [("jump", {}), ("flip", {"force": True})])
def test_a_stunt_is_refused_without_ignore_carried_as_it_is_with_no_source(env: Env, stunt: str, args: dict[str, Any]) -> None:
    reply = env.call(stunt, **args)
    assert reply["error"]["code"] == "CARRIED_UNKNOWN" and reply["exit_code"] == S.EXIT_SAFETY, reply
    assert reply["error"]["message"].startswith(
        f"Refusing `{stunt}`: cannot tell whether the robot is being held (interlock: no sign"
    )
    assert env.carried()["carried"] is None  # and nothing was sent: the robot is as it was


def test_a_body_move_goes_through_with_the_warning_that_the_state_is_unknown(env: Env) -> None:
    reply = env.call("drive", direction="forward", distance=0.1)
    assert reply["ok"], reply
    assert any(w == f"carried-check unavailable: {FREE}" for w in reply["warnings"]), reply


def test_the_idle_life_does_no_body_move_with_the_source_on_and_the_robot_calm(tmp_path, monkeypatch, extensions) -> None:
    """A gesture that waves back with a nod when the carried state is False gets its eyes only: the state is unknown."""
    gestures = GestureExtension()
    with _running(tmp_path, monkeypatch, extensions, gestures) as env:
        started = env.call("idle", action="start", silent=True, quiet_hours="0-0")  # no quiet hours: the nod is not held back
        assert started["ok"] and started["result"]["idle"] == "running", started
        time.sleep(0.5)  # the loop takes the position of the event source before it
        gestures.events.push("gesture", "a wave", gesture="palm")
        deadline = time.monotonic() + 10.0
        while not (recent := env.call("idle")["result"]["recent"]):
            assert time.monotonic() < deadline, "the idle life did not react to the gesture"
            time.sleep(0.1)
        assert [entry["did"] for entry in recent] == ["waved back (wink)"], recent  # not "waved back (wink + nod)"
        assert env.call("idle", action="stop")["result"]["idle"] == "stopped"


# ------------------------------------------------------------------ the four triggers, on the simulator


def test_a_robot_that_is_tipped_to_30_degrees_is_carried(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    seen = env.until_carried()
    assert seen["source"] == OWNER_TEXT
    assert seen["detail"] == "interlock: picked up or tipped (pitch 30.0, roll 0.0 degrees)"


def test_a_robot_that_is_jolted_by_14_degrees_is_carried(env: Env) -> None:
    env.sim.tilt(pitch_deg=14.0)  # in one report, from level: a step of 14 degrees, to a tilt of 14
    assert env.until_carried()["detail"] == "interlock: jolted (14.0 degrees in one report, to pitch 14.0, roll 0.0)"


def test_a_robot_that_is_shaken_is_carried(env: Env) -> None:
    env.sim.shake(amplitude_deg=7.0, hz=3.0, seconds=4.0)  # a tilt of 7 degrees at most: neither a tilt nor a jolt
    detail = env.until_carried()["detail"]
    found = re.fullmatch(r"interlock: carried or shaken \((\d+) swings in 1\.6 s\)", detail)
    assert found and int(found[1]) >= 3, detail


def test_a_robot_that_is_pushed_at_half_a_metre_a_second_is_carried(env: Env) -> None:
    env.sim.push(0.5, seconds=4.0)
    assert env.until_carried()["detail"] == "interlock: moving at 0.50 m/s that nobody commanded (pushed, or carried level)"


# ------------------------------------------------------------------ the release, and what a carried robot is refused


def test_the_robot_is_let_go_after_2_5_seconds_of_calm_and_not_before(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    env.until_carried()
    env.sim.put_down()
    put_down_at = time.monotonic()
    time.sleep(1.0)
    assert env.carried()["carried"] is True  # a second of calm is not enough
    env.until_free()  # unknown again, and not False
    assert time.monotonic() - put_down_at >= 2.5


def test_body_moves_and_stunts_are_refused_while_the_robot_is_carried_and_say_why(env: Env) -> None:
    env.sim.tilt(pitch_deg=30.0)
    env.until_carried()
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
    driven = env.call("drive", direction="forward", **{"for": 1.5}, speed=0.5)  # half a stick: 1 m/s, 3 times the limit
    assert driven["ok"], driven
    turned = env.call("turn", direction="left", degrees=45)
    assert turned["ok"], turned
    env.stays_uncarried_for(3.0)  # the robot brakes, and 1.8 s after the last stick the speed counts again


@pytest.mark.parametrize(("stunt", "args"), [("jump", {}), ("flip", {"force": True})])
def test_a_jump_or_a_flip_that_was_commanded_does_not_lock_the_robot(env: Env, stunt: str, args: dict[str, Any]) -> None:
    """On the simulator a flip turns the pitch through a full circle in 0.75 s, which the interlock locks on without the grace of
    a stunt (a pitch of 352 degrees). A jump does not tip it: only its posture changes, so this test would pass without the grace
    for a jump, and test_a_robot_that_is_tipped_just_after_a_jump_was_sent... is the one that tries it where it starts. The grace
    of a flip lasts 5 s, and the robot is asked until it is over."""
    reply = env.call(stunt, ignore_carried=True, **args)  # the stunt of a calm robot needs the option: its state is unknown
    assert reply["ok"], reply
    assert any("carried-check unavailable" in w for w in reply["warnings"]), reply
    env.stays_uncarried_for(6.0 if stunt == "flip" else 3.0)


def test_a_robot_that_is_tipped_just_after_a_jump_was_sent_is_not_carried_until_the_grace_of_the_jump_is_over(env: Env) -> None:
    """The cockpit's jump button and the gamepad send a jump through `MotionController.jump` and not through `nebi jump`, and the
    source is told of that too: here the hands tip the robot at once, as the tilt of a jump would, for the 1.5 s of its grace. The
    simulator's jump changes the posture, which lets the tilt limit rise from 22 to 44 degrees for 3 s: so the hands tip it to 60
    degrees, which only the grace of the stunt gets past."""
    client = env.runtime.manager.client
    assert client is not None
    sent_at = time.monotonic()
    env.run(client.motion.jump())
    env.sim.tilt(pitch_deg=60.0)
    while time.monotonic() - sent_at < 1.2:
        assert env.carried()["carried"] is not True
        time.sleep(0.1)
    seen = env.until_carried()
    assert time.monotonic() - sent_at >= 1.5
    assert seen["detail"] == "interlock: picked up or tipped (pitch 60.0, roll 0.0 degrees)"


@pytest.mark.parametrize("command", ["sit", "stand"])
def test_a_robot_that_sits_down_or_stands_up_may_lean_for_3_seconds(env: Env, command: str) -> None:
    """beni-lab lets the tilt limit rise from 22 to 44 degrees for 3 seconds after the posture changes. The simulator does not
    model the transition: it changes `robot_state` at once, and the robot does not lean while it does. So the lean comes from the
    hands, and they tip the robot at the instant that the simulator takes the new posture, which is as near to "during" as it
    goes: a real `nebi sit` or `nebi stand` (with --no-wait, which does not wait for the posture), and no wait between the change
    and the lean, so that the first reports that are tipped are the ones that carry the new posture. A lean of 35 degrees is no
    tilt for 3 seconds from the change of posture, and counts as one when they are over. What an LZ100 reports while it stands up
    or sits down was not checked (https://github.com/mmaudet/nebi/issues/10)."""
    if command == "stand":
        assert env.call("sit")["ok"]
        env.wait_for_posture("FOLDED")
    assert env.call(command, no_wait=True)["ok"]
    taken = RobotPostureState.FOLDED if command == "sit" else RobotPostureState.BALANCING
    deadline = time.monotonic() + 5.0
    while env.sim.posture_state != taken:  # the simulator takes it as soon as the stand-or-fold stick reaches it
        assert time.monotonic() < deadline, f"the simulator is {env.sim.posture_state.name}, and not {taken.name}"
        time.sleep(0.001)
    env.sim.tilt(pitch_deg=35.0)
    leaning_since = time.monotonic()
    env.stays_uncarried_for(1.0)
    seen = env.until_carried()
    assert time.monotonic() - leaning_since >= 2.0  # the grace of 3 s began before the lean did
    assert seen["detail"] == "interlock: picked up or tipped (pitch 35.0, roll 0.0 degrees)"


def test_the_carried_state_is_unknown_once_the_link_to_the_robot_is_ended(env: Env) -> None:
    source = env.runtime.carried_source
    assert source is not None and source.running
    assert env.call("disconnect")["ok"]
    seen = env.until(lambda state: state["detail"] == f"{REASON_PREFIX}: no link to the robot")
    assert seen["carried"] is None
