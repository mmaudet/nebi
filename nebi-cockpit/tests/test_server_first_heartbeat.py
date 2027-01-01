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
    assert (facts["pause_source"], facts["stop_kept"]) == ("new_session", False)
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


def test_a_stop_that_the_cockpit_keeps_for_the_robot_is_said_by_the_facts_of_the_next_session_and_not_by_the_first(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with TestClient(create_app(start_simulator=True)) as client:
        simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
        first = client.get("/api/status").json()["connection"]["first_heartbeat"]
        assert first["stop_kept"] is False and "a stop is kept" not in first["line"]

        client.post("/api/motion/estop")
        client.post("/api/connection/disconnect")  # the stop waits for the robot, in this process
        simulator.simulate_restart()
        second = connect(client)["connection"]["first_heartbeat"]  # a second client of the same process
        assert client.post("/api/motion/resume").json()["is_paused"] is False

        simulator.simulate_restart()
        third = connect(client)["connection"]["first_heartbeat"]  # nothing is kept any more

    assert second["stop_kept"] is True
    assert second["line"] == f"{first['line']}; a stop is kept for this robot and goes out once the session is up"
    assert third["stop_kept"] is False and third["line"] == first["line"]
    # The line of the heartbeat is logged as the session opens, before anybody knows that a stop is kept for its robot: a line
    # of its own says it, once, for the second session
    kept = "A stop is kept for 127.0.0.1: it goes out now that the session is up, after the first heartbeat"
    assert said(caplog) == [first["line"], first["line"], kept, first["line"]]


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
