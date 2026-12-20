"""`MockNebiRobot.start()`: the HTTP port it picks stays its own, and a start that fails leaves nothing behind."""

from __future__ import annotations

import socket
import subprocess
import sys

import pytest

from nebi.simulator import MockNebiRobot


@pytest.mark.asyncio
async def test_nothing_can_take_the_http_port_while_the_simulator_starts(monkeypatch: pytest.MonkeyPatch) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    open_listener = sim.bus.open_peer_listener

    async def ask_for_the_port_then_open(host: str, port: int) -> int:
        with socket.socket() as other, pytest.raises(OSError):
            other.bind((host, sim.http_port))
        return await open_listener(host, port)

    monkeypatch.setattr(sim.bus, "open_peer_listener", ask_for_the_port_then_open)
    await sim.start()
    try:
        with socket.create_connection((sim.host, sim.http_port), timeout=2.0):
            pass
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_busy_http_port_is_an_error_of_start() -> None:
    with socket.create_server(("127.0.0.1", 0)) as busy:
        sim = MockNebiRobot(ucp_port=0, http_port=busy.getsockname()[1])
        with pytest.raises(OSError):
            await sim.start()
        assert not sim.running
    await sim.start()  # the port is free again
    assert sim.running
    await sim.stop()


def test_a_simulator_that_cannot_start_lets_the_process_end() -> None:
    """Its zenoh session is open when the UCP port turns out to be busy, and an open session keeps Python from exiting."""
    script = """
import asyncio, socket
from nebi.simulator import MockNebiRobot
busy = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
busy.bind(("127.0.0.1", 0))
asyncio.run(MockNebiRobot(ucp_port=busy.getsockname()[1], http_port=0).start())
"""
    ended = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30, check=False)
    assert ended.returncode == 1 and "OSError" in ended.stderr, ended.stderr
