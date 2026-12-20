"""`AsyncNebiClient.add_publish_listener`: the one place every message the client publishes passes, whoever sent it."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from google.protobuf.message import Message

from nebi import AsyncNebiClient
from nebi.simulator import MockNebiRobot
from nebi.types import ConnectionStage

CTRL_CMD = "/cmd/tracking/ctrl_cmd"
MISSION_REQUEST = "/cmd/mission/request"


async def wait_until(predicate: Callable[[], object], timeout: float = 4.0, interval: float = 0.05) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


@pytest.mark.asyncio
async def test_listener_sees_a_domain_request_and_a_raw_publish() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            seen: list[tuple[str, Message]] = []
            robot.add_publish_listener(lambda topic, msg: seen.append((topic, msg)))

            ack = await robot.tracking.lock_point(0.4, 0.6)  # a request, through a domain controller
            assert ack["start_tracking"] == 1
            assert [topic for topic, _ in seen] == [CTRL_CMD]
            assert seen[0][1].data.start_tracking == 1

            # `nebi pub` publishes without going through `request()`: the listener still sees it
            robot.bus.publish(MISSION_REQUEST, version=1, mission_id=1, sub_mode=0)
            assert [topic for topic, _ in seen] == [CTRL_CMD, MISSION_REQUEST]
            assert (seen[1][1].data.mission_id, seen[1][1].data.sub_mode) == (1, 0)
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_failing_listener_never_breaks_a_send_and_can_be_removed() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            calls: list[str] = []

            def failing(_topic: str, _msg: Message) -> None:
                raise RuntimeError("a listener bug")

            robot.add_publish_listener(failing)
            remove = robot.add_publish_listener(lambda topic, _msg: calls.append(topic))

            assert (await robot.tracking.lock_point(0.5, 0.5))["start_tracking"] == 1  # the request went out and was answered
            assert calls == [CTRL_CMD]

            remove()
            remove()  # idempotent
            await robot.tracking.unlock_target()
            assert calls == [CTRL_CMD]
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_listener_survives_a_reconnect_that_rebuilds_the_bus() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=15)
    await sim.start()
    try:
        robot = AsyncNebiClient(
            **sim.client_kwargs(), local_ip="127.0.0.1", heartbeat_timeout=0.75, degraded_silence_sec=0.25, auto_reconnect=True
        )
        stages: list[str] = []
        robot.add_stage_listener(lambda stage, _detail, _err: stages.append(stage.value))
        await robot.connect()
        try:
            topics: list[Any] = []
            robot.add_publish_listener(lambda topic, _msg: topics.append(topic))
            first_bus = robot.bus

            sim.simulate_link_drop(duration_sec=1.05)  # longer than the heartbeat timeout: the client reconnects
            assert await wait_until(lambda: ConnectionStage.RECONNECTING.value in stages and robot.connected)
            assert robot.bus is not first_bus

            topics.clear()  # the client publishes some housekeeping topics of its own while reconnecting
            await robot.tracking.lock_point(0.5, 0.5)
            assert CTRL_CMD in topics
        finally:
            await robot.close()
    finally:
        await sim.stop()
