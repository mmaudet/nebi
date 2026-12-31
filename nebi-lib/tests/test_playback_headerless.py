"""The robot drops /data/audio/playback_data frames that carry `header` (verified on the robot 2026-11-17).

The other topics of `HEADERLESS_TOPICS` are tested here too, on the bytes that a fake session receives."""

import pytest

from nebi.catalog.registry import CATALOG
from nebi.domains.motion import MotionController
from nebi.domains.system import SystemController
from nebi.exceptions import NebiRpcTimeoutError
from nebi.intercom import PLAYBACK_TOPIC, build_playback_fields
from nebi.transport.zenoh_ucp import ZenohTopicBus


class _FakeSession:
    def __init__(self) -> None:
        self.puts: list[tuple[str, bytes]] = []

    def put(self, key, payload, **_kw) -> None:
        self.puts.append((str(key), bytes(payload)))


def _bus() -> ZenohTopicBus:
    bus = ZenohTopicBus(role="app")
    bus._session = _FakeSession()
    bus.md_ts_required = False
    return bus


def test_playback_frames_have_no_header_but_explicit_encoding_type():
    bus = _bus()
    bus.publish(PLAYBACK_TOPIC, **build_playback_fields(b"\x78" * 40, 0))
    key, raw = bus._session.puts[-1]
    assert key.endswith("/data/audio/playback_data")
    msg = CATALOG.get_proto_class(PLAYBACK_TOPIC)()
    msg.ParseFromString(raw)
    assert not msg.HasField("header")
    assert msg.data.HasField("encoding_type") and msg.data.encoding_type == 0
    assert msg.data.data_size == len(msg.data.data) == 40


def test_other_topics_keep_header_seq():
    bus = _bus()
    bus.publish("/cmd/audio/op_req", operation_type=0)
    _, raw = bus._session.puts[-1]
    msg = CATALOG.get_proto_class("/cmd/audio/op_req")()
    msg.ParseFromString(raw)
    assert msg.header.seq_num > 0


def test_led_and_hms_action_response_are_headerless():
    """The robot's codecs for these inbound topics reject a header (not yet confirmed on hardware)."""
    bus = _bus()
    bus.publish("/cmd/led/ctrl_oneway", seq=1, timestamp_us=1, rgbw_data=[0] * 14)
    bus.publish("/cmd/hms/action_response", command_id=5, action_id=1, result_code=0, dispatcher_instance_id=7,
                delivery_store_id=bytes(16))
    for (key, raw), topic in zip(bus._session.puts[-2:], ("/cmd/led/ctrl_oneway", "/cmd/hms/action_response")):
        assert key.endswith(topic)
        msg = CATALOG.get_proto_class(topic)()
        msg.ParseFromString(raw)
        assert not msg.HasField("header")


@pytest.mark.asyncio
async def test_the_hms_query_goes_without_a_header():
    """In Mondo's reference this query is a one-way message, and such a message carries no `header` at all
    (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`). Not checked on an LZ100:
    https://github.com/mmaudet/nebi/issues/113."""
    bus = _bus()
    system = SystemController(bus, config_http=None, ota_http=None)  # the query needs neither HTTP client
    with pytest.raises(NebiRpcTimeoutError):  # a fake session never answers
        await system.query_active_faults(timeout=0.05)
    key, raw = bus._session.puts[-1]
    assert key == "app/status/hms/query_active"
    assert raw[0] == 0x12  # the tag of `data`, where a `header` would put the tag 0x0A first
    msg = CATALOG.get_proto_class("/status/hms/query_active")()
    msg.ParseFromString(raw)
    assert not msg.HasField("header")
    assert (msg.data.filter_kind, msg.data.module_id) == (0, 0)
    assert msg.data.request_id > 0


@pytest.mark.asyncio
async def test_the_joystick_calibration_request_goes_without_a_header():
    """In Mondo's reference the calibration request is a one-way message, and such a message carries no `header` at all
    (https://github.com/Mondo-Robotics/Beni-SDK, `protocol-reference.en.md`). Not checked on an LZ100:
    https://github.com/mmaudet/nebi/issues/113."""
    bus = _bus()
    await MotionController(bus).calibrate_joystick(action=2, receiver_type=7, receiver_index=0x11)
    key, raw = bus._session.puts[-1]
    assert key == "app/cmd/rc/joystick_calib_req"
    # `data` alone: action 2, receiver_type 7, receiver_index 0x11, with no `header` before it
    assert raw == bytes.fromhex("12 06 08 02 10 07 18 11")


def test_a_request_of_the_same_family_as_the_calibration_still_carries_its_sequence_number():
    """The two topics are listed one by one: a paired request of the same family keeps the number that pairs it with its
    answer."""
    bus = _bus()
    bus.publish("/cmd/rc/vibration_get_req", receiver_type=7, receiver_index=1)
    key, raw = bus._session.puts[-1]
    assert key == "app/cmd/rc/vibration_get_req"
    msg = CATALOG.get_proto_class("/cmd/rc/vibration_get_req")()
    msg.ParseFromString(raw)
    assert msg.header.seq_num == 1  # the first number of a new bus
