"""`MockNebiRobot.stop()`: a stopped simulator keeps no video encoder, and it can start again."""

from __future__ import annotations

import asyncio
import gc
from collections.abc import Callable

import av
import pytest

from nebi import AsyncNebiClient, NebiError
from nebi.simulator import MockNebiRobot


def live_hevc_encoders() -> int:
    """How many libx265 encoders are alive in this process. PyAV's codec contexts cannot be weakly referenced, but `gc` tracks
    them, and so it does not matter which attribute of the simulator holds one."""
    gc.collect()
    return sum(1 for obj in gc.get_objects() if isinstance(obj, av.CodecContext) and obj.is_encoder and obj.name == "libx265")


async def wait_until(predicate: Callable[[], object], timeout: float = 5.0, interval: float = 0.02) -> bool:
    """Poll `predicate` until truthy or `timeout` elapses (instead of fixed sleeps that race the simulator)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if predicate():
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)


async def video_access_units(sim: MockNebiRobot, wanted: int = 3) -> int:
    """Connect to the simulator and count the H.265 access units that arrive, up to `wanted` of them."""
    seen: list[int] = []
    async with AsyncNebiClient(**sim.client_kwargs()) as robot:
        robot.add_video_listener(lambda au, *_a, **_k: seen.append(len(au)))
        robot.camera.request_keyframe()
        await wait_until(lambda: len(seen) >= wanted)
    # The listener goes on counting until the client is closed, so one more can arrive after the wait
    return min(len(seen), wanted)


@pytest.mark.asyncio
async def test_a_stopped_simulator_keeps_no_video_encoder() -> None:
    """The encoder holds a pool of threads (15 on a Mac with 14 cores) until it is freed. The simulator object itself stays
    referenced here, as it does in a cockpit, where FastAPI's caches keep the closures of its routes."""
    before = live_hevc_encoders()
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    assert live_hevc_encoders() == before + 1  # the count does see the encoder of a running simulator

    await sim.stop()

    assert live_hevc_encoders() == before


@pytest.mark.asyncio
async def test_a_simulator_whose_loop_died_stops_as_well_and_says_what_it_died_of(monkeypatch: pytest.MonkeyPatch) -> None:
    before = live_hevc_encoders()
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()

    def broken(_sim_t: float) -> None:
        raise ArithmeticError("no picture")

    monkeypatch.setattr(sim, "render_fpv_frame", broken)
    async with AsyncNebiClient(**sim.client_kwargs()) as robot:  # it answers until it is stopped
        assert await wait_until(lambda: sim._sim_task is not None and sim._sim_task.done())
        assert robot.connected

    with pytest.raises(ArithmeticError, match="no picture"):
        await sim.stop()

    assert live_hevc_encoders() == before
    with pytest.raises(NebiError):
        await AsyncNebiClient(**sim.client_kwargs()).connect()
    await sim.stop()  # a second stop has nothing left to do, nor to say


@pytest.mark.asyncio
async def test_a_stopped_simulator_starts_again_and_streams_video() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=20)
    await sim.start()
    await sim.stop()
    await sim.start()  # makes a new encoder: the video only flows with one
    try:
        assert await video_access_units(sim) == 3
    finally:
        await sim.stop()
