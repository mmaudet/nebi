"""What the cockpit says of the first heartbeat of each session: in the answer of a connection, in `/api/status`, and in its log
(https://github.com/mmaudet/nebi/issues/123).

The simulator's address keeps no latch, so the tests that need one give it a key with PYNEBI_LATCH_FORCE_KEY, as the address of a
robot has, and a latch file in the folder of the test: neither the file nor the folder of the user is read or written."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.md_ts import MdTsIdentityStore
from nebi.types import RobotPostureState
from nebi_cockpit.app import create_app

KEY = "robot-under-test"
HEARTBEAT_LOG = "nebi.first_heartbeat"
NEW_SESSION = "bit 58 at 0 (not paused), a new session starts with no pause"


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> Path:
    """Neither the identity file nor the stand or fold latch of the user is used: the status of the cockpit reads the first."""
    monkeypatch.setattr("nebi_cockpit.connection_manager.DEFAULT_IDENTITY_STORE", MdTsIdentityStore(in_memory=True))
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))
    monkeypatch.delenv("PYNEBI_LATCH_FORCE_KEY", raising=False)
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    return tmp_path / "latch.json"


def keep_latch(path: Path, *, fold: bool, saved_ago: float) -> None:
    """The latch file of a robot that nebi sent `fold` to `saved_ago` seconds ago, under the key that the test forces."""
    path.write_text(json.dumps({"robots": {KEY: {"stand_up_fold": fold, "saved_at": time.time() - saved_ago}}}))


def said(caplog: pytest.LogCaptureFixture, level: int = logging.INFO) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == HEARTBEAT_LOG and record.levelno == level]


def connect(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/connection", json={"mode": "simulator"})
    assert response.status_code == 200
    answer: dict[str, Any] = response.json()
    return answer


def wait_for(predicate: Any, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.02)


def test_the_answer_to_a_connection_and_the_status_carry_the_facts_and_the_log_the_line(
    monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=True, saved_ago=7500.0)

    with TestClient(create_app()) as client:
        before = client.get("/api/status").json()["connection"]
        assert (before["first_heartbeat"], before["first_report_warning"]) == (None, None)  # no session yet

        facts = connect(client)["connection"]["first_heartbeat"]
        in_status = client.get("/api/status").json()["connection"]["first_heartbeat"]

    assert facts == in_status
    assert (facts["bit_59"], facts["bit_58"], facts["latch_key"], facts["latch_source"], facts["latch_entry"]) == (
        1,
        0,
        KEY,
        "own",
        KEY,
    )
    assert 7500.0 <= facts["latch_age_s"] < 7530.0  # what the file says, and the time that the test took
    assert (facts["pause_source"], facts["kept_stop"]) == ("new_session", None)
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at 1 (fold), the last value nebi sent to {KEY}, saved 2 h 5 min ago; "
        f"{NEW_SESSION}"
    )
    assert facts["line"] == line
    assert facts["target"].startswith("127.0.0.1:")
    assert said(caplog) == [line]  # the log of the cockpit, once


@pytest.mark.parametrize(
    ("entries", "source", "entry", "bit_59"),
    [
        pytest.param({"another-robot": True}, "borrowed", "another-robot", 1, id="borrowed"),
        pytest.param({}, "none", None, 0, id="none"),
    ],
)
def test_the_facts_say_when_the_value_is_borrowed_from_another_robot_or_there_is_none(
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    entries: dict[str, bool],
    source: str,
    entry: str | None,
    bit_59: int,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    robots = {key: {"stand_up_fold": fold, "saved_at": time.time() - 600.0} for key, fold in entries.items()}
    nothing_of_the_user_is_used.write_text(json.dumps({"robots": robots}))

    with TestClient(create_app()) as client:
        facts = connect(client)["connection"]["first_heartbeat"]

    assert (facts["bit_59"], facts["latch_source"], facts["latch_entry"]) == (bit_59, source, entry)
    assert (facts["latch_age_s"] is None) is (entry is None)


def test_a_session_on_an_address_that_keeps_no_latch_says_so() -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        facts = client.get("/api/status").json()["connection"]["first_heartbeat"]

    assert (facts["latch_key"], facts["latch_source"], facts["bit_59"], facts["bit_58"]) == (None, "none", 0, 0)
    assert facts["line"] == (
        f"First heartbeat to {facts['target']}: bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, "
        f"so it starts at 0; {NEW_SESSION}"
    )


WAITING_WORDS = "a stop that this program keeps goes out once the session is up, if it is meant for this robot"
SENT_WORDS = "a stop that this program kept for this robot went out after this heartbeat"


def plain_line(target: str) -> str:
    """The line of a first heartbeat to the simulator when no stop is kept."""
    return (
        f"First heartbeat to {target}: bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, so it "
        f"starts at 0; {NEW_SESSION}"
    )


def test_a_stop_that_the_cockpit_keeps_for_the_robot_is_in_the_one_line_of_the_session_that_sends_it_and_then_said_as_sent(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
        first = client.get("/api/status").json()["connection"]["first_heartbeat"]
        assert first["kept_stop"] is None and "stop" not in first["line"]

        client.post("/api/motion/estop")
        client.post("/api/connection/disconnect")  # the stop waits for the robot, in this process
        simulator.simulate_restart()
        second = connect(client)["connection"]["first_heartbeat"]  # a second client of the same process: it sends the stop
        in_status = client.get("/api/status").json()["connection"]["first_heartbeat"]
        assert simulator.paused is True  # the stop did go out
        assert client.post("/api/motion/resume").json()["is_paused"] is False
        after_resume = client.get("/api/status").json()["connection"]["first_heartbeat"]

        simulator.simulate_restart()
        third = connect(client)["connection"]["first_heartbeat"]  # nothing is kept any more

    plain = plain_line(first["target"])
    assert first["line"] == plain
    # The answer and the status say that the stop went out, as it did once the session was up
    assert second["kept_stop"] == "sent"
    assert second["line"] == f"{plain}; {SENT_WORDS}"
    assert in_status == second
    # After Resume the facts say nothing of a stop, whereas the line that was logged as the session opened is not rewritten
    assert after_resume["kept_stop"] is None and after_resume["line"] == plain
    assert third["kept_stop"] is None and third["line"] == plain
    # One line for each session, and the second says that a stop is kept
    assert said(caplog) == [plain, f"{plain}; {WAITING_WORDS}", plain]


def connection_request(way: str, simulator: Any) -> dict[str, Any]:
    """The body of `POST /api/connection` for each way that the manager builds a client: its own simulator, a robot at custom
    ports (here the simulator's), and a named flow (here the Bluetooth bootstrap against the simulator)."""
    if way == "direct":
        ports = simulator.client_kwargs()
        return {"mode": "robot", **{name: ports[name] for name in ("host", "ucp_port", "config_port", "media_port", "ota_port")}}
    if way == "named flow":
        return {"mode": "ble_bootstrap", "host": "127.0.0.1", "ble_address": "SIM-BLE-LZ110-01", "wait_for_button_sec": 3.0}
    return {"mode": "simulator"}


@pytest.mark.parametrize("way", ["simulator", "direct", "named flow"])
def test_the_one_line_of_a_session_says_the_stop_that_is_kept_whichever_way_the_cockpit_connects(
    way: str, caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
        client.post("/api/motion/estop")
        client.post("/api/connection/disconnect")  # the stop waits for the robot, in this process
        simulator.simulate_restart()

        response = client.post("/api/connection", json=connection_request(way, simulator))
        paused = simulator.paused

    assert response.status_code == 200, response.text
    facts = response.json()["connection"]["first_heartbeat"]
    plain = plain_line(facts["target"])
    assert said(caplog)[-1] == f"{plain}; {WAITING_WORDS}"  # the line of the session that was just made
    assert (facts["kept_stop"], facts["line"]) == ("sent", f"{plain}; {SENT_WORDS}")
    assert paused is True  # and the stop went out


def test_a_stop_that_is_kept_for_another_robot_is_in_the_line_but_not_in_the_facts_of_a_session_that_does_not_send_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The line is written before the robot has said which one it is, so it says that the stop goes out if it is meant for this
    robot. The robot that answers is not that one: the stop stays kept, and nothing was sent."""
    with TestClient(create_app(start_simulator=True)) as client:
        manager = client.app.state.manager  # type: ignore[attr-defined]
        manager.client.telemetry.serial_number = "LZ110-ANOTHER"  # as if the robot that is connected were another one
        client.post("/api/motion/estop")
        client.post("/api/connection/disconnect")  # the stop is kept for that robot
        manager.simulator.simulate_restart()

        facts = connect(client)["connection"]["first_heartbeat"]
        status = client.get("/api/status").json()
        paused = manager.simulator.paused

    plain = plain_line(facts["target"])
    assert facts["kept_stop"] is None and facts["line"] == plain
    assert said(caplog)[-1] == f"{plain}; {WAITING_WORDS}"
    assert status["estop_waiting"] is True  # still kept, for the other robot
    assert paused is False  # and not sent to this one


@pytest.mark.parametrize(
    ("folded", "latch", "report", "meaning"),
    [
        pytest.param(True, False, "FOLDED", "stand", id="folded, latch 0"),
        pytest.param(False, True, "BALANCING", "fold", id="standing, latch 1"),
    ],
)
def test_the_status_and_the_log_carry_the_warning_of_a_first_report_that_differs(
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    folded: bool,
    latch: bool,
    report: str,
    meaning: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, fold=latch, saved_ago=60.0)

    with TestClient(create_app()) as client:
        client.post("/api/sim/pairing_button", json={})  # starts the simulator, and does not connect to it
        simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
        simulator.posture_state = RobotPostureState.FOLDED if folded else RobotPostureState.BALANCING  # a button of the robot
        simulator.simulate_restart()

        connect(client)
        wait_for(lambda: client.get("/api/status").json()["connection"]["first_report_warning"] is not None)
        warning = client.get("/api/status").json()["connection"]["first_report_warning"]
        time.sleep(1.0)  # a dozen more reports

    port = warning.split("from 127.0.0.1:")[1].split(" ")[0]
    assert warning == (
        f"The first posture report of this session from 127.0.0.1:{port} says {report}, but the heartbeats carried bit 59 at "
        f"{int(latch)} ({meaning}). The robot may have been changed outside nebi since nebi last sent to it (the official app, "
        "a button of the robot or of the remote). This warning changes no bit and sends nothing."
    )
    assert said(caplog, logging.WARNING) == [warning]


@pytest.mark.parametrize(
    ("force_key", "entries", "what_it_can_mean"),
    [
        pytest.param(
            KEY,
            {"192.0.2.20": False},
            "Nebi had no entry of its own for this robot, so bit 59 was borrowed from the entry of 192.0.2.20: a guess, not a "
            "value that nebi sent to this robot.",
            id="borrowed from another robot's entry",
        ),
        pytest.param(
            None,
            {},
            "Nebi keeps no latch for a loopback address or the simulator, so bit 59 started at 0: a guess, not a value that nebi "
            "sent to this robot.",
            id="an address that keeps no latch",
        ),
    ],
)
def test_the_warning_of_a_value_that_nebi_did_not_send_to_this_robot_says_that_it_was_a_guess(
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    force_key: str | None,
    entries: dict[str, bool],
    what_it_can_mean: str,
) -> None:
    if force_key is not None:
        monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", force_key)
    robots = {key: {"stand_up_fold": fold, "saved_at": time.time() - 600.0} for key, fold in entries.items()}
    nothing_of_the_user_is_used.write_text(json.dumps({"robots": robots}))

    with TestClient(create_app()) as client:
        client.post("/api/sim/pairing_button", json={})  # starts the simulator, and does not connect to it
        simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
        simulator.posture_state = RobotPostureState.FOLDED  # a button of the robot
        simulator.simulate_restart()

        connect(client)
        wait_for(lambda: client.get("/api/status").json()["connection"]["first_report_warning"] is not None)
        warning = client.get("/api/status").json()["connection"]["first_report_warning"]

    port = warning.split("from 127.0.0.1:")[1].split(" ")[0]
    assert warning == (
        f"The first posture report of this session from 127.0.0.1:{port} says FOLDED, but the heartbeats carried bit 59 at 0 "
        f"(stand). {what_it_can_mean} This warning changes no bit and sends nothing."
    )
    assert said(caplog, logging.WARNING) == [warning]


def test_the_readme_has_the_paragraph_after_its_safety_invariants() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8").split())
    invariants = readme[readme.index("**Safety invariants (keep them).**") : readme.index("**Follow watchdog.**")]
    for phrase in (
        "Between two nebi sessions, nothing else should move or pause the robot",
        "the next connect can stand it up, fold it or release the pause",
        "not checked on an LZ100 ([#10](https://github.com/mmaudet/nebi/issues/10), `docs/protocol/joystick-word.md`)",
        "`connection.first_heartbeat`",
        "`kept_stop` when the server keeps a stop for a robot out of reach and sends it once the session is up",
        "`connection.first_report_warning` and the log say so, once, and name both values",
        "whether bit 59 was the answer of the person who connected, a value that nebi sent to this robot or a guess",
        "The warning changes no bit and sends nothing, and it only helps if a robot reports its posture before it acts on the "
        "first heartbeat, which nobody has checked on an LZ100 ([#10](https://github.com/mmaudet/nebi/issues/10))",
    ):
        assert phrase in invariants, phrase
