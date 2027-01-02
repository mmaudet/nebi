"""The question that a connection asks, "is the robot seated or standing?", as the cockpit takes it: the `posture` of
`POST /api/connection`, what the first heartbeat carries because of it, the warning of a request that carries none, and
`GET /api/connection/latch`, which the Connect dialog of the page reads to pre-fill its answer
(https://github.com/mmaudet/nebi/issues/124).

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
SAY_IT = "Send `posture`, `seated` or `standing`, with the request to say it: the Connect dialog of the page asks."
ISSUE_10 = "https://github.com/mmaudet/nebi/issues/10"


@pytest.fixture(autouse=True)
def nothing_of_the_user_is_used(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> Path:
    """Neither the identity file nor the stand or fold latch of the user is used. A client that connects straight to a port reads
    the identity (and its paired robot keys) of the process, which is the user's unless the test replaces it."""
    store = MdTsIdentityStore(in_memory=True)
    monkeypatch.setattr("nebi_cockpit.connection_manager.DEFAULT_IDENTITY_STORE", store)
    monkeypatch.setattr("nebi.client.DEFAULT_IDENTITY_STORE", store)
    monkeypatch.setenv("PYNEBI_IDENTITY_PATH", str(tmp_path / "identity.json"))  # for any store that is made later
    monkeypatch.setenv("PYNEBI_LATCH_FILE", str(tmp_path / "latch.json"))
    monkeypatch.delenv("PYNEBI_LATCH_FORCE_KEY", raising=False)
    caplog.set_level(logging.INFO, logger=HEARTBEAT_LOG)
    return tmp_path / "latch.json"


def keep_latch(path: Path, entries: dict[str, tuple[bool, float]]) -> None:
    """The latch file of robots that nebi sent a value to: `{key: (fold, seconds ago)}`."""
    robots = {key: {"stand_up_fold": fold, "saved_at": time.time() - ago} for key, (fold, ago) in entries.items()}
    path.write_text(json.dumps({"robots": robots}))


def entry_of(path: Path, key: str) -> dict[str, Any]:
    entry: dict[str, Any] = json.loads(path.read_text())["robots"][key]
    return entry


def said(caplog: pytest.LogCaptureFixture, level: int = logging.INFO) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == HEARTBEAT_LOG and record.levelno == level]


def connection_request(way: str, simulator: Any) -> dict[str, Any]:
    """The body of `POST /api/connection` for each way that the manager builds a client: its own simulator, a robot at custom
    ports (here the simulator's), and a named flow (here the Bluetooth bootstrap against the simulator)."""
    if way == "direct":
        ports = simulator.client_kwargs()
        return {"mode": "robot", **{name: ports[name] for name in ("host", "ucp_port", "config_port", "media_port", "ota_port")}}
    if way == "named flow":
        return {"mode": "ble_bootstrap", "host": "127.0.0.1", "ble_address": "SIM-BLE-LZ110-01", "wait_for_button_sec": 3.0}
    return {"mode": "simulator"}


ROBOT_WAYS = ["direct", "named flow"]  # the built-in simulator is no robot: it is asked nothing and warned of nothing


def start_simulator(client: TestClient, posture: RobotPostureState) -> Any:
    """The simulator, started and not connected to, with the robot in `posture`, as if a button of the robot had put it there.
    (A server that connects to its simulator as it starts would have a session of its own, which saves the posture that it
    finds.)"""
    client.post("/api/sim/pairing_button", json={})
    simulator = client.app.state.manager.simulator  # type: ignore[attr-defined]
    simulator.posture_state = posture
    simulator.simulate_restart()
    return simulator


@pytest.mark.parametrize("way", ["simulator", *ROBOT_WAYS])
@pytest.mark.parametrize(
    ("posture", "bit", "meaning", "latch_says", "robot"),
    [
        pytest.param("seated", 1, "fold", False, RobotPostureState.FOLDED, id="seated, the latch says standing"),
        pytest.param("standing", 0, "stand", True, RobotPostureState.BALANCING, id="standing, the latch says folded"),
    ],
)
def test_the_first_heartbeat_carries_the_answer_of_the_request_and_not_the_latch_whichever_way_the_cockpit_connects(
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    way: str,
    posture: str,
    bit: int,
    meaning: str,
    latch_says: bool,
    robot: RobotPostureState,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, {KEY: (latch_says, 600.0)})

    with TestClient(create_app()) as client:
        simulator = start_simulator(client, robot)
        response = client.post("/api/connection", json={**connection_request(way, simulator), "posture": posture})

    assert response.status_code == 200, response.text
    answer = response.json()
    facts = answer["connection"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"], facts["latch_entry"], facts["latch_age_s"]) == (bit, "answer", KEY, None)
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at {bit} ({meaning}), the answer of the person who connected ({posture}), "
        f"saved as the entry of {KEY}; {NEW_SESSION}"
    )
    assert facts["line"] == line
    assert said(caplog) == [line]
    assert "warnings" not in answer  # nothing to say: the request answered the question
    assert said(caplog, logging.WARNING) == []
    assert entry_of(nothing_of_the_user_is_used, KEY)["stand_up_fold"] is bool(bit)  # the last value that nebi sent


@pytest.mark.parametrize("way", ROBOT_WAYS)
def test_a_connection_without_an_answer_keeps_the_latch_and_says_so_in_its_answer_and_in_the_log(
    monkeypatch: pytest.MonkeyPatch,
    nothing_of_the_user_is_used: Path,
    caplog: pytest.LogCaptureFixture,
    way: str,
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, {KEY: (True, 7500.0)})

    with TestClient(create_app()) as client:
        simulator = start_simulator(client, RobotPostureState.FOLDED)
        response = client.post("/api/connection", json=connection_request(way, simulator))

    assert response.status_code == 200, response.text
    answer = response.json()
    facts = answer["connection"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "own")  # as before: the latch gave it
    warning = (
        f"Nobody said whether the robot is seated or standing, so the first heartbeat to {facts['target']} carried bit 59 at 1 "
        f"(fold): the last value nebi sent to {KEY}, saved 2 h 5 min ago. If the robot is not seated now, that heartbeat may "
        f"stand it up or fold it (not checked on an LZ100, {ISSUE_10}). {SAY_IT}"
    )
    assert answer["warnings"] == [warning]
    assert said(caplog, logging.WARNING) == [warning]
    assert entry_of(nothing_of_the_user_is_used, KEY)["stand_up_fold"] is True  # nothing was saved: nobody answered


def test_the_built_in_simulator_is_asked_nothing_and_warned_of_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with TestClient(create_app()) as client:
        answer = client.post("/api/connection", json={"mode": "simulator"}).json()

    assert "warnings" not in answer
    assert said(caplog, logging.WARNING) == []


def test_retry_repeats_the_last_request_with_its_answer_and_warns_again_when_it_had_none(
    monkeypatch: pytest.MonkeyPatch, nothing_of_the_user_is_used: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)
    keep_latch(nothing_of_the_user_is_used, {KEY: (False, 600.0)})

    with TestClient(create_app()) as client:
        simulator = start_simulator(client, RobotPostureState.FOLDED)
        request = connection_request("direct", simulator)

        client.post("/api/connection", json={**request, "posture": "seated"})
        keep_latch(nothing_of_the_user_is_used, {KEY: (False, 5.0)})  # the entry says standing again, as if it were older news
        retried = client.post("/api/connection/retry").json()  # the answer of the request is not the entry

        client.post("/api/connection", json=request)  # now a request that carries no answer
        unanswered = client.post("/api/connection/retry").json()

    facts = retried["connection"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "answer")
    assert "warnings" not in retried
    facts = unanswered["connection"]["first_heartbeat"]
    assert (facts["bit_59"], facts["latch_source"]) == (1, "own")  # the entry that the answer of the retry saved
    assert len(unanswered["warnings"]) == 1 and unanswered["warnings"][0].endswith(SAY_IT)
    assert len(said(caplog, logging.WARNING)) == 2  # the request without an answer, and its retry


def test_an_answer_that_is_neither_seated_nor_standing_is_refused() -> None:
    with TestClient(create_app()) as client:
        response = client.post("/api/connection", json={"mode": "simulator", "posture": "sitting"})

    assert response.status_code == 422
    assert "posture" in response.text


def test_a_connection_with_an_answer_writes_the_latch_file_of_the_test_and_nothing_under_the_home_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, nothing_of_the_user_is_used: Path
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PYNEBI_LATCH_FORCE_KEY", KEY)

    with TestClient(create_app()) as client:
        simulator = start_simulator(client, RobotPostureState.FOLDED)
        client.post("/api/connection", json={**connection_request("direct", simulator), "posture": "seated"})
        client.get("/api/connection/latch", params={"host": "192.0.2.10"})

    assert entry_of(nothing_of_the_user_is_used, KEY)["stand_up_fold"] is True
    assert list(home.rglob("*")) == []  # the default place of the latch, ~/.config/pynebi, was not touched


@pytest.mark.parametrize(
    ("params", "entries", "expected"),
    [
        pytest.param(
            {"host": "192.0.2.10"},
            {"192.0.2.10": (True, 7500.0), "192.0.2.20": (False, 60.0)},
            {
                "key": "192.0.2.10",
                "source": "own",
                "entry": "192.0.2.10",
                "answer": "seated",
                "words": "the last value nebi sent to 192.0.2.10, saved 2 h 5 min ago",
            },
            id="the entry of this robot",
        ),
        pytest.param(
            {"host": "192.0.2.10"},
            {"192.0.2.20": (False, 7500.0)},
            {
                "key": "192.0.2.10",
                "source": "borrowed",
                "entry": "192.0.2.20",
                "answer": "standing",
                "words": (
                    "borrowed from the entry of 192.0.2.20, the latest one, saved 2 h 5 min ago, as there is none for 192.0.2.10"
                ),
            },
            id="another robot's, the latest",
        ),
        pytest.param(
            {"host": "192.0.2.10"},
            {},
            {
                "key": "192.0.2.10",
                "source": "none",
                "entry": None,
                "answer": None,
                "words": "the latch has no entry for 192.0.2.10, nor for any other robot, so it starts at 0",
            },
            id="no entry at all: nothing to offer",
        ),
        pytest.param(
            {"host": "127.0.0.1"},
            {"127.0.0.1": (True, 60.0)},
            {
                "key": None,
                "source": "none",
                "entry": None,
                "answer": None,
                "words": "no latch is kept for a loopback address or the simulator, so it starts at 0",
            },
            id="a loopback address keeps no latch",
        ),
        pytest.param(
            {"flow": "softap"},
            {"192.168.7.1": (True, 7500.0)},
            {
                "key": "192.168.7.1",
                "source": "own",
                "entry": "192.168.7.1",
                "answer": "seated",
                "words": "the last value nebi sent to 192.168.7.1, saved 2 h 5 min ago",
            },
            id="the hotspot flow looks at the address of the hotspot",
        ),
        pytest.param(
            {"flow": "usb_ncm", "host": ""},
            {"192.168.123.1": (False, 7500.0)},
            {
                "key": "192.168.123.1",
                "source": "own",
                "entry": "192.168.123.1",
                "answer": "standing",
                "words": "the last value nebi sent to 192.168.123.1, saved 2 h 5 min ago",
            },
            id="the USB-C flow looks at the address of the cable",
        ),
        pytest.param(
            {"flow": "lan_sta"},
            {"192.0.2.20": (True, 7500.0)},
            {
                "key": None,
                "source": "borrowed",
                "entry": "192.0.2.20",
                "answer": "seated",
                "words": (
                    "borrowed from the entry of 192.0.2.20, the latest one, saved 2 h 5 min ago, "
                    "as there is none for the robot that answers"
                ),
            },
            id="an address that is not known yet: the latest entry, and the words say that the robot may be another",
        ),
    ],
)
def test_the_latch_route_gives_the_default_of_the_question_with_where_it_comes_from(
    nothing_of_the_user_is_used: Path,
    params: dict[str, str],
    entries: dict[str, tuple[bool, float]],
    expected: dict[str, Any],
) -> None:
    keep_latch(nothing_of_the_user_is_used, entries)
    before = nothing_of_the_user_is_used.read_text() if entries else None

    with TestClient(create_app()) as client:
        response = client.get("/api/connection/latch", params=params)

    assert response.status_code == 200, response.text
    body = response.json()
    age = body.pop("age_s")
    assert body == expected
    assert (age is None) is (expected["entry"] is None)
    if age is not None:
        assert 7500.0 <= age < 7530.0 if "2 h 5 min" in expected["words"] else age >= 0
    assert (nothing_of_the_user_is_used.read_text() if entries else None) == before  # reading it writes nothing


def test_the_latch_route_has_no_robot_to_reach_and_reads_no_file_of_the_user(nothing_of_the_user_is_used: Path) -> None:
    with TestClient(create_app()) as client:  # no simulator, no connection
        body = client.get("/api/connection/latch").json()

    assert (body["key"], body["source"], body["answer"], body["entry"], body["age_s"]) == (None, "none", None, None, None)
    assert not nothing_of_the_user_is_used.exists()


def test_the_readme_says_that_a_connection_asks_and_what_the_answer_does() -> None:
    readme = " ".join((Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8").split())
    invariants = readme[readme.index("**Safety invariants (keep them).**") : readme.index("**Follow watchdog.**")]
    for phrase in (
        "So **a connection asks whether the robot is seated or standing**, and the answer is bit 59 of that heartbeat "
        "(seated is 1, standing is 0)",
        "The Connect dialog of the page asks at every connect, for each way that reaches a robot",
        "the entry's age and where it comes from beside it",
        "When there is no entry to start from, nothing is pre-selected and the person has to say",
        "The built-in simulator is no robot and is not asked, and neither is *Wake up over Bluetooth and connect to Home Wi-Fi*",
        "The page posts the answer as `posture` (`seated` or `standing`) in `POST /api/connection`, which "
        "`POST /api/connection/retry` repeats, answer included, and `GET /api/connection/latch` gives what the dialog "
        "pre-selects",
        "The answer is saved as the latch entry of the robot, so that a reconnect in the same process starts from it",
        "A request that carries no `posture`, such as a script, keeps the old rule, and says so",
        "the answer has `warnings` with a text that names the value and where it came from, which the log has as well",
        "A wrong answer is not refused",
        "what it does with a wrong answer, are not checked either",
    ):
        assert phrase in invariants, phrase
    assert "whether Nebi is seated or standing right now" in readme[: readme.index("**Safety invariants (keep them).**")]
