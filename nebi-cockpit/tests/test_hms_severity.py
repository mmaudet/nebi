"""The severity in what the cockpit serves of the active faults.

`GET /api/status` gives `telemetry.hms_alerts`, which mmaudet/beni-voice reads: it hands the LEDs back to the robot for an alert
whose `severity` is "Fatal". `GET /api/system/hms` gives the active faults and the log of fault events. These tests pin that a
fault of the simulator reads as nebi's table says, and that the word of a robot that sends another number shows in `severity`,
with the table's in `table_severity` (https://github.com/mmaudet/nebi/issues/115).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cockpit.app import create_app

GIMBAL_HOME = 0xF0031001  # nebi's table calls it Fatal


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


def active_alerts(client: TestClient) -> list[dict[str, Any]]:
    alerts: list[dict[str, Any]] = client.get("/api/status").json()["telemetry"]["hms_alerts"]
    return alerts


def test_a_simulated_fault_that_the_table_calls_fatal_reads_fatal_in_the_status_and_in_the_fault_log() -> None:
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        assert client.post("/api/system/hms/inject_sim_fault", json={"code": "0xF0031001", "instance": 0}).status_code == 200
        wait_until(lambda: len(active_alerts(client)) == 1)

        [alert] = active_alerts(client)
        assert (alert["code"], alert["severity"], alert["table_severity"]) == ("0xF0031001", "Fatal", "Fatal")
        hms = client.get("/api/system/hms").json()
        assert [(a["severity"], a["table_severity"]) for a in hms["active"]] == [("Fatal", "Fatal")]
        assert [(e["action"], e["severity"], e["table_severity"]) for e in hms["events"]] == [("raised", "Fatal", "Fatal")]

        # The snapshot that the robot sends when asked reads the same.
        refreshed = client.post("/api/system/hms/refresh").json()
        assert refreshed["source"] == "snapshot"
        assert [(a["severity"], a["table_severity"]) for a in refreshed["active"]] == [("Fatal", "Fatal")]
        assert [(a["severity"], a["table_severity"]) for a in active_alerts(client)] == [("Fatal", "Fatal")]


def test_a_robot_that_sends_info_for_a_fault_that_the_table_calls_fatal_shows_info_with_the_tables_word_beside_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def answer(self: MockNebiRobot, seq_num: int | None = None, request_id: int = 0) -> None:
        """The simulator as a robot whose own number for this fault is 0, info, in every snapshot that it sends."""
        self.bus.publish(
            "/status/hms/active_snapshot",
            seq_num=seq_num,
            request_id=request_id,
            count=1,
            module_ids=[0xF003],
            fault_codes=[GIMBAL_HOME],
            instance_ids=[0],
            severities=[0],
            recovery_state=2,
            ret_code=0,
        )

    monkeypatch.setattr(MockNebiRobot, "publish_hms_snapshot", answer)
    app = create_app(start_simulator=True)
    with TestClient(app) as client:
        # The refresh that the client makes after it connects: the snapshot lists the fault, whose number is 0.
        wait_until(lambda: [alert["source"] for alert in active_alerts(client)] == ["snapshot"])
        [alert] = active_alerts(client)
        assert (alert["code"], alert["severity"], alert["table_severity"]) == ("0xF0031001", "Info", "Fatal")

        # Then an event for the same fault, which sets 0 too: the log of events carries both words.
        app.state.manager.simulator.bus.publish(
            "/status/hms/event_broadcast", offset=1, module_id=0xF003, fault_code=0x1001, instance_id=0, kind=1, severity=0
        )
        wait_until(lambda: len(client.get("/api/system/hms").json()["events"]) == 1)
        hms = client.get("/api/system/hms").json()
        assert [(a["source"], a["severity"], a["table_severity"]) for a in hms["active"]] == [("event", "Info", "Fatal")]
        assert [(e["action"], e["severity"], e["table_severity"]) for e in hms["events"]] == [("raised", "Info", "Fatal")]
