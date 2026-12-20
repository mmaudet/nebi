"""A program that ends, or fails, while its client is still connected exits all the same.

zenoh runs the callback of a subscriber in a Python thread that is not a daemon, and Python waits for such threads before it
exits: without help, the process would stay until someone kills it. Each program here runs in a process of its own."""

from __future__ import annotations

import asyncio
import sys
import textwrap
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio

from nebi.simulator import MockNebiRobot

EXIT_WITHIN_S = 5.0

CONNECT = """
import asyncio, threading
from nebi.client import AsyncNebiClient

async def connect():
    client = AsyncNebiClient(**{client_kwargs!r})
    await client.connect()
    print("connected", flush=True)
    return client
"""


@pytest_asyncio.fixture()
async def client_kwargs() -> AsyncIterator[dict[str, Any]]:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        yield sim.client_kwargs()
    finally:
        await sim.stop()


async def run(client_kwargs: dict[str, Any], program: str) -> tuple[int, str, str]:
    """Run `program` after `CONNECT`, give it `EXIT_WITHIN_S` from the moment it is connected, and return its exit code, what
    it printed after "connected", and its errors."""
    source = CONNECT.format(client_kwargs=client_kwargs) + textwrap.dedent(program)
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", source, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        assert process.stdout is not None
        first_line = await asyncio.wait_for(process.stdout.readline(), 30.0)
        assert first_line == b"connected\n"
        out, err = await asyncio.wait_for(process.communicate(), EXIT_WITHIN_S)
    except TimeoutError:
        pytest.fail("the program is still running")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert process.returncode is not None
    return process.returncode, out.decode(), err.decode()


@pytest.mark.asyncio
async def test_a_program_that_ends_without_closing_its_client_exits(client_kwargs: dict[str, Any]) -> None:
    code, _, err = await run(client_kwargs, "asyncio.run(connect())")
    assert code == 0, err


@pytest.mark.asyncio
async def test_a_program_that_fails_while_connected_exits_with_its_error(client_kwargs: dict[str, Any]) -> None:
    code, _, err = await run(
        client_kwargs,
        """
        async def main():
            await connect()
            raise RuntimeError("something went wrong")

        asyncio.run(main())
        """,
    )
    assert code == 1 and "RuntimeError: something went wrong" in err


@pytest.mark.asyncio
async def test_a_client_used_by_another_thread_is_left_open_until_that_thread_ends(client_kwargs: dict[str, Any]) -> None:
    """The main thread may end long before the program does: Python keeps running as long as another thread works."""
    code, out, err = await run(
        client_kwargs,
        """
        is_connected = threading.Event()

        async def work():
            client = await connect()
            is_connected.set()
            threading.main_thread().join()
            await asyncio.sleep(0.5)
            print((await client.system.ping())["echo"])

        threading.Thread(target=lambda: asyncio.run(work())).start()
        is_connected.wait()
        """,
    )
    assert (code, out) == (0, "nebi\n"), err


@pytest.mark.asyncio
async def test_clients_opened_at_the_same_moment_by_several_threads_do_not_block_the_exit(client_kwargs: dict[str, Any]) -> None:
    code, out, err = await run(
        client_kwargs,
        """
        from nebi.transport.zenoh_bus import ZenohTopicBus

        all_ready = threading.Barrier(8)

        async def open_and_close():
            bus = ZenohTopicBus()
            all_ready.wait()
            await bus.open_peer_listener()
            await bus.close()
            opened.append(bus)

        opened = []
        threads = [threading.Thread(target=lambda: asyncio.run(open_and_close())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        print("connected", flush=True)
        print(len(opened))
        """,
    )
    assert (code, out) == (0, "8\n"), err
