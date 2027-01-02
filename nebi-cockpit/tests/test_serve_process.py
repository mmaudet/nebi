"""`nebi-cockpit serve` as a process of its own. The other tests of this package build its app in theirs."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def cockpit_process(tmp_path: Path, *args: str) -> Iterator[tuple[subprocess.Popen[bytes], int, Path]]:
    """`nebi-cockpit serve <args>` on a free port, with a throwaway home and none of the developer's PYNEBI_* and NEBI_*
    settings; yields the process, its port and its log. Killed at the end if it still runs."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    home, log = tmp_path / "home", tmp_path / "serve.log"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYNEBI_", "NEBI_"))}
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        PYNEBI_TTS_SYSTEM="0",  # never speak through the OS
        NO_PROXY="127.0.0.1,localhost",  # the simulator is on this machine, whatever proxy the developer uses
        no_proxy="127.0.0.1,localhost",
    )
    # The extensions stay out, as in every test of this package (conftest.py), which this environment no longer says
    command = [sys.executable, "-m", "nebi_cockpit.cli", "serve", "--no-extensions", "--port", str(port), *args]
    with log.open("w") as output, subprocess.Popen(command, stdout=output, stderr=output, env=env) as server:
        try:
            yield server, port, log
        finally:
            server.kill()


def open_get(port: int, path: str, timeout: float = 20.0) -> http.client.HTTPConnection:
    """A connection that sends `GET path` once the server is up. Its answer is the caller's to read, or not."""
    deadline = time.monotonic() + timeout
    while True:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
        try:
            connection.request("GET", path)
            return connection
        except ConnectionRefusedError:
            connection.close()
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def status_of(port: int, path: str) -> int:
    """The status of `GET path`, once the server is up."""
    connection = open_get(port, path)
    try:
        return connection.getresponse().status
    finally:
        connection.close()


def test_ctrl_c_ends_the_server_while_somebody_watches_the_video(tmp_path) -> None:
    with cockpit_process(tmp_path, "--sim") as (server, port, log):
        viewer = open_get(port, "/api/video/mjpeg")
        try:
            assert viewer.getresponse().status == 200  # a response that has no end of its own
            server.send_signal(signal.SIGINT)
            assert server.wait(timeout=10.0) == 0
        finally:
            viewer.close()
    assert "Application shutdown complete" in log.read_text()  # `NebiServerManager.shutdown`, which releases the robot


def test_serve_with_the_simulator_says_where_to_open_the_page_and_keeps_its_log(tmp_path) -> None:
    """The simulator's own HTTP server used to set uvicorn's loggers to WARNING for the whole process."""
    with cockpit_process(tmp_path, "--sim") as (server, port, log):
        assert status_of(port, "/api/status") == 200
        assert status_of(port, "/api/media/stats") == 200  # through the simulator's own HTTP server
        server.send_signal(signal.SIGINT)
        assert server.wait(timeout=10.0) == 0
    lines = log.read_text().splitlines()
    assert f"[nebi-cockpit] Open  http://127.0.0.1:{port}/" in lines
    (running,) = [line for line in lines if "Uvicorn running on" in line]  # uvicorn leaves it out for a server given sockets
    assert f"http://127.0.0.1:{port} " in running
    assert any('"GET /api/media/stats HTTP/1.1" 200' in line for line in lines)
    assert any("Application shutdown complete" in line for line in lines)
    # What the simulator's server would show of its own: its start, and the request that the cockpit passed on to it
    assert sum("Started server process" in line for line in lines) == 1
    assert not any('"GET /media/stats ' in line for line in lines)


def test_serve_with_the_simulator_says_the_first_heartbeat_in_its_log_and_in_its_status(tmp_path) -> None:
    """Issue 123. The line reaches the log of the process, which is not set up for the logger of nebi's library, and no latch
    file is written under the home folder of the process."""
    with cockpit_process(tmp_path, "--sim") as (server, port, log):
        connection = open_get(port, "/api/status")
        try:
            facts = json.loads(connection.getresponse().read())["connection"]["first_heartbeat"]
        finally:
            connection.close()
        server.send_signal(signal.SIGINT)
        assert server.wait(timeout=10.0) == 0
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, "
        "so it starts at 0; bit 58 at 0 (not paused), a new session starts with no pause"
    )
    assert facts["line"] == line and facts["target"].startswith("127.0.0.1:")
    assert f"[nebi-cockpit] {line}" in log.read_text().splitlines()
    assert not (tmp_path / "home" / ".config" / "pynebi" / "stand_fold_latch.json").exists()  # a simulator has no latch to write
