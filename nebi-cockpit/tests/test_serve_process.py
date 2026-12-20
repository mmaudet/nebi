"""`nebi-cockpit serve` as a process of its own. The other tests of this package build its app in theirs."""

from __future__ import annotations

import http.client
import signal
import socket
import subprocess
import sys
import time


def _watch_the_video(port: int, timeout: float = 20.0) -> http.client.HTTPConnection:
    """Wait for the server, then hold its video open. Without a robot it has no picture, and no end either."""
    deadline = time.monotonic() + timeout
    while True:
        viewer = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
        try:
            viewer.request("GET", "/api/video/mjpeg")
            break
        except ConnectionRefusedError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)
    assert viewer.getresponse().status == 200
    return viewer


def test_ctrl_c_ends_the_server_while_somebody_watches_the_video(tmp_path) -> None:
    """Without `--sim`: the simulator's own server turns uvicorn's INFO lines off for the whole process
    (https://github.com/mmaudet/nebi/issues/86), and the last one is the proof that the end of the app ran."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    log = tmp_path / "serve.log"
    command = [sys.executable, "-m", "nebi_cockpit.cli", "serve", "--port", str(port)]
    with log.open("w") as output, subprocess.Popen(command, stdout=output, stderr=output) as server:
        try:
            viewer = _watch_the_video(port)
            server.send_signal(signal.SIGINT)
            assert server.wait(timeout=10.0) == 0
        finally:
            server.kill()
    viewer.close()
    assert "Application shutdown complete" in log.read_text()  # `NebiServerManager.shutdown`, which releases the robot
