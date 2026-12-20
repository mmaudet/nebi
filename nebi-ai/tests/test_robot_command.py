"""`robot_command` runs a list of commands and refuses every other one: the commands of the dedicated tools, within the limits
of these tools, five harmless core commands, and the commands of installed extensions."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from nebi.extension_loader import reset_extensions, use_extensions
from nebi_ai.bridge import RobotBridge, RobotTarget
from nebi_ai.config import PetConfig
from nebi_ai.tools import build_robot_tools
from nebi_cli import spec
from nebi_cli.command_table import CORE_COMMANDS
from nebi_cli.extensions import AgentExtensionContext, Args, Cmd, CommandGroup, command

WITH_A_TOOL = set(
    [
        "look",
        "listen",
        "state",
        "care",
        "targets",
        "who",
        "meet",
        "events",
        "wait",
        "faults",
        "info",
        "say",
        "sound",
        "emote",
        "eyes",
        "body",
        "tilt",
        "zoom",
        "photo",
        "record",
        "stand",
        "sit",
        "stop",
        "dock",
        "undock",
        "drive",
        "turn",
        "height",
        "jump",
        "mode",
        "track",
        "follow",
        "unfollow",
        "idle",
        "schema",
    ]
)
WITHOUT_A_TOOL = {"media", "note", "recall", "remote", "topics"}


class RecordingBridge(RobotBridge):
    """Answers every command at once, without a robot, and keeps what it was asked."""

    def __init__(self) -> None:
        super().__init__(RobotTarget(sim=True))
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, command: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((command, dict(args or {})))
        return {"ok": True, "result": {}}


class PatrolCommands(CommandGroup):
    @command("greet")
    async def greet(self, a: Args) -> dict[str, Any]:
        return {"summary": f"hello {a['who']}"}

    @command("patrol")
    async def patrol(self, a: Args) -> dict[str, Any]:
        return {"summary": "patrolling"}


class PatrolExtension:
    name = "patrol"

    def setup_agent(self, ctx: AgentExtensionContext) -> None:
        ctx.add_commands(
            [
                Cmd("greet", "patrol", "Greet somebody.", (spec.Arg("who", required=True),)),
                Cmd("patrol", "patrol", "Drive around.", moves_robot=True, motion_kind="body"),
            ],
            PatrolCommands,
            group_titles={"patrol": "Patrol (test)"},
        )


@pytest.fixture(autouse=True)
def extensions() -> Iterator[None]:
    """One extension, with a command that drives the robot, instead of the installed ones."""
    reset_extensions()
    use_extensions([PatrolExtension()])
    yield
    reset_extensions()


@pytest.fixture()
def bridge() -> RecordingBridge:
    return RecordingBridge()


def robot_command(bridge: RobotBridge, *, autonomous: bool = False, **config: Any) -> Callable[..., Any]:
    tools = {t.name: t for t in build_robot_tools(bridge, lambda: PetConfig(**config), lambda: autonomous)}

    async def run(name: str, /, **args: Any) -> dict[str, Any]:
        answer = await tools["robot_command"].ainvoke({"command": name, "args_json": json.dumps(args)})
        envelope: dict[str, Any] = json.loads(answer)
        return envelope

    return run


# --------------------------------------------------------------------------------------------------- what it refuses


@pytest.mark.parametrize(
    "name", ["pub", "req", "params", "flip", "estop", "down", "move", "gear", "shutdown", "connect", "no-such"]
)
async def test_any_other_command_is_refused_before_it_reaches_the_robot(bridge: RecordingBridge, name: str) -> None:
    answer = await robot_command(bridge)(name)
    assert answer["ok"] is False and answer["error"]["code"] == "COMMAND_BLOCKED"
    assert bridge.calls == []


async def test_the_core_commands_it_runs_are_these_and_no_other(bridge: RecordingBridge) -> None:
    run = robot_command(bridge)
    refused = {c.name for c in CORE_COMMANDS if (await run(c.name)).get("error", {}).get("code") == "COMMAND_BLOCKED"}
    assert {c.name for c in CORE_COMMANDS} - refused == WITH_A_TOOL | WITHOUT_A_TOOL


async def test_a_core_command_added_later_is_refused(bridge: RecordingBridge, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(spec.COMMANDS_BY_NAME, "warp", Cmd("warp", "move", "Added to nebi after this list."))
    answer = await robot_command(bridge)("warp")
    assert answer["error"]["code"] == "COMMAND_BLOCKED" and bridge.calls == []


@pytest.mark.parametrize(
    "args",
    [
        {"action": "rm", "file_id": "7"},
        {"action": "RM", "file_id": "7"},
        {"action": ["rm"], "file_id": "7"},
        {"action": "get", "file_id": "7", "out": "/tmp/anywhere"},
        {"action": "get", "file_id": "7", "out": 0},  # nebi reads it as the path "0"
    ],
    ids=["rm", "RM", "rm in a list", "get to a path", "get to the path 0"],
)
async def test_media_neither_deletes_a_file_nor_writes_where_the_model_says(
    bridge: RecordingBridge, args: dict[str, Any]
) -> None:
    answer = await robot_command(bridge)("media", **args)
    assert answer["error"]["code"] == "COMMAND_BLOCKED" and bridge.calls == []


# ------------------------------------------------------------------------------------------------------ what it runs


async def test_commands_still_work_on_the_simulator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nebi_cli.pet_ops.MEMORY_FILE", tmp_path / "memory.json")
    bridge = RobotBridge(RobotTarget(sim=True))
    await bridge.start()
    try:
        run = robot_command(bridge)
        assert (await run("state"))["ok"] is True
        assert (await run("note", text="Alice likes the red ball"))["ok"] is True
        assert "red ball" in (await run("recall", query="ball"))["result"]["memories"][0]["text"]
        assert (await run("greet", who="Bob"))["result"]["summary"] == "hello Bob"
    finally:
        await bridge.stop()


@pytest.mark.parametrize("args", [{}, {"action": None}, {"action": "ls"}, {"action": "stats"}, {"action": "get", "file_id": "7"}])
async def test_media_lists_counts_and_fetches(bridge: RecordingBridge, args: dict[str, Any]) -> None:
    assert (await robot_command(bridge)("media", **args))["ok"] is True
    assert bridge.calls == [("media", args)]


@pytest.mark.parametrize(
    ("name", "args", "sent"),
    [
        ("drive", {"direction": "forward", "distance": 5, "speed": 1}, {"direction": "forward", "distance": 0.5, "speed": 0.7}),
        ("drive", {"direction": "left", "distance": "20cm"}, {"direction": "left", "distance": 0.2, "speed": 0.35}),
        ("turn", {"direction": "right", "degrees": 720}, {"direction": "right", "degrees": 180.0}),
        ("tilt", {"direction": "up", "for": "9s"}, {"direction": "up", "for": 2.0}),
        ("wait", {"for": "person", "timeout": 600}, {"for": "person", "timeout": 60.0}),
        ("faults", {"clear": "0x6"}, {"clear": "0x6"}),
        ("follow", {"style": "trail", "distance": 2}, {"style": "trail", "distance": 2.0}),
        ("stand", {"force": None}, {}),
    ],
)
async def test_a_command_with_a_tool_runs_within_that_tools_limits(
    bridge: RecordingBridge, name: str, args: dict[str, Any], sent: dict[str, Any]
) -> None:
    assert (await robot_command(bridge, max_drive_m=0.5)(name, **args))["ok"] is True
    assert bridge.calls == [(name, sent)]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("drive", {"direction": "forward", "force": True}),
        ("jump", {"ignore_carried": True}),
        ("look", {"out": "/tmp/anywhere.jpg"}),
        ("drive", {"direction": "forward", "distance": "far"}),
        ("drive", {}),
        ("meet", {}),
    ],
    ids=["force", "ignore carried", "a path", "not a distance", "no direction", "no name"],
)
async def test_an_argument_that_the_tool_does_not_take_is_refused(
    bridge: RecordingBridge, name: str, args: dict[str, Any]
) -> None:
    answer = await robot_command(bridge)(name, **args)
    assert answer["ok"] is False and answer["error"]["code"] == "BAD_ARGUMENT"
    assert bridge.calls == []


async def test_the_description_lists_what_it_runs(bridge: RecordingBridge) -> None:
    tool = next(t for t in build_robot_tools(bridge, PetConfig) if t.name == "robot_command")
    listed = tool.description.partition("Commands: ")[2].partition(" and")[0].replace(",", " ").split()
    assert set(listed) == WITH_A_TOOL | WITHOUT_A_TOOL | {"sense", "feel"}
    assert "installed extensions" in tool.description


# -------------------------------------------------------------------------------------- settings of the pet still apply


MOVES = [
    ("stand", {}),
    ("drive", {"direction": "forward"}),
    ("turn", {"direction": "left"}),
    ("height", {"value": 0.5}),
    ("jump", {}),
    ("dock", {}),
    ("undock", {}),
    ("follow", {"style": "trail"}),
    ("patrol", {}),
]


@pytest.mark.parametrize(("name", "args"), MOVES, ids=[name for name, _ in MOVES])
async def test_an_autonomous_turn_moves_the_robot_only_when_driving_is_allowed(
    bridge: RecordingBridge, name: str, args: dict[str, Any]
) -> None:
    answer = await robot_command(bridge, autonomous=True)(name, **args)
    assert answer["error"]["code"] == "AUTONOMY_LOCOMOTION_LOCKED" and bridge.calls == []
    assert (await robot_command(bridge, autonomous=True, autonomy_allow_drive=True)(name, **args))["ok"] is True
    assert [called for called, _ in bridge.calls] == [name]


async def test_an_autonomous_turn_may_run_an_extension_command_that_stays_in_place(bridge: RecordingBridge) -> None:
    assert (await robot_command(bridge, autonomous=True)("greet", who="Bob"))["ok"] is True


@pytest.mark.parametrize(("name", "args"), [("say", {"text": "hi"}), ("sound", {"name": "beep"})])
async def test_a_muted_pet_stays_silent(bridge: RecordingBridge, name: str, args: dict[str, Any]) -> None:
    answer = await robot_command(bridge, voice_enabled=False)(name, **args)
    assert answer["error"]["code"] == "VOICE_DISABLED" and bridge.calls == []
