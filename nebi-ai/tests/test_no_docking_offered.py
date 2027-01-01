"""nebi-ai no longer offers to dock the robot, and no prompt tells it to.

`nebi dock` and `nebi undock` are refused until a robot with a base has been checked: Mondo's reference gives the docking
sub-mode 2 of the Pet mission, where nebi sent 1 to dock and 2 to undock, and nobody has checked either on an LZ100
(https://github.com/mmaudet/nebi/issues/10; the refusal is https://github.com/mmaudet/nebi/issues/122). So an assistant
has no tool for either, in the agent or in the live session, the web page has no button for them, and the prompts ask it
to sit when the battery is low. `robot_command` refuses both names, as it refuses every command that has no tool.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi_ai.agent import PetAgentSession, TurnRecord, build_system_prompt
from nebi_ai.bridge import RobotBridge, RobotTarget
from nebi_ai.config import MemoryStore, PetConfig
from nebi_ai.live import GeminiLiveManager, build_live_system_instruction, build_live_tool_declarations
from nebi_ai.tools import build_robot_tools
from nebi_ai.web import create_web_app


class RecordingBridge(RobotBridge):
    """Answers every command at once, without a robot, and keeps what it was asked."""

    def __init__(self) -> None:
        super().__init__(RobotTarget(sim=True))
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def call(self, command: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((command, dict(args or {})))
        return {"ok": True, "result": {}}


def test_the_agent_has_no_tool_to_dock_or_undock_and_none_talks_of_a_charging_dock() -> None:
    tools = build_robot_tools(RecordingBridge(), PetConfig)
    names = {t.name for t in tools}

    assert {"robot_stand", "robot_sit", "robot_stop", "robot_drive", "robot_command"} <= names  # the others stay
    assert names.isdisjoint({"robot_dock", "robot_undock"})
    for tool in tools:
        said = (tool.description or "").lower().replace("docked", "")  # `docked` is a field of the state, and an event
        assert "dock" not in said, tool.name


@pytest.mark.parametrize("command", ["dock", "undock"])
async def test_robot_command_refuses_both_since_no_tool_runs_them(command: str) -> None:
    bridge = RecordingBridge()
    tools = {t.name: t for t in build_robot_tools(bridge, PetConfig)}

    answer = await tools["robot_command"].ainvoke({"command": command, "args_json": "{}"})

    assert '"COMMAND_BLOCKED"' in answer
    assert bridge.calls == []
    assert (
        command
        not in tools["robot_command"].description.partition("Commands: ")[2].partition(" and")[0].replace(",", " ").split()
    )


def test_the_live_session_declares_no_tool_to_dock() -> None:
    names = {fd.name for tool in build_live_tool_declarations() for fd in (tool.function_declarations or [])}

    assert {"robot_stand", "robot_sit", "robot_look", "ask_deep_agent"} <= names  # the others stay
    assert "robot_dock" not in names and "robot_undock" not in names


async def test_a_live_call_of_robot_dock_is_an_unknown_tool_and_reaches_no_robot(tmp_path: Path) -> None:
    async def nobody(_task: str) -> TurnRecord:
        raise AssertionError("no tool was delegated")

    async def ignored(_turn: dict[str, Any]) -> None:
        return None

    bridge = RecordingBridge()
    live = GeminiLiveManager(
        bridge,
        MemoryStore(tmp_path / "home"),
        get_config=PetConfig,
        get_api_key=lambda: None,
        delegate_deep_agent=nobody,
        on_turn=ignored,
        on_event=lambda _name, _info: None,
    )

    answer, ok = await live._execute_live_tool("robot_dock", {})

    assert ok is False and answer["error"] == "Unknown Live tool: robot_dock"
    assert bridge.calls == []
    assert (await live._execute_live_tool("robot_sit", {}))[1] is True  # a tool that stays still goes through
    assert bridge.calls == [("sit", {})]


def test_the_prompts_ask_to_sit_when_the_battery_is_low_and_never_to_dock() -> None:
    agent = build_system_prompt(PetConfig())
    live = build_live_system_instruction(PetConfig(), "")

    assert "and sit when battery is low." in agent
    assert "and sit if battery is low." in live
    for prompt in (agent, live):
        assert "sit/dock" not in prompt and "sit or dock" not in prompt
        assert "robot_dock" not in prompt and "robot_undock" not in prompt


def test_the_web_page_has_no_dock_button_and_its_quick_action_is_unknown(tmp_path: Path) -> None:
    bridge = RecordingBridge()
    session = PetAgentSession(bridge, memory_store=MemoryStore(tmp_path / "home"))
    app = create_web_app(session, manage_lifecycle=False, start_autonomy=False)

    with TestClient(app) as client:
        page = client.get("/").text
        refused = client.post("/api/action", json={"action": "dock"})
        sat = client.post("/api/action", json={"action": "sit"})

    assert 'data-act="dock"' not in page
    assert 'data-act="sit"' in page and 'data-act="stand"' in page  # the other buttons stay
    assert refused.status_code == 400 and "Unknown quick action: 'dock'" in refused.json()["detail"]
    assert sat.status_code == 200
    assert bridge.calls == [("sit", {})]
