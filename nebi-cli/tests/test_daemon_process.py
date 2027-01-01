"""`nebi down`: the background process that `nebi up` started ends, the cockpit that a user started stays.

The first tests run the process itself. The other tests of this package build its app in their own process, where the module
of the daemon is imported once, under its own name."""

from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from importlib import metadata
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi_cli import cli
from nebi_cli.daemon import create_agent_app
from nebi_cli.errors import EXIT_TIMEOUT

Nebi = Callable[..., dict[str, Any]]


@pytest.fixture()
def port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        return listener.getsockname()[1]


@pytest.fixture()
def pidfile(tmp_path) -> Iterator[Path]:
    path = tmp_path / "cache" / "daemon.pid"
    yield path
    if path.exists():  # the test failed before the process ended
        os.kill(int(path.read_text()), signal.SIGKILL)


@pytest.fixture()
def nebi(tmp_path, port, pidfile) -> Nebi:
    """`nebi("up", "--sim")` runs the CLI and returns its reply. The port, the saved target and the cache are the test's own, and
    nebi-cli's cockpit extension is on, as it is wherever nebi-cli is installed."""
    others = {ep.name for ep in metadata.entry_points(group="nebi.extensions")} - {"nebi-cli"}
    env = os.environ | {
        "NEBI_PORT": str(port),
        "NEBI_CONFIG": str(tmp_path / "agent.json"),
        "NEBI_CACHE_DIR": str(pidfile.parent),
        "PYNEBI_DISABLE_EXTENSIONS": ",".join(sorted(others)),
    }

    def run(*argv: str) -> dict[str, Any]:
        command = [sys.executable, "-m", "nebi_cli.cli", *argv]
        return json.loads(subprocess.run(command, env=env, capture_output=True, text=True, timeout=60.0, check=False).stdout)

    return run


def ended(pid: int) -> bool:
    try:
        os.kill(pid, 0)  # sends nothing, only asks
    except ProcessLookupError:
        return True
    return False


def wait_for(pred: Callable[[], object], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.05)
    return bool(pred())


def test_nebi_down_ends_the_process_that_nebi_up_started(nebi, pidfile) -> None:
    up = nebi("up", "--sim")
    assert up["ok"] and up["result"]["daemon_spawned"] is True, up
    pid = int(pidfile.read_text())
    down = nebi("down")
    assert down["ok"] and down["result"] == {"was_running": True, "stopped": True}, down
    assert wait_for(lambda: ended(pid))
    assert nebi("down")["result"] == {"was_running": False}


def test_nebi_down_ends_it_with_the_page_of_the_cockpit_open(nebi, port, pidfile) -> None:
    """The process shows the cockpit too, and the video that a page plays has no end of its own."""
    assert nebi("up", "--sim")["ok"]
    pid = int(pidfile.read_text())
    page = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
    page.request("GET", "/api/video/mjpeg")
    assert page.getresponse().read(1000)
    down = nebi("down")
    assert down["ok"] and down["result"] == {"was_running": True, "stopped": True}, down
    assert wait_for(lambda: ended(pid))
    page.close()


@pytest.fixture()
def empty_home(monkeypatch, tmp_path) -> Path:
    """A home folder with nothing in it, which the processes of the test use: the latch file of the user is not there to read. It
    has to come before `nebi` in the arguments of a test, since `nebi` copies the environment when it is made."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in ("PYNEBI_LATCH_FILE", "PYNEBI_LATCH_FORCE_KEY"):
        monkeypatch.delenv(name, raising=False)
    return home


def test_nebi_up_says_the_first_heartbeat_in_its_reply_and_the_daemon_log_has_the_line(empty_home, nebi, pidfile) -> None:
    """Issue 123. The daemon's log is the one that `nebi up` points to when something is wrong: it has the line of each
    session."""
    up = nebi("up", "--sim")
    assert up["ok"], up
    facts = up["result"]["first_heartbeat"]
    line = (
        f"First heartbeat to {facts['target']}: bit 59 at 0 (stand), no latch is kept for a loopback address or the simulator, "
        "so it starts at 0; bit 58 at 0 (not paused), a new session starts with no pause"
    )
    assert facts["line"] == line and facts["target"].startswith("127.0.0.1:")
    assert nebi("status")["result"]["first_heartbeat"] == facts  # `nebi status` shows it while the session lasts

    assert nebi("down")["ok"]
    log = (pidfile.parent / "daemon.log").read_text().splitlines()
    said = next(entry for entry in log if "First heartbeat to " in entry)
    assert said.endswith(f" INFO nebi.first_heartbeat: {line}")
    # The daemon saves the identity of its client under the home folder, as for any use of nebi. A simulator keeps no latch, so
    # there is none to write there.
    assert "stand_fold_latch.json" not in {written.name for written in empty_home.rglob("*")}


@pytest.fixture()
def process() -> Iterator[subprocess.Popen[bytes]]:
    """In the place of the daemon: a process that runs until it is killed."""
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"]) as sleeper:
        yield sleeper
        sleeper.kill()


@pytest.mark.parametrize("port_closed", [False, True], ids=["that still answers", "whose port is closed already"])
def test_nebi_down_is_an_error_when_the_process_does_not_end(monkeypatch, process, port_closed) -> None:
    asked: list[str] = []
    monkeypatch.setattr(cli, "DAEMON_STOP_TIMEOUT_S", 0.3)
    monkeypatch.setattr(cli, "ping", lambda port: {} if asked and port_closed else {"agent": True, "pid": process.pid})
    monkeypatch.setattr(cli, "call", lambda port, command, args, timeout: asked.append(command) or {"ok": True, "result": {}})
    with pytest.raises(cli.CliError) as error:
        cli.cmd_down(1)
    assert asked == ["shutdown"]
    assert error.value.code == "DAEMON_STILL_RUNNING" and error.value.exit_code == EXIT_TIMEOUT
    assert f"pid {process.pid}" in error.value.message and f"kill -9 {process.pid}" in error.value.hint


def test_a_process_that_crashes_as_it_stops_has_ended(monkeypatch, process) -> None:
    """It leaves its pid file behind, so the file proves nothing."""

    def crash(port: int, command: str, args: dict[str, Any], timeout: float) -> dict[str, Any]:
        process.kill()
        process.wait()
        return {"ok": True, "result": {}}

    monkeypatch.setattr(cli, "ping", lambda port: {"agent": True, "pid": process.pid} if process.returncode is None else {})
    monkeypatch.setattr(cli, "call", crash)
    assert cli.cmd_down(1)["result"] == {"was_running": True, "stopped": True}


def test_nebi_down_never_advises_to_end_the_cockpit_of_the_user(monkeypatch) -> None:
    def no_reply(port: int, command: str, args: dict[str, Any], timeout: float) -> dict[str, Any]:
        raise cli.CliError("CLI_TIMEOUT", "No reply from daemon within 15s.", exit_code=EXIT_TIMEOUT)

    monkeypatch.setattr(cli, "ping", lambda port: {"agent": True, "pid": 4242, "embedded": True})
    monkeypatch.setattr(cli, "call", no_reply)
    with pytest.raises(cli.CliError) as error:
        cli.cmd_down(1)
    assert error.value.code == "CLI_TIMEOUT"


def test_nebi_down_leaves_the_cockpit_of_the_user_and_says_so_at_once(monkeypatch) -> None:
    app, _runtime = create_agent_app(port=0, start_simulator=True, embedded=True)
    with TestClient(app) as http:
        monkeypatch.setattr(cli, "ping", lambda port: http.get("/agent/ping").json())
        monkeypatch.setattr(
            cli,
            "call",
            lambda port, command, args, timeout: http.post("/agent/call", json={"command": command, "args": args}).json(),
        )
        started = time.monotonic()
        down = cli.cmd_down(1)
        assert time.monotonic() - started < 2.0  # nothing to wait for
        assert down["ok"] and down["result"]["was_running"] is True and down["result"]["stopped"] is False, down
        assert down["result"]["embedded"] is True and "motion stopped" in down["result"]["note"]
        assert http.get("/agent/ping").json()["agent"] is True
