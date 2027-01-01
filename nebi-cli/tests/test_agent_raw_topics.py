"""`nebi pub` / `nebi req` and the destructive topics: the command as the agent API runs it (`/agent/call`), with the
simulator behind and a probe on the simulator's bus that records what the app sent it."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from importlib import resources
from typing import Any

import pytest
from fastapi.testclient import TestClient

from nebi.catalog.registry import CATALOG
from nebi_cli import spec as S
from nebi_cli.cli import build_parser, ns_to_args
from nebi_cli.daemon import create_agent_app
from nebi_cli.system_ops import DESTRUCTIVE_TOPICS

Call = Callable[..., dict[str, Any]]
Seen = Callable[[], list[tuple[str, Any]]]

# The destructive topics of issues #19, #22 and #42, each with a word its refusal must use to say what the topic does.
DESTRUCTIVE = {
    "/cmd/system/factory_reset_req": "factory reset",
    "/cmd/ota/upgrade_control_req": "OTA upgrade",
    "/cmd/storage/op_req": "storage operation",
    "/cmd/security/device_deactivate_req": "deactivates the device",
    "/cmd/common/accessory_deactivate_req": "deactivates an accessory",
    "/cmd/rc/joystick": "emergency stop",
    "/cmd/rc/joystick_calib_req": "joystick calibration",
    "/cmd/pnl/mode_ctrl_req": "positioning mode",
    "/cmd/nm/wifi_switch_to_ap_req": "hotspot",
    "/cmd/nm/wifi_switch_to_station_req": "Wi-Fi network",
    "/cmd/nm/wifi_connect_req": "Wi-Fi network",
    "/cmd/nm/wifi_provision_start_req": "MQTT endpoint",
    "/cmd/nm/wifi_provision_commit_req": "Wi-Fi network",
    "/cmd/md_gateway/mqtt_endpoint_update_req": "MQTT endpoint",
    "/cmd/security/device_activate_req": "activates the device",
    "/cmd/security/e2e_provision_req": "end-to-end",
}
MISSION_REQUEST = "/cmd/mission/request"


@pytest.fixture()
def robot() -> Iterator[tuple[Call, Seen]]:
    """`call(command, **args)` on the agent API, and `seen()`: every (topic, message) the simulated robot has received
    from the app so far."""
    app, runtime = create_agent_app(port=0)
    with TestClient(app) as http:

        def call(cmd: str, **args: Any) -> dict[str, Any]:
            return http.post("/agent/call", json={"command": cmd, "args": args}).json()

        assert call("connect", sim=True)["ok"]
        received: list[tuple[str, Any]] = []
        runtime.manager.simulator.bus.subscribe_all(lambda topic, msg, _seq: received.append((topic, msg)))

        def seen() -> list[tuple[str, Any]]:
            # A request and its answer cross the same link in order: once the answer is back, whatever was sent before arrived.
            assert call("req", topic="/cmd/common/get_version_req")["ok"]
            return list(received)

        yield call, seen


@pytest.fixture()
def disconnected() -> Iterator[Call]:
    """`call(command, **args)` on an agent API that has no robot."""
    app, _runtime = create_agent_app(port=0)
    with TestClient(app) as http:
        yield lambda cmd, **args: http.post("/agent/call", json={"command": cmd, "args": args}).json()


def sent(seen: Seen, fragment: str) -> list[str]:
    """The topics the robot received that contain `fragment`, whatever their prefix or case."""
    return [topic for topic, _msg in seen() if fragment.lower() in topic.lower()]


def missions(seen: Seen) -> list[int]:
    """The `mission_id` of every mission request the robot received."""
    return [int(msg.data.mission_id) for topic, msg in seen() if topic == MISSION_REQUEST]


def mission_and_sub_mode(seen: Seen) -> list[tuple[int, int]]:
    """The `(mission_id, sub_mode)` of every mission request the robot received."""
    return [(int(msg.data.mission_id), int(msg.data.sub_mode)) for topic, msg in seen() if topic == MISSION_REQUEST]


def test_req_refuses_the_factory_reset_without_force(robot: tuple[Call, Seen]) -> None:
    call, seen = robot
    r = call("req", topic="/cmd/system/factory_reset_req")
    assert r["ok"] is False
    assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, r
    assert "--force" in r["error"]["hint"]
    assert sent(seen, "factory_reset") == []

    r = call("req", topic="/cmd/system/factory_reset_req", force=True)
    assert r["ok"], r
    assert sent(seen, "factory_reset") == ["/cmd/system/factory_reset_req"]


@pytest.mark.parametrize("command", ["pub", "req"])
def test_every_destructive_topic_is_refused_without_force_and_sent_with_it(robot: tuple[Call, Seen], command: str) -> None:
    call, seen = robot
    for topic, word in DESTRUCTIVE.items():
        r = call(command, topic=topic)
        assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, (topic, r)
        assert word in r["error"]["hint"] and "--force" in r["error"]["hint"], (topic, r)
    assert [t for t, _ in seen() if t in DESTRUCTIVE] == []

    for topic in DESTRUCTIVE:
        r = call("pub", topic=topic, force=True)
        assert r["ok"] and r["result"]["topic"] == topic, (topic, r)
    assert sorted(t for t, _ in seen() if t in DESTRUCTIVE) == sorted(DESTRUCTIVE)


@pytest.mark.parametrize("command", ["pub", "req"])
def test_a_destructive_topic_is_recognised_with_a_prefix_or_without_its_slash(robot: tuple[Call, Seen], command: str) -> None:
    call, seen = robot
    for topic in (
        "app/cmd/system/factory_reset_req",
        "/app/cmd/system/factory_reset_req",
        "device/cmd/system/factory_reset_req",
        "/device/cmd/system/factory_reset_req",
        "cmd/system/factory_reset_req",
        "//cmd/system/factory_reset_req",
    ):
        r = call(command, topic=topic)
        assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, (topic, r)
    assert sent(seen, "factory_reset") == []


@pytest.mark.parametrize("command", ["pub", "req"])
def test_without_a_robot_a_destructive_topic_answers_not_connected(disconnected: Call, command: str) -> None:
    """Same order as `flip`: the link is checked first, so the answer is not "re-run with --force" and then NOT_CONNECTED."""
    for topic, fields in (("/cmd/system/factory_reset_req", {}), (MISSION_REQUEST, {"mission_id": 4})):
        r = disconnected(command, topic=topic, fields=fields)
        assert r["error"]["code"] == "NOT_CONNECTED", (topic, r)


def test_bad_fields_are_reported_before_the_refusal(robot: tuple[Call, Seen]) -> None:
    call, seen = robot
    for fields in ("{nope", '["not", "an", "object"]'):
        r = call("pub", topic="/cmd/system/factory_reset_req", fields=fields)
        assert r["error"]["code"] == "BAD_ARGUMENT", (fields, r)
    assert sent(seen, "factory_reset") == []


def test_a_raw_joystick_word_does_not_release_the_pause_of_an_emergency_stop(robot: tuple[Call, Seen]) -> None:
    """A change of bit 58 releases it, and a word sent by hand carries 0 there unless somebody thinks of it."""
    call, seen = robot
    assert call("estop")["result"]["is_paused"] is True
    for command in ("pub", "req"):
        r = call(command, topic="/cmd/rc/joystick", fields={"joystick": 0})
        assert r["ok"] is False and r["error"]["code"] == "CONFIRM_REQUIRED", (command, r)
    assert [msg.data.joystick >> 58 & 1 for topic, msg in seen() if topic == "/cmd/rc/joystick"].count(0) == 0
    assert call("state")["state"]["is_paused"] is True


def test_the_mission_request_needs_force_for_the_self_calibration_only(robot: tuple[Call, Seen]) -> None:
    call, seen = robot
    for command in ("pub", "req"):
        for fields in (
            {"mission_id": 4},
            {"version": 1, "mission_id": 4, "sub_mode": 0},
            '{"mission_id": 4}',  # the JSON text, as it comes from the command line
        ):
            r = call(command, topic=MISSION_REQUEST, fields=fields)
            assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, (command, fields, r)
            assert "self-calibration" in r["error"]["hint"], r
    assert missions(seen) == []

    for command, fields in (
        ("pub", {"mission_id": 1, "sub_mode": 0}),
        ("req", {"mission_id": 3, "sub_mode": 0}),
        ("pub", {}),
        ("req", '{"mission_id": 1}'),
    ):
        r = call(command, topic=MISSION_REQUEST, fields=fields)
        assert r["ok"], (command, fields, r)
    assert missions(seen) == [1, 3, 0, 1]

    r = call("req", topic=MISSION_REQUEST, fields={"mission_id": 4}, force=True)
    assert r["ok"] and r["result"]["response"]["data"]["current_mission_id"] == 4, r
    assert missions(seen) == [1, 3, 0, 1, 4]


@pytest.mark.parametrize("command", ["pub", "req"])
@pytest.mark.parametrize("sub_mode", [1, 2])
def test_the_pet_mission_with_sub_mode_1_or_2_needs_force_as_the_self_calibration_does(
    robot: tuple[Call, Seen], command: str, sub_mode: int
) -> None:
    """nebi's dock (1) and undock (2) are refused by the library, and a raw request does not go through it: the way that
    sends them to a robot with a base (https://github.com/mmaudet/nebi/issues/10) asks for --force too."""
    call, seen = robot
    for fields in (
        {"mission_id": 3, "sub_mode": sub_mode},
        {"version": 1, "mission_id": 3, "sub_mode": sub_mode},
        f'{{"mission_id": 3, "sub_mode": {sub_mode}}}',  # the JSON text, as it comes from the command line
    ):
        r = call(command, topic=MISSION_REQUEST, fields=fields)
        assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, (fields, r)
        assert "Pet mission with sub_mode 1 or 2" in r["error"]["hint"] and "--force" in r["error"]["hint"], r
    for topic in ("app/cmd/mission/request", "/app/cmd/mission/request", "cmd/mission/request", "//cmd/mission/request"):
        r = call(command, topic=topic, fields={"mission_id": 3, "sub_mode": sub_mode})  # the topic as the catalog reads it
        assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, (topic, r)
    assert mission_and_sub_mode(seen) == []

    r = call(command, topic=MISSION_REQUEST, fields={"version": 1, "mission_id": 3, "sub_mode": sub_mode}, force=True)
    assert r["ok"], r
    assert mission_and_sub_mode(seen) == [(3, sub_mode)]


def test_a_sub_mode_1_or_2_of_another_mission_and_the_other_pet_sub_modes_need_no_force(robot: tuple[Call, Seen]) -> None:
    call, seen = robot
    for command, fields in (
        ("pub", {"mission_id": 1, "sub_mode": 1}),
        ("req", {"mission_id": 2, "sub_mode": 2}),
        ("pub", {"mission_id": 3, "sub_mode": 0}),
        ("req", {"mission_id": 3, "sub_mode": 3}),
        ("pub", {"mission_id": 3}),
    ):
        r = call(command, topic=MISSION_REQUEST, fields=fields)
        assert r["ok"], (command, fields, r)
    assert mission_and_sub_mode(seen) == [(1, 1), (2, 2), (3, 0), (3, 3), (3, 0)]


def test_the_command_line_that_sends_the_undock_to_a_robot_asks_for_force(robot: tuple[Call, Seen]) -> None:
    """The line, as it is typed, for whoever checks a robot with a base (https://github.com/mmaudet/nebi/issues/10): `nebi req
    /cmd/mission/request '{"version": 1, "mission_id": 3, "sub_mode": 2}' --force`. The response topic is the default one."""
    call, seen = robot
    line = ["req", MISSION_REQUEST, '{"version": 1, "mission_id": 3, "sub_mode": 2}']

    without = ns_to_args(S.COMMANDS_BY_NAME["req"], build_parser().parse_args(line))
    r = call("req", **without)
    assert r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, r
    assert mission_and_sub_mode(seen) == []

    forced = ns_to_args(S.COMMANDS_BY_NAME["req"], build_parser().parse_args([*line, "--force"]))
    r = call("req", **forced)
    assert r["ok"], r
    assert (
        r["result"]["response"]["data"]["current_mission_id"] == 3 and r["result"]["response"]["data"]["current_sub_mode"] == 2
    ), r
    assert mission_and_sub_mode(seen) == [(3, 2)]


def test_mode_calibrate_needs_force_too(robot: tuple[Call, Seen], disconnected: Call) -> None:
    """The self-calibration asks for a confirmation through its own command as it does through a mission request."""
    call, seen = robot
    r = call("mode", mode="calibrate")
    assert r["ok"] is False and r["error"]["code"] == "CONFIRM_REQUIRED" and r["exit_code"] == S.EXIT_SAFETY, r
    assert "--force" in r["error"]["hint"], r
    assert missions(seen) == [] and sent(seen, "joystick") == []  # not even the sticks, which every mode centres first
    assert disconnected("mode", mode="calibrate")["error"]["code"] == "NOT_CONNECTED"

    assert call("mode", mode="manual")["ok"]  # the other modes ask for nothing
    r = call("mode", mode="calibrate", force=True)
    assert r["ok"] and r["result"]["mode"] == "calibrate", r
    assert missions(seen) == [1, 4]


def test_every_other_topic_works_as_before(robot: tuple[Call, Seen]) -> None:
    call, seen = robot
    r = call("pub", topic="/cmd/common/ping_req")
    assert r["ok"] and r["result"]["topic"] == "/cmd/common/ping_req", r
    assert "/cmd/common/ping_req" in sent(seen, "ping_req")
    # a name that says "reset" is not a destructive topic: this one only resets the video stream connection
    r = call("req", topic="/cmd/vt/reset_conn_req")
    assert r["ok"] and r["result"]["response"]["data"]["ret_code"] == 0, r
    assert call("pub", topic="/cmd/not/a_topic")["error"]["code"] == "UNKNOWN_TOPIC"
    assert call("pub", topic="/cmd/x", fields="{nope")["error"]["code"] == "BAD_ARGUMENT"
    # the catalog is case-sensitive: another case is no topic, so it stays UNKNOWN_TOPIC and nothing reaches the robot
    for command in ("pub", "req"):
        assert call(command, topic="/CMD/SYSTEM/FACTORY_RESET_REQ")["error"]["code"] == "UNKNOWN_TOPIC", command
    assert sent(seen, "factory_reset") == []


def test_topics_marks_the_destructive_ones(robot: tuple[Call, Seen]) -> None:
    call, _seen = robot
    r = call("topics")["result"]
    marked = {t["topic"]: t["needs_force"] for t in r["topics"] if "needs_force" in t}
    assert {*DESTRUCTIVE, MISSION_REQUEST} <= set(marked)
    assert set(marked) == set(DESTRUCTIVE_TOPICS)
    assert all(flag is True for flag in marked.values())
    assert r["count"] == len(r["topics"]) == len(CATALOG.topics)
    # a search keeps the mark, and a harmless topic has none
    assert [t["topic"] for t in call("topics", search="factory_reset")["result"]["topics"] if "needs_force" in t] == [
        "/cmd/system/factory_reset_req"
    ]
    assert "needs_force" not in call("topics", search="/cmd/vt/reset_conn_req")["result"]["topics"][0]


# What a topic's name says when it resets, (de)activates, calibrates or upgrades something, or changes the robot's network,
# cloud endpoint or keys.
TELLING = re.compile(r"reset|activat|calib|upgrade|endpoint|e2e|wifi_(connect|switch|provision)")
# Topics sendable by the app with such a name that still need no --force.
NOT_DESTRUCTIVE = {
    "/cmd/vt/reset_conn_req": "resets the video stream connection only (CameraDomain.reset_stream_connection)",
    "/cmd/security/device_activation_state_req": "asks for the activation state, changes nothing",
    "/cmd/nm/wifi_switch_to_station_result_req": "asks for the result of a switch, changes nothing",
    "/cmd/nm/wifi_provision_result_req": "asks for the result of a provisioning, changes nothing",
    "/cmd/common/accessory_activation_report_ack": "acknowledges a report that the robot sent",
}


def test_a_topic_with_a_telling_name_is_in_the_list() -> None:
    named = {t.path for t in CATALOG.topics.values() if t.app_sends and TELLING.search(t.path)}
    assert named, "the rule matches nothing: the catalog or the keywords changed"
    missing = named - set(DESTRUCTIVE_TOPICS) - set(NOT_DESTRUCTIVE)
    assert not missing, (
        f"add to DESTRUCTIVE_TOPICS (nebi_cli/system_ops.py), or to NOT_DESTRUCTIVE here with the reason: {sorted(missing)}"
    )
    assert set(NOT_DESTRUCTIVE) <= named
    sendable = {t.path for t in CATALOG.topics.values() if t.app_sends}
    assert set(DESTRUCTIVE_TOPICS) <= sendable, "DESTRUCTIVE_TOPICS names a topic the app cannot send"


NETWORK_WORDS = ("Wi-Fi", "MQTT endpoint", "end-to-end")  # how the texts name the topics of issue #42


def test_schema_and_guide_mention_force() -> None:
    for name in ("pub", "req"):
        cmd = S.schema_dict(name)["commands"][0]
        assert "force" in [a["name"] for a in cmd["args"]], name
        assert "--force" in cmd["notes"] and "CONFIRM_REQUIRED" in cmd["notes"], name
        assert all(word in cmd["notes"] for word in NETWORK_WORDS), name
    assert "needs_force" in S.schema_dict("topics")["commands"][0]["notes"]
    assert "force" in [a["name"] for a in S.schema_dict("mode")["commands"][0]["args"]]
    ns = build_parser().parse_args(["req", "/cmd/system/factory_reset_req", "--force"])
    assert ns_to_args(S.COMMANDS_BY_NAME["req"], ns)["force"] is True
    guide = resources.files("nebi_cli").joinpath("GUIDE.md").read_text(encoding="utf-8")
    hatch = guide.split("## Expert escape hatch")[1]
    assert "--force" in hatch and "CONFIRM_REQUIRED" in hatch and "needs_force: true" in hatch
    assert all(word in hatch for word in NETWORK_WORDS)
    assert "`mission_id` 3 and `sub_mode` 1 or 2" in " ".join(hatch.split())  # what `nebi dock` and `nebi undock` are refused for
    assert all("sub_mode 1 or 2" in S.schema_dict(name)["commands"][0]["notes"] for name in ("pub", "req"))
    assert "mission_id 3 with sub_mode 1 or 2" in S.schema_dict("topics")["commands"][0]["notes"]
    rule = guide.split("10. Only pass `--force`")[1].split("\n\n")[0]  # the safety rule on --force
    assert "destructive" in rule and "exactly that operation" in rule and "self-calibration" in rule
