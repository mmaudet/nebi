"""`nebi gear soft`, `nebi gear sport`, `nebi dock` and `nebi undock` refuse, and nothing that nebi-cli says offers docking.

Mondo's reference (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`) names the two bits of the
speed gear in `/cmd/rc/joystick` `nav_flag`, and lists no sub-mode 1 for the Pet mission in `/cmd/mission/request`, where
nebi sent 1 to dock and 2 to undock and the reference gives 2 to the docking. Nobody has checked any of it on an LZ100
(https://github.com/mmaudet/nebi/issues/10; the refusals are https://github.com/mmaudet/nebi/issues/122). nebi-lib writes
the reasons once (`SPEED_GEAR_REFUSAL_REASON` and `DOCK_REFUSAL_REASON`, which tests of nebi-lib pin), and these tests ask
for the code and for the name of the reference. They watch what the simulator is sent: the commands that it received, and
the gear that the joystick words of the motion layer carry. The raw `nebi req` and `nebi pub` of the Pet dock and undock
are in `test_agent_raw_topics.py`.

The guide, the command table, `nebi care` and `nebi info` no longer offer to dock the robot, and the hint of a robot that
is locked by its charging cable no longer says to undock it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib import resources
from typing import Any

import pytest
from fastapi.testclient import TestClient

import nebi.sim.robot as sim_robot
from nebi.simulator import MockNebiRobot
from nebi.transport.ucp import UcpEndpointSession
from nebi_cli import spec as S
from nebi_cli.cli import build_parser
from nebi_cli.daemon import create_agent_app

STANDARD_OF_THE_SIMULATOR = 2  # the simulator counts Soft 1, Standard 2, Sport 3
STANDARD_ON_THE_WIRE = 1  # the wire counts Soft 0, Standard 1, Sport 2, and sends Default as Standard


@dataclass
class Daemon:
    """The daemon on the simulator, the commands that the simulator received and the words that the motion layer sent."""

    http: TestClient
    simulator: MockNebiRobot
    received: list[str]
    words: list[int]

    def __call__(self, command: str, **args: Any) -> dict[str, Any]:
        return dict(self.http.post("/agent/call", json={"command": command, "args": args}).json())

    def mission_requests(self) -> list[str]:
        return [topic for topic in self.received if topic == "/cmd/mission/request"]

    def gears_on_the_wire(self) -> set[int]:
        """The gear (bits 56 and 57) of every word that the motion layer sent, at about 50 a second."""
        return {(word >> 56) & 3 for word in self.words}


@pytest.fixture()
def daemon(monkeypatch: pytest.MonkeyPatch) -> Iterator[Daemon]:
    received: list[str] = []
    words: list[int] = []
    dispatch = sim_robot.dispatch_app_topic
    hand_over = UcpEndpointSession.send_joystick_word

    def recording(robot: Any, topic: str, msg: Any, seq: int) -> None:
        if topic.startswith("/cmd/"):
            received.append(topic)
        dispatch(robot, topic, msg, seq)

    def by_the_session(session: UcpEndpointSession, word: int) -> None:
        words.append(word)
        hand_over(session, word)

    monkeypatch.setattr(sim_robot, "dispatch_app_topic", recording)
    monkeypatch.setattr(UcpEndpointSession, "send_joystick_word", by_the_session)
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        assert http.post("/agent/call", json={"command": "connect", "args": {"sim": True}}).json()["ok"]
        simulator = runtime.manager.simulator
        assert simulator is not None
        yield Daemon(http, simulator, received, words)


def wait_until(predicate: Callable[[], object], what: str, timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, f"{what} did not happen in time"
        time.sleep(0.05)


@pytest.mark.parametrize("gear", ["soft", "sport"])
def test_gear_soft_and_sport_refuse_naming_the_reference_and_no_word_carries_them(daemon: Daemon, gear: str) -> None:
    wait_until(lambda: daemon.words, "the stream of the motion layer")

    r = daemon("gear", gear=gear)

    assert r["ok"] is False
    assert r["exit_code"] == S.EXIT_FAILED
    error = r["error"]
    assert error["code"] == "SPEED_GEAR_UNSUPPORTED"
    assert "nav_flag" in error["message"] and "Mondo's reference" in error["message"]
    assert "nebi gear standard" in error["hint"]
    time.sleep(0.4)  # twenty words or so go out meanwhile: one of them would carry the gear that was asked for
    assert daemon.gears_on_the_wire() == {STANDARD_ON_THE_WIRE}
    assert daemon.simulator.speed_gear == STANDARD_OF_THE_SIMULATOR
    assert r["state"]["gear"] == "standard"  # nebi's own setting did not change either


def test_gear_standard_goes_through_and_is_what_the_words_carry(daemon: Daemon) -> None:
    r = daemon("gear", gear="standard")

    assert r["ok"] is True, r
    assert r["result"] == {"gear": "standard"}
    time.sleep(0.2)
    assert daemon.gears_on_the_wire() == {STANDARD_ON_THE_WIRE}
    assert daemon.simulator.speed_gear == STANDARD_OF_THE_SIMULATOR


@pytest.mark.parametrize("command", ["dock", "undock"])
@pytest.mark.parametrize("args", [{}, {"ignore_carried": True}])
def test_dock_and_undock_refuse_naming_the_reference_and_send_no_mission_request(
    daemon: Daemon, command: str, args: dict[str, bool]
) -> None:
    mission = (daemon.simulator.mission_id, daemon.simulator.sub_mode)

    r = daemon(command, **args)

    assert r["ok"] is False
    assert r["exit_code"] == S.EXIT_FAILED
    error = r["error"]
    assert error["code"] == "DOCK_UNSUPPORTED"
    assert "Mondo's reference" in error["message"] and "no sub-mode 1" in error["message"]
    assert "charging cable" in error["hint"] and "`--force`" in error["hint"]
    time.sleep(0.3)
    assert daemon.mission_requests() == []
    assert (daemon.simulator.mission_id, daemon.simulator.sub_mode) == mission


@pytest.mark.parametrize("command", ["dock", "undock"])
def test_dock_and_undock_give_the_same_answer_while_the_robot_is_paused(daemon: Daemon, command: str) -> None:
    """Nothing would go out after a Resume, so a stop that holds does not turn the refusal into ROBOT_PAUSED."""
    assert daemon("estop")["result"]["is_paused"] is True

    r = daemon(command)

    assert r["error"]["code"] == "DOCK_UNSUPPORTED"
    assert daemon.mission_requests() == []
    assert daemon.simulator.paused


def test_the_command_table_says_what_is_refused_and_gives_no_example_that_is(daemon: Daemon) -> None:
    gear = S.schema_dict("gear")["commands"][0]
    assert "Refused with" not in gear["summary"]  # it is the soft and sport of it that is refused, and the summary says so
    assert "Soft and sport are refused with SPEED_GEAR_UNSUPPORTED" in gear["summary"]
    assert "nav_flag" in gear["summary"]
    assert list(gear["examples"]) == ["nebi gear standard"]
    assert [list(a["choices"]) for a in gear["args"]] == [
        ["soft", "standard", "sport"]
    ]  # a refusal is more use than a usage error

    for name in ("dock", "undock"):
        entry = S.schema_dict(name)["commands"][0]
        assert entry["summary"].startswith("Refused with DOCK_UNSUPPORTED")
        assert "Mondo's reference" in entry["summary"]
        assert list(entry["examples"]) == []
        assert (entry["moves_robot"], entry["motion_kind"]) == (False, "")  # the refusal is the answer in every state
        assert "wait docked=true" not in entry["summary"]


def test_the_help_of_gear_shows_no_example_of_soft_and_dock_shows_none_at_all(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["gear", "--help"])
    shown = capsys.readouterr().out
    assert "nebi gear standard" in shown
    assert "nebi gear soft" not in shown

    for command in ("dock", "undock"):
        with pytest.raises(SystemExit):
            build_parser().parse_args([command, "--help"])
        shown = capsys.readouterr().out
        assert "examples:" not in shown
        assert "nebi dock && nebi wait" not in shown


def test_the_guide_no_longer_says_to_dock_and_says_that_dock_is_refused() -> None:
    guide = resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8")

    assert "Go charge" not in guide
    assert "nebi dock && nebi wait" not in guide
    assert "(or `nebi dock`)" not in guide
    assert "10. Before ending a session: `nebi stop` and `nebi sit`.\n" in guide
    assert "(stand, drive, turn, move, height, mode, follow, body, jump, flip)" in guide  # rule 7 lists no dock or undock
    text = " ".join(guide.split())  # the guide is wrapped, and where it breaks a line is not what is asked
    assert "`nebi dock` and `nebi undock` are refused with `DOCK_UNSUPPORTED` and send nothing" in text
    assert "a raw `nebi req` or `nebi pub` of `/cmd/mission/request` with `--force`" in text  # the one way that sends them
    assert "ask a person to plug in the USB-C cable" in text


@pytest.mark.parametrize(
    ("charge", "headline"),
    [(14.0, "battery critical"), (25.0, "battery low")],
)
def test_nebi_care_asks_for_a_person_to_plug_it_in_and_never_says_to_dock(daemon: Daemon, charge: float, headline: str) -> None:
    daemon.simulator.battery_soc = charge
    wait_until(lambda: daemon("state")["state"]["battery"] == round(charge), "the battery in the telemetry")

    advice = daemon("care")["result"]["advice"]

    said = [line for line in advice if line.startswith(headline)]
    assert len(said) == 1 and "plug in USB-C" in said[0]
    assert all("dock" not in line.lower() and "head for" not in line for line in advice)


def test_nebi_info_does_not_list_docking_among_the_capabilities(daemon: Daemon) -> None:
    capabilities = daemon("info")["result"]["capabilities"]

    assert "dock" not in capabilities
    assert {"drive", "posture", "camera", "vision", "led_eyes", "speaker"} <= set(capabilities)  # the rest of the list stays


def test_the_hint_of_a_robot_locked_by_its_charging_cable_does_not_say_to_undock_it(daemon: Daemon) -> None:
    assert daemon("sit")["ok"]
    daemon.simulator.charging = True  # the cable is plugged in: a folded robot that charges reports itself locked
    wait_until(lambda: daemon("state")["state"].get("charging") is True, "the charging state in the telemetry")

    r = daemon("drive", direction="forward", distance="20cm")

    assert r["ok"] is False
    assert r["error"]["code"] == "ROBOT_CHARGING_LOCKED"
    assert r["error"]["hint"] == "Unplug the charging cable, then `nebi stand`."
    assert r["exit_code"] == S.EXIT_SAFETY
