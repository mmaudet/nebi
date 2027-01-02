"""`nebi up`, `nebi tools status`, `nebi tools tap` and `nebi setup-wifi` say what the first heartbeat of each session carries,
and warn when the first posture report differs from it (https://github.com/mmaudet/nebi/issues/123).

The commands run against the simulator. Its address keeps no latch, so the tests that need one give it a key with
PYNEBI_LATCH_FORCE_KEY, as the address of a robot has, and a latch file in the folder of the test: neither the file nor the
folder of the user is read or written. A robot that "something else" changed is one whose posture the test sets and that has
seen no joystick word since (`simulate_restart`): the simulator obeys a word at once, so a robot that an app changed with words
would obey the first heartbeat before the first report reaches the client, and the report would agree with it."""

from __future__ import annotations

import asyncio
import functools
import json
import sys
import time
from collections.abc import AsyncIterator
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.ble import NebiBleClient
from nebi.client import AsyncNebiClient
from nebi.md_ts import MdTsIdentityStore
from nebi.sim.ble import MockBlePeripheral
from nebi.simulator import MockNebiRobot
from nebi.types import RobotPostureState
from nebi_cli import spec, tools
from nebi_cli.daemon import create_agent_app

KEY = "robot-under-test"
NEW_SESSION = "bit 58 at 0 (not paused), a new session starts with no pause"
KEYLESS = "bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, so it starts at 0"
NOBODY_SAID = "Nobody said whether the robot is seated or standing"  # the warning of a session that nobody answered for
OTHER_ROBOT = "192.0.2.20"  # a documentation address (RFC 5737)
WARNING = (
    "The first posture report of this session from 127.0.0.1:{port} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). The robot may have been changed outside nebi since nebi last sent to it (the official app, a button of the "
    "robot or of the remote). This warning changes no bit and sends nothing."
)
WARNING_BORROWED = (
    "The first posture report of this session from 127.0.0.1:{port} says {report}, but the heartbeats carried bit 59 at {bit} "
    "({meaning}). Nebi had no entry of its own for this robot, so bit 59 was borrowed from the entry of 192.0.2.20: a guess, not "
    "a value that nebi sent to this robot. This warning changes no bit and sends nothing."
)
FOLDED_WITH_LATCH_0 = {"folded": True, "latch": False, "report": "FOLDED", "meaning": "stand"}
STANDING_WITH_LATCH_1 = {"folded": False, "latch": True, "report": "BALANCING", "meaning": "fold"}


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Neither the identity file nor the stand or fold latch of the user is used, whatever a test connects to."""
    monkeypatch.setattr("nebi_cockpit.connection_manager.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))  # `nebi up`
    monkeypatch.setattr("nebi.client.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setattr(tools, "DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))
    monkeypatch.delenv("PYNEBI_LATCH_FORCE_KEY", raising=False)
    return tmp_path / "latch.json"


@pytest.fixture()
async def sim() -> AsyncIterator[MockNebiRobot]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=12)
    await sim.start()
    try:
        yield sim
    finally:
        await sim.stop()


@pytest.fixture()
def on_the_simulator(monkeypatch: pytest.MonkeyPatch, sim: MockNebiRobot) -> MockNebiRobot:
    """`nebi tools status` and `tap` connect to the simulator, whatever address and ports they are given."""

    class OnTheSimulator(AsyncNebiClient):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**{**kwargs, **sim.client_kwargs()})

    monkeypatch.setattr(tools, "AsyncNebiClient", OnTheSimulator)
    return sim


def keep_latch(path: Path, *, fold: bool, saved_ago: float, key: str = KEY) -> None:
    """The latch file of a robot that nebi sent `fold` to `saved_ago` seconds ago."""
    path.write_text(json.dumps({"robots": {key: {"stand_up_fold": fold, "saved_at": time.time() - saved_ago}}}))


def text_of(path: Path) -> str:
    return path.read_text()


def changed_from_outside(sim: MockNebiRobot, *, folded: bool) -> None:
    """A robot that a button of its own folded or stood up: the simulator is told its posture and has seen no word since."""
    sim.posture_state = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING
    sim.simulate_restart()


async def tool(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[dict[str, Any], list[str]]:
    """`nebi tools <argv>` the way `tools.main` runs it: the report on stdout, and the lines that it said on stderr."""
    try:
        await asyncio.to_thread(tools.main, list(argv), prog="nebi tools")
    except SystemExit as exit_:
        assert exit_.code in (0, None), exit_.code
    captured = capsys.readouterr()
    return json.loads(captured.out), captured.err.splitlines()


def heartbeat_lines(stderr: list[str]) -> list[str]:
    return [line for line in stderr if "First heartbeat to " in line]


def warnings(stderr: list[str]) -> list[str]:
    """The warnings of a first posture report that differs. These tests give no answer to "is Nebi seated or standing?", so each
    command also warns of that: it is left out here, and `test_posture_answer.py` pins it."""
    return [line for line in stderr if line.startswith("[nebi] warning: ") and NOBODY_SAID not in line]


# --- nebi tools status ------------------------------------------------------------------------------------------------------


async def test_status_says_the_two_bits_and_where_they_come_from_on_stderr_and_in_its_report(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True, saved_ago=7500.0)
    changed_from_outside(on_the_simulator, folded=True)  # folded, and nebi sent the fold: all agrees

    report, stderr = await tool(capsys, "status")

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["bit_58"], facts["latch_key"], facts["latch_source"], facts["latch_entry"]) == (
        1,
        0,
        KEY,
        "own",
        KEY,
    )
    assert 7500.0 <= facts["latch_age_s"] < 7530.0
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at 1 (fold), the last value nebi sent to {KEY}, saved 2 h 5 min ago; "
        f"{NEW_SESSION}"
    )
    assert facts["line"] == line
    assert heartbeat_lines(stderr) == [f"[nebi] {line}"]
    assert report["first_report_warning"] is None and warnings(stderr) == []
    assert "ping" in report and "telemetry" in report  # what it printed before is still there


@pytest.mark.parametrize("case", [FOLDED_WITH_LATCH_0, STANDING_WITH_LATCH_1], ids=["folded, latch 0", "standing, latch 1"])
async def test_status_warns_once_of_a_first_report_that_differs_and_names_both_values(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    case: dict[str, Any],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=case["latch"], saved_ago=60.0)
    changed_from_outside(on_the_simulator, folded=case["folded"])

    report, stderr = await tool(capsys, "status")

    port = report["first_heartbeat"]["target"].split(":")[1]
    expected = WARNING.format(port=port, report=case["report"], bit=int(case["latch"]), meaning=case["meaning"])
    assert report["first_report_warning"] == expected
    assert warnings(stderr) == [f"[nebi] warning: {expected}"]


@pytest.mark.parametrize(("folded", "latch"), [(True, True), (False, False)], ids=["folded, latch 1", "standing, latch 0"])
async def test_status_does_not_warn_when_the_first_report_agrees_with_the_heartbeats(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    folded: bool,
    latch: bool,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=latch, saved_ago=60.0)
    changed_from_outside(on_the_simulator, folded=folded)

    report, stderr = await tool(capsys, "status")

    assert report["first_report_warning"] is None and warnings(stderr) == []
    assert len(heartbeat_lines(stderr)) == 1


async def test_status_on_an_address_that_keeps_no_latch_says_so(
    on_the_simulator: MockNebiRobot, capsys: pytest.CaptureFixture[str]
) -> None:
    report, stderr = await tool(capsys, "status")

    facts = report["first_heartbeat"]
    assert (facts["latch_key"], facts["latch_source"], facts["bit_59"]) == (None, "none", 0)
    assert stderr[0] == f"[nebi] First heartbeat to {facts['target']}: {KEYLESS}; {NEW_SESSION}"


async def test_status_says_when_the_value_of_bit_59_is_borrowed_from_another_robot(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False, saved_ago=600.0, key=OTHER_ROBOT)

    report, stderr = await tool(capsys, "status")

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"], facts["latch_entry"]) == (0, "borrowed", "192.0.2.20")
    assert heartbeat_lines(stderr) == [
        f"[nebi] First heartbeat to {facts['target']}: bit 59 at 0 (stand), borrowed from the entry of 192.0.2.20, the "
        f"latest one, saved 10 min 0 s ago, as there is none for {KEY}; {NEW_SESSION}"
    ]


async def test_status_warns_that_bit_59_was_a_guess_when_nebi_had_no_entry_of_its_own_for_the_robot(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False, saved_ago=600.0, key=OTHER_ROBOT)
    changed_from_outside(on_the_simulator, folded=True)

    report, stderr = await tool(capsys, "status")

    port = report["first_heartbeat"]["target"].split(":")[1]
    expected = WARNING_BORROWED.format(port=port, report="FOLDED", bit=0, meaning="stand")
    assert report["first_report_warning"] == expected
    assert warnings(stderr) == [f"[nebi] warning: {expected}"]


# --- nebi tools tap ---------------------------------------------------------------------------------------------------------


async def test_tap_says_the_line_on_stderr_and_has_the_facts_in_its_report(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False, saved_ago=30.0)

    report, stderr = await tool(capsys, "tap", "--duration", "1.2", "--output", str(tmp_path / "rec.jsonl"))

    facts = report["first_heartbeat"]
    assert (facts["bit_59"], facts["bit_58"], facts["latch_source"], facts["kept_stop"]) == (0, 0, "own", None)
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at 0 (stand), the last value nebi sent to {KEY}, saved 30 s ago; "
        f"{NEW_SESSION}"
    )
    assert facts["line"] == line
    assert heartbeat_lines(stderr) == [f"[nebi] {line}"]
    assert report["first_report_warning"] is None
    assert report["sent"] == {  # the line is not a command: what the tap sends has not changed
        "/cmd/common/get_version_req": 1,
        "/cmd/robot/sn_req": 1,
        "/status/hms/query_active": 1,
    }


@pytest.mark.parametrize("case", [FOLDED_WITH_LATCH_0, STANDING_WITH_LATCH_1], ids=["folded, latch 0", "standing, latch 1"])
async def test_tap_warns_once_in_both_cases_where_the_latch_is_wrong_and_changes_nothing(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    case: dict[str, Any],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=case["latch"], saved_ago=60.0)
    written = text_of(nothing_of_the_user_is_used)
    changed_from_outside(on_the_simulator, folded=case["folded"])
    posture = on_the_simulator.posture_state

    report, stderr = await tool(capsys, "tap", "--duration", "1.5", "--output", str(tmp_path / "rec.jsonl"))

    port = report["first_heartbeat"]["target"].split(":")[1]
    expected = WARNING.format(port=port, report=case["report"], bit=int(case["latch"]), meaning=case["meaning"])
    assert report["first_report_warning"] == expected
    assert warnings(stderr) == [f"[nebi] warning: {expected}"]  # once, though the robot went on reporting for a second
    assert on_the_simulator.posture_state == posture  # nothing was sent that moves the robot
    assert text_of(nothing_of_the_user_is_used) == written  # and the latch is as it was


@pytest.mark.parametrize(("folded", "latch"), [(True, True), (False, False)], ids=["folded, latch 1", "standing, latch 0"])
async def test_tap_does_not_warn_when_the_latch_matches(
    on_the_simulator: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    folded: bool,
    latch: bool,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=latch, saved_ago=60.0)
    changed_from_outside(on_the_simulator, folded=folded)

    report, stderr = await tool(capsys, "tap", "--duration", "1.2", "--output", str(tmp_path / "rec.jsonl"))

    assert report["first_report_warning"] is None and warnings(stderr) == []
    assert report["first_heartbeat"]["bit_59"] == int(latch)


# --- nebi up ----------------------------------------------------------------------------------------------------------------


def test_nebi_up_and_nebi_status_carry_the_facts_and_the_warning_of_the_session(
    monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False, saved_ago=7500.0)
    app, runtime = create_agent_app(port=0)

    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            answer: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return answer

        up = call("connect", sim=True)  # the standing simulator, and nebi sent a stand: all agrees
        assert up["ok"], up
        facts = up["result"]["first_heartbeat"]
        assert (facts["bit_59"], facts["latch_source"], facts["kept_stop"]) == (0, "own", None)
        assert facts["line"] == (
            f"First heartbeat to {facts['target']}: bit 59 at 0 (stand), the last value nebi sent to {KEY}, saved 2 h 5 min ago; "
            f"{NEW_SESSION}"
        )
        assert up["result"]["first_report_warning"] is None and "warnings" not in up

        assert call("disconnect")["ok"]
        changed_from_outside(runtime.manager.simulator, folded=True)  # a button folded it while nebi was away
        up = call("connect", sim=True)
        status = call("status")

    port = up["result"]["first_heartbeat"]["target"].split(":")[1]
    warning = WARNING.format(port=port, report="FOLDED", bit=0, meaning="stand")
    assert up["result"]["first_report_warning"] == warning
    assert up["warnings"] == [warning]  # the reply of `nebi up` says it
    assert status["result"]["first_report_warning"] == warning  # and `nebi status` shows it afterwards
    assert status["result"]["first_heartbeat"] == up["result"]["first_heartbeat"]


def test_a_nebi_up_of_a_session_that_is_already_up_does_not_say_its_warning_or_its_facts_again(
    monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=False, saved_ago=60.0)
    app, runtime = create_agent_app(port=0)

    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            answer: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return answer

        assert call("connect", sim=True)["ok"]
        assert call("disconnect")["ok"]
        changed_from_outside(runtime.manager.simulator, folded=True)  # a button folded it while nebi was away
        made = call("connect", sim=True)  # this call makes the session
        again = call("connect", sim=True)  # and this one finds it there
        status = call("status")

    port = made["result"]["first_heartbeat"]["target"].split(":")[1]
    warning = WARNING.format(port=port, report="FOLDED", bit=0, meaning="stand")
    assert made["result"]["already_connected"] is False and made["warnings"] == [warning]
    assert again["ok"] and again["result"]["already_connected"] is True
    assert "first_heartbeat" not in again["result"] and "first_report_warning" not in again["result"]
    assert "warnings" not in again
    assert status["result"]["first_report_warning"] == warning  # `nebi status` still gives them, as data
    assert status["result"]["first_heartbeat"] == made["result"]["first_heartbeat"]


# --- nebi setup-wifi --------------------------------------------------------------------------------------------------------

HOTSPOT_PASSWORD = "hotspot-pass-4711"
HOME_PASSWORD = "home-wifi-pass-5150"


@pytest.fixture()
async def simulated_robot(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, sim: MockNebiRobot) -> AsyncIterator[MockNebiRobot]:
    """The robot that `nebi setup-wifi` provisions: the simulator, whose BLE peripheral gives out HOTSPOT_PASSWORD. No
    Bluetooth, no host Wi-Fi switch, and not the saved Wi-Fi of the user."""
    monkeypatch.setitem(sys.modules, "bleak", None)  # `import bleak` raises: only the simulator's peripheral can answer

    def switch_host_wifi(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("the host Wi-Fi must not be switched")

    monkeypatch.setattr("nebi.onboarding.join_os_wifi", switch_host_wifi)
    monkeypatch.setattr(tools, "WIFI_CREDENTIALS", tmp_path / "wifi.json")
    sim.ble_peripheral.password = HOTSPOT_PASSWORD
    peripheral = MockBlePeripheral(ssid="Nebi-SIM001", password=HOTSPOT_PASSWORD)
    monkeypatch.setattr(tools, "NebiBleClient", functools.partial(NebiBleClient, mock_peripheral=peripheral))

    class OnTheSimulator(AsyncNebiClient):
        @classmethod
        async def pair_ble_and_provision_home_wifi(cls, *args: Any, **kwargs: Any) -> Any:
            return await super().pair_ble_and_provision_home_wifi(*args, simulator=sim, **kwargs)

    monkeypatch.setattr(tools, "AsyncNebiClient", OnTheSimulator)
    return sim


async def test_setup_wifi_says_the_first_heartbeat_of_each_session_it_opens(
    simulated_robot: MockNebiRobot,
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True, saved_ago=120.0)

    result, stderr = await tool(
        capsys, "setup-wifi", "--ssid", "Studio-5G", "--password", HOME_PASSWORD, "--wait-button-sec", "2", "--no-os-wifi-switch"
    )

    assert result["ok"] is True
    heartbeats = result["provision"]["first_heartbeats"]
    # One session: the simulator keeps it when it hands off to the home network. A robot has two, the one on its hotspot and the
    # one on the home network, which the report lists in order.
    assert len(heartbeats) == 1
    for facts in heartbeats:
        assert (facts["bit_59"], facts["bit_58"], facts["latch_source"]) == (1, 0, "own")
        assert f"[nebi] {facts['line']}" in stderr
    assert len(heartbeat_lines(stderr)) == len(heartbeats)
    assert HOME_PASSWORD not in json.dumps(result) and HOTSPOT_PASSWORD not in json.dumps(result)


# --- what the guide and the spec say ----------------------------------------------------------------------------------------


def test_the_guide_has_a_rule_after_rule_8_that_nothing_else_should_move_or_pause_the_robot_between_two_sessions() -> None:
    guide = " ".join(resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8").split())
    eight, nine, ten = (
        guide.index("8. `nebi estop`"),
        guide.index("9. Between two nebi sessions"),
        guide.index("10. Before ending"),
    )
    assert eight < nine < ten  # the new rule is between the old ones, which are numbered from 1 to 11 without a gap
    assert guide.index("11. Only pass `--force`") > ten
    rule = guide[nine:ten]
    for phrase in (
        "nothing else should move or pause the robot: not the official app, not a button of the robot or of its remote",
        "carries the stand or fold value that nebi last sent to this robot, and no pause",
        "the next connect can stand it up, fold it or release the pause "
        "(not checked on an LZ100, [issue 10](https://github.com/mmaudet/nebi/issues/10))",
        "The `nebi up` that makes a session, and `nebi status`, give what that heartbeat carried as `first_heartbeat`",
        "`latch_source`, `latch_entry`, `latch_age_s`",
        "(folded with bit 59 at 0, standing with it at 1), `warnings` and `first_report_warning` name both values",
        "or nebi had no entry of its own to say where it did (`latch_source` is `borrowed` or `none`)",
        "`nebi look` and ask a person before you move it",
        "The warning changes no bit and sends nothing",
        "It only helps if a robot reports its posture before it acts on the first heartbeat, which nobody has checked on an "
        "LZ100 ([issue 10](https://github.com/mmaudet/nebi/issues/10))",
    ):
        assert phrase in rule, phrase


def test_the_spec_of_up_and_status_point_to_the_facts_and_the_warning() -> None:
    up, status = (spec.COMMANDS_BY_NAME[name] for name in ("up", "status"))

    assert "The reply of the call that makes a session has `first_heartbeat`" in up.notes
    assert "`first_report_warning`" in up.notes
    assert "A later `nebi up` of the same session does not repeat them, and `nebi status` gives them." in up.notes
    assert "safety rule 9 of `nebi guide`" in up.notes
    assert "that only helps if a robot reports its posture before it acts on the first heartbeat" in up.notes
    assert "https://github.com/mmaudet/nebi/issues/10" in up.notes
    assert "first heartbeat and its warning" in status.summary
