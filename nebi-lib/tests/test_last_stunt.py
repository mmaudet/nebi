"""`MotionController.last_stunt` says which jump or flip was sent last in the session, and when, whoever asked for it.

A robot that does a stunt tips and bounces by itself, which looks like a robot that is lifted or shaken: the carried-state source
of nebi-cli reads this to tell the two apart. It says what was sent and not what the robot did with it, so nothing here is about
the robot's own reports.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

from nebi import AsyncNebiClient
from nebi.domains.motion import SentStunt
from nebi.exceptions import NebiRobotPausedError
from nebi.simulator import MockNebiRobot
from nebi.types import StuntDirection


@pytest_asyncio.fixture()
async def client() -> AsyncIterator[AsyncNebiClient]:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=24)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as connected:
            yield connected
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_jump_and_a_flip_that_are_sent_are_the_last_stunt_with_the_time_they_were_sent(client: AsyncNebiClient) -> None:
    assert client.motion.last_stunt is None
    before = time.monotonic()
    await client.motion.jump()
    after = time.monotonic()
    jump = client.motion.last_stunt
    assert jump is not None and jump.kind == "jump" and before <= jump.at <= after

    await client.motion.flip(StuntDirection.FRONT_FLIP)
    flip = client.motion.last_stunt
    assert isinstance(flip, SentStunt) and flip.kind == "flip" and jump.at < flip.at <= time.monotonic()


@pytest.mark.asyncio
async def test_the_sticks_do_not_change_it(client: AsyncNebiClient) -> None:
    await client.motion.jump()
    stunt = client.motion.last_stunt
    client.motion.set_axes(ly=0.3, rx=0.1)
    client.motion.neutral()
    assert client.motion.last_stunt is stunt


@pytest.mark.asyncio
async def test_a_stunt_that_the_emergency_stop_refuses_is_not_recorded_as_sent(client: AsyncNebiClient) -> None:
    await client.motion.emergency_stop(confirm_timeout=0.2)
    assert client.motion.may_be_paused
    with pytest.raises(NebiRobotPausedError):
        await client.motion.jump()
    with pytest.raises(NebiRobotPausedError):
        await client.motion.flip()
    assert client.motion.last_stunt is None


@pytest.mark.asyncio
async def test_a_new_session_forgets_it(client: AsyncNebiClient) -> None:
    await client.motion.flip()
    assert client.motion.last_stunt is not None
    client.motion.reset_session_state()
    assert client.motion.last_stunt is None
