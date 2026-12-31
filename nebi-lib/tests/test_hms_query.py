"""The query of the active faults, against the simulator.

`test_playback_headerless.py` checks the bytes that nebi sends for it. These tests run it on the simulator, which drops a message
that carries a `header` on a topic of `HEADERLESS_TOPICS`. What an LZ100 does with the query, with a header or without one, was
not recorded (https://github.com/mmaudet/nebi/issues/113).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from nebi import CATALOG, AsyncNebiClient
from nebi.sim.topics import dispatch_app_topic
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


@pytest.mark.asyncio
async def test_query_active_faults_returns_the_injected_fault_and_every_query_reaches_the_simulator_without_a_header() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        headers: list[bool] = []  # whether each query that reached the simulator carried a header, the refreshes included
        sim.bus.subscribe_topic(QUERY, lambda _topic, msg, _seq: headers.append(msg.HasField("header")))
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            sim.inject_hms_fault("0xF0080003", 0)
            assert await wait_until(lambda: [alert.code for alert in robot.telemetry.hms_alerts] == ["0xF0080003"])

            answer = await robot.system.query_active_faults()

            assert answer == {"count": 1, "fault_codes": ["0xF0080003"], "instance_ids": [0], "ret_code": 0}
            assert headers and not any(headers)
    finally:
        await sim.stop()


def test_the_simulator_drops_a_query_that_carries_a_header() -> None:
    class _Robot:  # what the handler of the query asks of the simulator
        def __init__(self) -> None:
            self.snapshots: list[tuple[int | None, int]] = []

        def publish_hms_snapshot(self, seq_num: int | None = None, request_id: int = 0) -> None:
            self.snapshots.append((seq_num, request_id))

    robot = _Robot()
    query = CATALOG.get_proto_class(QUERY)()
    query.data.request_id = 77
    query.header.seq_num = 5  # what nebi used to send
    dispatch_app_topic(robot, QUERY, query, 5)  # type: ignore[arg-type]
    assert robot.snapshots == []
    query.ClearField("header")
    dispatch_app_topic(robot, QUERY, query, 0)  # type: ignore[arg-type]
    assert robot.snapshots == [(0, 77)]  # answered, with the id of the query
