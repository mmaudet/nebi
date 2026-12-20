"""The simulator's HTTP server shares uvicorn's loggers with every other server of the process, such as a cockpit that serves
the simulator: it hides its own lines below WARNING, and leaves the levels, the handlers and the lines of the others alone."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterator

import pytest

from nebi.simulator import MockNebiRobot

LOGGERS = ("uvicorn.error", "uvicorn.access")
ANOTHER_SERVER = "a line of another server"


class Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[tuple[int, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append((record.levelno, record.getMessage()))


@pytest.fixture()
def uvicorn_log() -> Iterator[Records]:
    """What reaches uvicorn's loggers, which another server of the process has set to INFO."""
    records = Records()
    loggers = [(logging.getLogger(name), logging.getLogger(name).level) for name in LOGGERS]
    for logger, _level in loggers:
        logger.setLevel(logging.INFO)
        logger.addHandler(records)
    yield records
    for logger, level in loggers:
        logger.removeHandler(records)
        logger.setLevel(level)


async def exchange(port: int, request: bytes) -> bytes:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(request)
        await writer.drain()
        return await asyncio.wait_for(reader.read(), timeout=5.0)  # the server closes the connection after its answer
    finally:
        writer.close()


async def test_the_simulator_keeps_its_own_lines_below_warning_out_of_the_log_of_another_server(uvicorn_log: Records) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        answer = await exchange(
            sim.http_port, b"GET /config/v1/local/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        )
        assert answer.startswith(b"HTTP/1.1 200")
        assert (await exchange(sim.http_port, b"not a request\r\n\r\n")).startswith(b"HTTP/1.1 400")
        logging.getLogger("uvicorn.error").info(ANOTHER_SERVER)
    finally:
        await sim.stop()
    assert [logging.getLogger(name).level for name in LOGGERS] == [logging.INFO, logging.INFO]
    assert (logging.INFO, ANOTHER_SERVER) in uvicorn_log.lines
    assert [line for line in uvicorn_log.lines if line[0] < logging.WARNING] == [(logging.INFO, ANOTHER_SERVER)]
    assert (logging.WARNING, "Invalid HTTP request received.") in uvicorn_log.lines  # its warnings stay
