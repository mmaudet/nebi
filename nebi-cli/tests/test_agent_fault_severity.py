"""`nebi faults`, `nebi state`, `nebi care` and the `fault_raised` events show the severity that the robot sent.

See https://github.com/mmaudet/nebi/issues/115. `nebi faults` gives the whole alert, so it also has the word of nebi's table in
`table_severity`; the others give the word that shows, and nothing else of the severity. The robot is the simulator, which stays
silent when asked for its active faults, as a robot that does not answer the query does, and is told to raise a fault whose own
number is 0, info, where nebi's table says fatal.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.simulator import MockNebiRobot
from nebi_cli.daemon import create_agent_app
from nebi_cli.runtime import AgentRuntime

Call = Callable[..., dict[str, Any]]

GIMBAL_HOME_TEXT = "Gimbal could not return home; check for obstructions."  # 0xF0031001, which nebi's table calls Fatal


def wait_until(predicate: Callable[[], object], timeout: float = 8.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)


@pytest.fixture
def daemon(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Call, AgentRuntime]]:
    """The agent's daemon with a simulator connected: `call(command, **args)` as `nebi` makes it, and the runtime.

    The watcher of events has looked at the connected robot when this yields, which its first targets show, so that it has the
    faults of that robot, none, to compare the next ones with."""
    monkeypatch.setattr(MockNebiRobot, "publish_hms_snapshot", lambda self, seq_num=None, request_id=0: None)
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:

        def call(command: str, **args: Any) -> dict[str, Any]:
            answer: dict[str, Any] = http.post("/agent/call", json={"command": command, "args": args}).json()
            return answer

        assert call("connect", sim=True)["ok"]
        wait_until(lambda: any(e["type"] == "target_appeared" for e in call("events", since=0)["result"]["events"]))
        yield call, runtime


def test_the_commands_and_the_events_that_report_a_fault_show_the_word_that_the_robot_sent(
    daemon: tuple[Call, AgentRuntime],
) -> None:
    call, runtime = daemon
    runtime.manager.simulator.bus.publish(
        "/status/hms/event_broadcast", offset=1, module_id=0xF003, fault_code=0x1001, instance_id=0, kind=1, severity=0
    )
    wait_until(lambda: call("faults")["result"]["count"] == 1)

    [fault] = call("faults")["result"]["faults"]
    assert (fault["code"], fault["severity"], fault["table_severity"]) == ("0xF0031001", "Info", "Fatal")
    assert call("state")["result"]["faults"] == [{"code": "0xF0031001", "severity": "Info", "message": GIMBAL_HOME_TEXT}]
    assert call("care")["result"]["faults"] == [{"code": "0xF0031001", "message": GIMBAL_HOME_TEXT, "severity": "Info"}]

    def raised() -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = call("events", since=0)["result"]["events"]
        return [e for e in events if e["type"] == "fault_raised"]

    wait_until(lambda: len(raised()) == 1)
    [event] = raised()
    assert (event["code"], event["severity"], event["message"]) == ("0xF0031001", "Info", GIMBAL_HOME_TEXT)
