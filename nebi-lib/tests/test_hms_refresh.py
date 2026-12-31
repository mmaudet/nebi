"""The refresh of the active faults: the query that the client sends after a connection and after each event.

When the query fails the active faults rest on events alone, which can miss one (https://github.com/mmaudet/nebi/issues/113), so
the client says so. These tests make the simulator stay silent, which is what a robot that does not forward the query does.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import pytest

from nebi import AsyncNebiClient
from nebi.simulator import MockNebiRobot

QUERY = "/status/hms/query_active"


async def wait_until(predicate: Callable[[], object], timeout: float = 3.0, interval: float = 0.02) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


def failed_query_log_entries(caplog: pytest.LogCaptureFixture) -> list[tuple[str, str]]:
    """The (level, text) of what the client logged about a query of the active faults that failed."""
    return [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.name == "nebi.client" and "active-fault query" in record.getMessage()
    ]


@pytest.mark.asyncio
async def test_a_refresh_whose_query_fails_logs_a_warning_and_leaves_the_active_faults(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    monkeypatch.setattr(sim, "publish_hms_snapshot", lambda **_kw: None)  # the robot does not answer the query
    caplog.set_level(logging.DEBUG, logger="nebi.client")
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:  # the refresh of the connection asks 0.3 s later
            sim.inject_hms_fault("0xF0080003", 0)  # an event: the fault is known although no HMS snapshot comes
            assert await wait_until(lambda: [alert.code for alert in robot.telemetry.hms_alerts] == ["0xF0080003"])

            assert await wait_until(lambda: failed_query_log_entries(caplog), timeout=8.0)  # the query waits 2 s for an answer

            [(level, text)] = failed_query_log_entries(caplog)
            assert level == "WARNING"
            assert "timed out after 2.0s" in text  # the error
            assert "rest on events alone" in text
            assert [alert.code for alert in robot.telemetry.hms_alerts] == ["0xF0080003"]
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_query_that_ends_because_the_client_closes_stays_at_debug_level(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    monkeypatch.setattr(sim, "publish_hms_snapshot", lambda **_kw: None)  # the robot does not answer the query
    caplog.set_level(logging.DEBUG, logger="nebi.client")
    asked = asyncio.Event()
    sim.bus.subscribe_topic(QUERY, lambda _topic, _msg, _seq: asked.set())
    try:
        async with AsyncNebiClient(**sim.client_kwargs()):
            await asyncio.wait_for(asked.wait(), timeout=5.0)  # the query is out, and nobody answers it
        # the closing of the client ends the query that waits, and the refresh says so
        assert await wait_until(lambda: failed_query_log_entries(caplog))
        assert [level for level, _text in failed_query_log_entries(caplog)] == ["DEBUG"]
    finally:
        await sim.stop()
