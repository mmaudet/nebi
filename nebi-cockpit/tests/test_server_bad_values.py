"""A number that nebi cannot send is a 422 that names its field, and nothing is sent to the robot (it used to be a 500).

The ranges below are nebi's own: one of its enums, or an unsigned field of its messages. A value on the edge of a range still goes
through, and the ranges are not narrowed to what the catalogs list: what a robot accepts was not checked.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from nebi_cockpit.app import create_app

UINT32_MAX = 2**32 - 1
UINT64_MAX = 2**64 - 1

# route, the other fields of its body, the field, its first and its last good value, and the call that the route makes
RANGES = [
    pytest.param("/api/motion/speed_gear", {}, "gear", 1, 3, "motion.set_speed_gear", id="speed-gear"),
    pytest.param("/api/motion/flip", {"confirm": True}, "direction", 1, 4, "motion.flip", id="flip"),
    pytest.param("/api/audio/mic/select", {}, "kind", 0, 2, "audio.select_mic_source", id="mic-kind"),
    pytest.param("/api/audio/sound_effect", {}, "value", 0, UINT32_MAX, "audio.play_sound_effect", id="sound-effect"),
    pytest.param(
        "/api/system/hms/inject_sim_fault", {}, "instance", 0, UINT32_MAX, "simulator.inject_hms_fault", id="hms-instance"
    ),
    # the other numbers that answered 500 when -1 and 2**32 were sent to every route
    pytest.param("/api/motion/mission", {}, "mission_id", 0, UINT32_MAX, "motion.set_mission", id="mission"),
    pytest.param("/api/motion/mission", {"mission_id": 3}, "sub_mode", 0, UINT32_MAX, "motion.set_mission", id="sub-mode"),
    pytest.param("/api/tracking/target_type", {}, "value", 0, UINT32_MAX, "tracking.switch_target_type", id="target-type"),
    pytest.param("/api/games/start", {}, "game_type", 0, UINT32_MAX, "games.start_game", id="game"),
    pytest.param("/api/camera/eis", {}, "level", 0, UINT32_MAX, "camera.set_eis", id="eis-level"),
    pytest.param("/api/camera/profile", {}, "profile_id", 0, UINT32_MAX, "camera.set_profile", id="camera-profile"),
    pytest.param("/api/camera/pro_exposure", {}, "shutter_ns", 0, UINT64_MAX, "camera.set_pro_exposure", id="shutter"),
    pytest.param("/api/camera/pro_exposure", {}, "iso", 0, UINT32_MAX, "camera.set_pro_exposure", id="iso"),
    pytest.param("/api/camera/pro_exposure", {}, "wb_kelvin", 0, UINT32_MAX, "camera.set_pro_exposure", id="white-balance"),
    pytest.param("/api/camera/stream", {}, "bitrate_kbps", 0, UINT32_MAX, "camera.set_stream_bitrate", id="bitrate"),
    pytest.param("/api/camera/stream", {}, "fps", 0, UINT32_MAX, "camera.set_stream_fps", id="fps"),
    pytest.param(
        "/api/audio/play_file",
        {"audio_path": "/md/etc/a.wav"},
        "play_action",
        0,
        UINT32_MAX,
        "audio.play_audio_file",
        id="play-action",
    ),
    pytest.param("/api/system/uwb/vibrate", {}, "slot", 0, UINT32_MAX, "system.vibrate_remote", id="uwb-slot"),
    pytest.param("/api/system/uwb/vibrate", {}, "level", 0, UINT32_MAX, "system.vibrate_remote", id="uwb-level"),
    pytest.param(
        "/api/system/wifi/connect",
        {"ssid": "x", "password": "12345678"},
        "security",
        0,
        UINT32_MAX,
        "system.connect_wifi",
        id="wifi-security",
    ),
]
CALLS = sorted({param.values[5] for param in RANGES} | {"system.clear_hms_fault"})
# What a value on the edge of its range gets when nebi-lib refuses it, and not the range: Soft (1) and Sport (3), the two edges
# of the gear, answer 501 (https://github.com/mmaudet/nebi/issues/122). The call is still made, so the edge is not a 422.
REFUSED_EDGES = {"/api/motion/speed_gear": 501}

# a bad value that is not a number out of range: route, body, the field that the 422 names, the call
BAD_TEXT = [
    pytest.param("/api/system/hms/clear", {"code": "not a number"}, "code", "system.clear_hms_fault", id="clear-not-a-number"),
    pytest.param("/api/system/hms/clear", {"code": ""}, "code", "system.clear_hms_fault", id="clear-empty"),
    pytest.param("/api/system/hms/clear", {"code": "0x"}, "code", "system.clear_hms_fault", id="clear-prefix-only"),
    pytest.param("/api/system/hms/clear", {"code": "-1"}, "code", "system.clear_hms_fault", id="clear-negative"),
    pytest.param("/api/system/hms/clear", {"code": "0x100000000"}, "code", "system.clear_hms_fault", id="clear-33-bits"),
    pytest.param("/api/system/hms/inject_sim_fault", {"code": "-1"}, "code", "simulator.inject_hms_fault", id="inject-negative"),
    pytest.param(
        "/api/system/hms/inject_sim_fault", {"code": "0x100000000"}, "code", "simulator.inject_hms_fault", id="inject-33-bits"
    ),
    pytest.param(
        "/api/system/hms/inject_sim_fault",
        {"code": "not a number"},
        "code",
        "simulator.inject_hms_fault",
        id="inject-not-a-number",
    ),
    pytest.param(
        "/api/system/hms/inject_sim_fault", {"code": "0xF00G0012"}, "code", "simulator.inject_hms_fault", id="inject-bad-digit"
    ),
    pytest.param(
        "/api/audio/mic/select", {"kind": 2, "mac": "not an address"}, "mac", "audio.select_mic_source", id="mic-not-an-address"
    ),
    pytest.param("/api/audio/mic/select", {"kind": 2, "mac": ":"}, "mac", "audio.select_mic_source", id="mic-only-a-separator"),
    pytest.param("/api/audio/mic/select", {"kind": 2, "mac": "   "}, "mac", "audio.select_mic_source", id="mic-blank"),
    pytest.param(
        "/api/audio/mic/select", {"kind": 2, "mac": "AA BB CCDDEE"}, "mac", "audio.select_mic_source", id="mic-spaces-inside"
    ),
    pytest.param(
        "/api/audio/mic/select", {"kind": 2, "mac": "AA:BB:CC:DD:EE"}, "mac", "audio.select_mic_source", id="mic-five-bytes"
    ),
    pytest.param(
        "/api/audio/mic/select",
        {"kind": 2, "mac": "AA:BB:CC:DD:EE:FF:00"},
        "mac",
        "audio.select_mic_source",
        id="mic-seven-bytes",
    ),
    pytest.param(
        "/api/audio/mic/select", {"kind": 2, "mac": "AA:BB:CC:DD:EE:GG"}, "mac", "audio.select_mic_source", id="mic-bad-digit"
    ),
]

ACCEPTED_CODES = ["0x01010001", "0xF0010012", "F0010012", "0xf0010012", "0x0", "0xFFFFFFFF"]
# with or without separators, in either case
ACCEPTED_MACS = ["AA:BB:CC:DD:EE:FF", "aa-bb-cc-dd-ee-ff", "AABBCCDDEEFF", "aabbccddeeff", " AA:BB:CC:DD:EE:FF "]


@pytest.fixture(scope="module")
def sim():
    """A client of the cockpit on the simulator, whose calls to the library are listed in `calls`. One simulator serves the whole
    module, so a test never relies on what an earlier one left in it."""
    app = create_app(start_simulator=True)
    with TestClient(app, raise_server_exceptions=False) as client:
        manager = app.state.manager
        calls: list[str] = []
        for target in CALLS:
            domain, _, name = target.partition(".")
            owner = manager.simulator if domain == "simulator" else getattr(manager.client, domain)

            def spy(*args, _target=target, _real=getattr(owner, name), **kwargs):
                calls.append(_target)
                return _real(*args, **kwargs)

            setattr(owner, name, spy)
        client.calls = calls
        yield client


@pytest.fixture(autouse=True)
def nothing_was_called_yet(sim):
    sim.calls.clear()


def assert_names_its_field(r, field: str) -> None:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert [entry["loc"] for entry in detail] == [["body", field]]
    assert detail[0]["msg"]  # says what is wrong


@pytest.mark.parametrize(("path", "others", "field", "first", "last", "call"), RANGES)
@pytest.mark.parametrize("side", ["below", "above"])
def test_a_number_outside_its_range_is_a_422_that_names_its_field(sim, path, others, field, first, last, call, side) -> None:
    value = first - 1 if side == "below" else last + 1

    r = sim.post(path, json={**others, field: value})

    assert_names_its_field(r, field)
    assert sim.calls == []  # the robot was not even asked


@pytest.mark.parametrize(("path", "others", "field", "first", "last", "call"), RANGES)
@pytest.mark.parametrize("edge", ["first", "last"])
def test_a_number_on_the_edge_of_its_range_still_goes_through(sim, path, others, field, first, last, call, edge) -> None:
    r = sim.post(path, json={**others, field: first if edge == "first" else last})

    assert r.status_code == REFUSED_EDGES.get(path, 200), r.text
    assert call in sim.calls


@pytest.mark.parametrize("field", ["category", "parameter_id"])
@pytest.mark.parametrize("value", [-1, UINT32_MAX + 1])
def test_a_number_outside_its_range_in_the_query_is_a_422_as_well(sim, field, value) -> None:
    r = sim.get("/api/audio/parameter", params={"category": 0, "parameter_id": 0, field: value})

    assert r.status_code == 422, r.text
    assert [entry["loc"] for entry in r.json()["detail"]] == [["query", field]]


@pytest.mark.parametrize("value", [1e39, -1e39])
def test_a_number_that_would_reach_the_robot_as_infinity_is_a_422(sim, value) -> None:
    r = sim.post("/api/camera/pro_exposure", json={"ev_compensation": value})

    assert_names_its_field(r, "ev_compensation")
    assert sim.calls == []


@pytest.mark.parametrize(("path", "body", "field", "call"), BAD_TEXT)
def test_a_code_or_an_address_that_cannot_be_read_is_a_422_that_names_its_field(sim, path, body, field, call) -> None:
    r = sim.post(path, json=body)

    assert_names_its_field(r, field)
    assert sim.calls == []


def test_the_text_of_a_bad_code_says_what_a_code_looks_like(sim) -> None:
    r = sim.post("/api/system/hms/clear", json={"code": "not a number"})

    assert "hexadecimal" in r.json()["detail"][0]["msg"]


@pytest.mark.parametrize("code", ACCEPTED_CODES)
def test_a_fault_code_in_hexadecimal_is_read_with_or_without_0x(sim, code) -> None:
    assert sim.post("/api/system/hms/inject_sim_fault", json={"code": code}).status_code == 200

    cleared = sim.post("/api/system/hms/clear", json={"code": code})

    assert cleared.status_code in (200, 409)  # acknowledged, or not pending yet: the code was read either way


def test_the_instance_of_a_fault_to_clear_is_only_looked_up_so_it_is_not_limited(sim) -> None:
    r = sim.post("/api/system/hms/clear", json={"code": "0x01010001", "instance": -1})

    assert r.status_code in (200, 409)  # acknowledged, or nothing pending for it: the number was looked up, not refused


@pytest.mark.parametrize("mac", ACCEPTED_MACS)
def test_a_bluetooth_address_goes_through_however_it_is_written(sim, mac) -> None:
    assert sim.post("/api/audio/mic/select", json={"kind": 2, "mac": mac}).status_code == 200


def test_the_robot_gets_the_address_that_was_asked_for(sim) -> None:
    simulator = sim.app.state.manager.simulator

    assert sim.post("/api/audio/mic/select", json={"kind": 2, "mac": "aa-bb-cc-dd-ee-ff"}).status_code == 200

    assert (simulator.active_mic_kind, simulator.active_mic_mac) == (2, "AA:BB:CC:DD:EE:FF")


@pytest.mark.parametrize("kind", [0, 1])
def test_only_kind_2_reads_the_address(sim, kind) -> None:
    r = sim.post("/api/audio/mic/select", json={"kind": kind, "mac": "not an address"})

    assert r.status_code == 200, r.text
