"""The setting of nebi's own carried-state source: `nebi up --carried-source` turns it on and saves the choice with the target (in
`~/.config/pynebi/agent.json`), so that a bare `nebi up` and the `nebi up` that other commands run on their own keep it, and
`nebi up --no-carried-source` forgets the choice. A source that is on stays on until the daemon, or the cockpit that hosts it,
ends: asking for it off takes effect at the next start, and the daemon says so. `nebi status` says whether the source is on,
and whether the choice is saved.

The CLI side runs with no daemon and no config file: what it sends to `connect` and what it saves are read from fakes of the
four things that touch the outside (`load_config`, `save_config`, `daemon_alive`, `call`). The daemon side is the real daemon on
the simulator, through the same call that `nebi` makes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_extension import FakeExtension
from nebi_cli import cli as nebi_cli
from nebi_cli import cockpit_ext, pet_ops
from nebi_cli import spec as S
from nebi_cli.cli import CliError, build_parser
from nebi_cli.daemon import create_agent_app
from nebi_cli.runtime import AgentRuntime
from nebi_cockpit.cli import main as cockpit_main

# ------------------------------------------------------------------ the CLI side: what is sent, and what is saved


@dataclass
class Cli:
    """The CLI process with no daemon and no config file of its own: what it sends to `connect`, and what it saves."""

    config: dict[str, Any] = field(default_factory=dict)
    sent: list[dict[str, Any]] = field(default_factory=list)
    alive: bool = True

    def up(self, *argv: str) -> dict[str, Any]:
        return nebi_cli.cmd_up(build_parser().parse_args(["up", *argv]), 18999, [])


@pytest.fixture()
def cli(monkeypatch) -> Cli:
    fake = Cli()
    monkeypatch.setattr(nebi_cli, "load_config", lambda: {k: v for k, v in fake.config.items()})
    monkeypatch.setattr(nebi_cli, "save_config", lambda saved: setattr(fake, "config", dict(saved)))
    monkeypatch.setattr(nebi_cli, "daemon_alive", lambda _port: fake.alive)
    monkeypatch.setattr(nebi_cli, "spawn_daemon", lambda _port: setattr(fake, "alive", True))
    monkeypatch.setattr(nebi_cli, "call", lambda _port, _cmd, args, **_kw: fake.sent.append(args) or {"ok": True, "result": {}})
    return fake


def test_the_options_are_two_of_nebi_up() -> None:
    parser = build_parser()
    assert parser.parse_args(["up", "--sim", "--carried-source"]).carried_source is True
    assert parser.parse_args(["up", "--sim", "--no-carried-source"]).no_carried_source is True
    bare = parser.parse_args(["up", "--sim"])
    assert bare.carried_source is False and bare.no_carried_source is False


def test_nebi_up_carried_source_is_saved_with_the_target_and_a_bare_nebi_up_keeps_it(cli: Cli) -> None:
    assert cli.up("--sim", "--carried-source")["ok"]
    assert cli.sent == [{"sim": True, "carried_source": True}]
    assert cli.config == {"target": {"sim": True}, "carried_source": True}

    cli.sent.clear()
    assert cli.up()["ok"]  # the target is reused, and the choice with it
    assert cli.sent == [{"sim": True, "carried_source": True}]
    assert cli.config == {"target": {"sim": True}, "carried_source": True}


def test_nebi_up_no_carried_source_turns_it_off_and_forgets_the_choice(cli: Cli) -> None:
    cli.config = {"target": {"sim": True}, "carried_source": True, "port": 8766}
    assert cli.up("--no-carried-source")["ok"]
    assert cli.sent == [{"sim": True, "carried_source": False}]  # the daemon says that a source which is on stays on
    assert cli.config == {"target": {"sim": True}, "port": 8766}  # the rest of the file is as it was

    cli.sent.clear()
    assert cli.up()["ok"]
    assert cli.sent == [{"sim": True}]  # and nothing is asked for any more


def test_a_config_file_from_before_the_option_is_read_as_off_and_stays_as_it_was(cli: Cli) -> None:
    cli.config = {"target": {"host": "192.0.2.10"}, "port": 8766}
    assert cli.up()["ok"]
    assert cli.sent == [{"host": "192.0.2.10"}]
    assert cli.config == {"target": {"host": "192.0.2.10"}, "port": 8766}


def test_a_nebi_up_that_does_not_connect_saves_nothing(cli: Cli, monkeypatch) -> None:
    monkeypatch.setattr(nebi_cli, "call", lambda *_a, **_kw: {"ok": False, "error": {"code": "X"}})
    assert not cli.up("--sim", "--carried-source")["ok"]
    assert cli.config == {}


def test_the_two_options_together_are_a_usage_error_and_send_nothing(cli: Cli) -> None:
    with pytest.raises(CliError) as refused:
        cli.up("--sim", "--carried-source", "--no-carried-source")
    assert refused.value.code == "USAGE" and refused.value.exit_code == S.EXIT_USAGE
    assert cli.sent == [] and cli.config == {}


@pytest.mark.parametrize("saved", [True, False])
def test_the_nebi_up_that_other_commands_run_on_their_own_keeps_the_choice(cli: Cli, saved: bool) -> None:
    cli.config = {"target": {"sim": True}, **({"carried_source": True} if saved else {})}
    cli.alive = False
    warnings: list[str] = []
    nebi_cli.ensure_daemon(18999, warnings)
    assert cli.sent == [{"sim": True, **({"carried_source": True} if saved else {})}]
    assert ("carried-state source" in warnings[0]) is saved, warnings


@pytest.mark.parametrize("daemon_running", [False, True])
def test_nebi_status_says_whether_the_choice_is_saved(cli: Cli, daemon_running: bool) -> None:
    cli.alive = daemon_running  # with a daemon, `nebi status` adds it to what the daemon says: its own `carried_source`
    assert nebi_cli.cmd_status(18999)["result"]["saved_carried_source"] is False
    cli.config = {"target": {"sim": True}, "carried_source": True}
    result = nebi_cli.cmd_status(18999)["result"]
    assert result["saved_carried_source"] is True and result["daemon_running"] is daemon_running


# ------------------------------------------------------------------ the daemon side: whether the source is on, and for how long


def _daemon(tmp_path, monkeypatch, extensions, *installed: Any) -> tuple[FastAPI, AgentRuntime]:
    monkeypatch.setattr(pet_ops, "MEMORY_FILE", tmp_path / "memory.json")
    monkeypatch.setattr(pet_ops, "FACES_FILE", tmp_path / "faces.json")
    extensions(*installed)  # none, or only the ones that a test brings: the carried state is nebi's own or nobody's
    return create_agent_app(port=0)


def test_nebi_status_of_the_daemon_says_whether_the_source_is_on(tmp_path, monkeypatch, extensions) -> None:
    app, runtime = _daemon(tmp_path, monkeypatch, extensions)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        assert call("status")["result"]["carried_source"] is False and runtime.carried_source is None
        assert call("connect", sim=True, carried_source=True)["result"]["carried_source"] is True
        assert call("status")["result"]["carried_source"] is True and runtime.carried_source is not None


def test_a_source_that_is_on_stays_on_and_the_daemon_says_so_when_it_is_asked_for_off(tmp_path, monkeypatch, extensions) -> None:
    app, runtime = _daemon(tmp_path, monkeypatch, extensions)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True, carried_source=True)["ok"]
        reply = call("connect", sim=True, carried_source=False)  # what `nebi up --no-carried-source` sends
        assert reply["ok"] and reply["result"]["carried_source"] is True, reply
        assert any("--no-carried-source" in w and "stays on in this daemon" in w for w in reply["warnings"]), reply
        assert call("status")["result"]["carried_source"] is True
        assert runtime.carried_source is not None and runtime.carried_source.running


def test_no_carried_source_says_nothing_when_the_source_is_off(tmp_path, monkeypatch, extensions) -> None:
    app, runtime = _daemon(tmp_path, monkeypatch, extensions)
    with TestClient(app) as http:
        reply = http.post("/agent/call", json={"command": "connect", "args": {"sim": True, "carried_source": False}}).json()
        assert reply["ok"] and reply["result"]["carried_source"] is False and not reply.get("warnings"), reply
        assert runtime.carried_source is None


def test_the_source_is_not_on_when_an_extension_that_tells_the_carried_state_keeps_its_place(
    tmp_path, monkeypatch, extensions
) -> None:
    app, runtime = _daemon(tmp_path, monkeypatch, extensions, FakeExtension())
    with TestClient(app) as http:
        assert http.post("/agent/call", json={"command": "connect", "args": {"sim": True, "carried_source": True}}).json()["ok"]
        status = http.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]
        assert status["carried_source"] is False and runtime.carried_source is None
        assert status["carried_state"]["source"] == "fake"


def test_nebi_status_of_a_cockpit_says_whether_the_source_is_on(monkeypatch, extensions) -> None:
    extensions(cockpit_ext.extension)
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    cockpit_main(["serve", "--sim", "--port", "18899", "--carried-source"])
    cockpit_main(["serve", "--sim", "--port", "18899"])
    for app, wanted in zip(served, (True, False), strict=True):
        with TestClient(app, base_url="http://127.0.0.1:18899") as tc:
            status = tc.post("/agent/call", json={"command": "status", "args": {}}).json()["result"]
            assert status["carried_source"] is wanted
