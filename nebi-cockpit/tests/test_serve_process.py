"""`nebi-cockpit serve` as a process of its own. The other tests of this package build its app in theirs."""

from __future__ import annotations

import http.client
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def serving(log: Path, *args: str) -> Iterator[tuple[subprocess.Popen[bytes], int]]:
    """`nebi-cockpit serve <args>` on a free port, with its output in `log`. Killed at the end if it still runs."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    command = [sys.executable, "-m", "nebi_cockpit.cli", "serve", "--port", str(port), *args]
    with log.open("w") as output, subprocess.Popen(command, stdout=output, stderr=output) as server:
        try:
            yield server, port
        finally:
            server.kill()


def request(port: int, path: str, timeout: float = 20.0) -> http.client.HTTPConnection:
    """Wait for the server, then send `GET path`. The answer is the caller's to read, or not."""
    deadline = time.monotonic() + timeout
    while True:
        caller = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
        try:
            caller.request("GET", path)
            return caller
        except ConnectionRefusedError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_ctrl_c_ends_the_server_while_somebody_watches_the_video(tmp_path) -> None:
    log = tmp_path / "serve.log"
    with serving(log, "--sim") as (server, port):
        viewer = request(port, "/api/video/mjpeg")
        assert viewer.getresponse().status == 200  # a response that has no end of its own
        server.send_signal(signal.SIGINT)
        assert server.wait(timeout=10.0) == 0
    viewer.close()
    assert "Application shutdown complete" in log.read_text()  # `NebiServerManager.shutdown`, which releases the robot


def test_serve_with_the_simulator_says_where_to_open_the_page_and_keeps_its_log(tmp_path) -> None:
    """The simulator's own HTTP server used to set uvicorn's loggers to WARNING for the whole process."""
    log = tmp_path / "serve.log"
    with serving(log, "--sim") as (server, port):
        assert request(port, "/api/status").getresponse().status == 200
        assert request(port, "/api/media/stats").getresponse().status == 200  # through the simulator's own HTTP server
        server.send_signal(signal.SIGINT)
        assert server.wait(timeout=10.0) == 0
    lines = log.read_text().splitlines()
    assert f"[nebi-cockpit] Open  http://127.0.0.1:{port}/" in lines
    (running,) = [line for line in lines if "Uvicorn running on" in line]  # none from the simulator's server
    assert f"http://127.0.0.1:{port} " in running
    assert any('"GET /api/media/stats HTTP/1.1" 200' in line for line in lines)
    assert any("Application shutdown complete" in line for line in lines)
