"""Which severity a fault shows, and the severities that the simulator sends.

The rule is in `hms_alert` (`nebi.telemetry`), and `docs/protocol/health-codes.md` has it with its sources. These tests build
events and snapshots by hand and read the alerts and the log of events, and they read what the simulator sends. What an LZ100
sends was not recorded (https://github.com/mmaudet/nebi/issues/115). The table's word of each code is written out as a literal.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

import pytest

from nebi import CATALOG, AsyncNebiClient
from nebi.catalog.faults import FAULTS, Severity, fault_summary
from nebi.simulator import MockNebiRobot
from nebi.telemetry import apply_topic_message, hms_alert
from nebi.types import RobotTelemetrySnapshot

EVENT = "/status/hms/event_broadcast"
SNAPSHOT = "/status/hms/active_snapshot"

RAISED = 1
CLEARED = 2
UPDATED = 3

# What nebi's table says of each code: its severity, then its way out (`recovery_kind`).
GIMBAL_HOME = 0xF0031001  # Fatal, confirm
TIPPED_OVER = 0xF0030401  # Info, info
STORAGE_LOW = 0xF0010001  # Warning, info
OBSTACLE_AVOIDANCE = 0xF0080003  # Error, auto
UNKNOWN_CODE = 0xF0FF0001  # not in the table, and neither is its subsystem: "Warning", no way out
UNKNOWN_IN_LOCOMOTION = 0xF0039999  # not in the table, in a subsystem that it knows: "Warning", no way out


async def wait_until(predicate: Callable[[], object], timeout: float = 3.0, interval: float = 0.02) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


def fault_event(code: int, *, severity: int | None = None, kind: int = RAISED, instance: int = 0) -> Any:
    """The `data` of a hand-built fault event, with the code split as the reference gives it: the module id, and the low 16 bits.
    A `severity` of None leaves the field out of the message, which an `optional` field shows."""
    message = CATALOG.get_proto_class(EVENT)()
    message.data.module_id = code >> 16
    message.data.fault_code = code & 0xFFFF
    message.data.instance_id = instance
    message.data.kind = kind
    if severity is not None:
        message.data.severity = severity
    return message.data


def fault_snapshot(codes: Sequence[int], severities: Sequence[int]) -> Any:
    """The `data` of a hand-built HMS snapshot that is ready and succeeded, with one instance 0 for each code."""
    message = CATALOG.get_proto_class(SNAPSHOT)()
    message.data.count = len(codes)
    message.data.fault_codes.extend(codes)
    message.data.instance_ids.extend([0] * len(codes))
    message.data.severities.extend(severities)
    message.data.recovery_state = 2
    message.data.ret_code = 0
    return message.data


def shown(telemetry: RobotTelemetrySnapshot) -> list[tuple[str, str, str]]:
    """(code, severity, table_severity) of each active fault, in the order of `hms_alerts`."""
    return [(alert.code, alert.severity, alert.table_severity) for alert in telemetry.hms_alerts]


# --- the numbers and the words ----------------------------------------------------------------------------------------


def test_the_severities_have_the_numbers_of_the_reference_and_the_words_that_nebi_shows() -> None:
    assert [(severity.value, severity.word) for severity in Severity] == [(0, "Info"), (1, "Warning"), (2, "Error"), (3, "Fatal")]


def test_the_fault_table_uses_the_four_words_and_each_of_them_names_a_severity() -> None:
    """The simulator turns the word that the table gives a fault into a number, so every word of the table has to name one."""
    assert {spec.severity for spec in FAULTS.values()} == {"Info", "Warning", "Error", "Fatal"}
    for code, spec in FAULTS.items():
        assert Severity.from_word(spec.severity).word == spec.severity, hex(code)


def test_the_word_that_the_table_gives_a_code_it_does_not_know_names_a_severity() -> None:
    assert fault_summary(UNKNOWN_CODE, 0)[0] == "Warning"
    assert Severity.from_word("Warning") is Severity.WARNING
    with pytest.raises(KeyError):
        Severity.from_word("Critical")


@pytest.mark.parametrize(
    ("number", "severity"),
    [
        (0, Severity.INFO),
        (1, Severity.WARNING),
        (2, Severity.ERROR),
        (3, Severity.FATAL),
        (4, None),
        (255, None),
        (-1, None),
        (None, None),
    ],
)
def test_a_number_from_the_robot_names_a_severity_only_from_0_to_3(number: int | None, severity: Severity | None) -> None:
    assert Severity.from_robot(number) is severity


# --- an event ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "number", "robot_word", "table_word"),
    [
        (GIMBAL_HOME, 0, "Info", "Fatal"),  # a code that the table calls Fatal, with the number of info
        (UNKNOWN_CODE, 3, "Fatal", "Warning"),  # a code that the table does not know, with the number of fatal
        (GIMBAL_HOME, 1, "Warning", "Fatal"),
        (GIMBAL_HOME, 2, "Error", "Fatal"),
        (GIMBAL_HOME, 3, "Fatal", "Fatal"),
        (TIPPED_OVER, 3, "Fatal", "Info"),
        (OBSTACLE_AVOIDANCE, 2, "Error", "Error"),
    ],
)
def test_an_event_that_sets_severity_shows_the_robots_word_and_keeps_the_tables_beside_it(
    code: int, number: int, robot_word: str, table_word: str
) -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(code, severity=number))
    [alert] = telemetry.hms_alerts
    assert (alert.severity, alert.table_severity) == (robot_word, table_word)
    [entry] = telemetry.hms_events
    assert (entry["severity"], entry["table_severity"]) == (robot_word, table_word)


@pytest.mark.parametrize(
    ("code", "table_word"),
    [
        (GIMBAL_HOME, "Fatal"),
        (TIPPED_OVER, "Info"),
        (STORAGE_LOW, "Warning"),
        (UNKNOWN_CODE, "Warning"),
        (UNKNOWN_IN_LOCOMOTION, "Warning"),
    ],
)
def test_an_event_without_severity_shows_the_tables_word_in_both_fields(code: int, table_word: str) -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(code))
    [alert] = telemetry.hms_alerts
    assert (alert.severity, alert.table_severity) == (table_word, table_word)
    [entry] = telemetry.hms_events
    assert (entry["severity"], entry["table_severity"]) == (table_word, table_word)


@pytest.mark.parametrize("number", [4, 255, 2**32 - 1])
def test_an_event_with_a_number_above_3_shows_the_tables_word_in_both_fields(number: int) -> None:
    """Not read as fatal, which would be the word of the highest number: the table calls this code Info."""
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(TIPPED_OVER, severity=number))
    assert shown(telemetry) == [("0xF0030401", "Info", "Info")]
    [entry] = telemetry.hms_events
    assert (entry["severity"], entry["table_severity"]) == ("Info", "Info")


def test_a_severity_of_0_that_the_event_sets_is_info_and_one_that_it_leaves_out_is_not() -> None:
    """The field is `optional`, so a 0 that the message sets and a field that it leaves out do not read alike."""
    with_zero = RobotTelemetrySnapshot()
    apply_topic_message(with_zero, EVENT, fault_event(GIMBAL_HOME, severity=0))
    without = RobotTelemetrySnapshot()
    apply_topic_message(without, EVENT, fault_event(GIMBAL_HOME))
    assert shown(with_zero) == [("0xF0031001", "Info", "Fatal")]
    assert shown(without) == [("0xF0031001", "Fatal", "Fatal")]


def test_a_cleared_event_removes_the_fault_and_each_entry_of_the_log_carries_both_words() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(GIMBAL_HOME, severity=0))
    apply_topic_message(telemetry, EVENT, fault_event(GIMBAL_HOME, severity=0, kind=CLEARED))
    assert telemetry.hms_alerts == []
    assert [(e["action"], e["severity"], e["table_severity"]) for e in telemetry.hms_events] == [
        ("raised", "Info", "Fatal"),
        ("cleared", "Info", "Fatal"),
    ]


def test_an_updated_event_changes_the_word_of_the_fault_that_it_names() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(STORAGE_LOW, severity=1))
    assert shown(telemetry) == [("0xF0010001", "Warning", "Warning")]
    apply_topic_message(telemetry, EVENT, fault_event(STORAGE_LOW, severity=3, kind=UPDATED))
    assert shown(telemetry) == [("0xF0010001", "Fatal", "Warning")]


# --- an HMS snapshot --------------------------------------------------------------------------------------------------


def test_a_snapshot_shows_the_robots_word_of_each_fault_at_its_index_and_keeps_the_tables_beside_it() -> None:
    telemetry = RobotTelemetrySnapshot()
    codes = (GIMBAL_HOME, UNKNOWN_CODE, TIPPED_OVER, OBSTACLE_AVOIDANCE)
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot(codes, (0, 3, 2, 1)))
    assert shown(telemetry) == [
        ("0xF0031001", "Info", "Fatal"),
        ("0xF0FF0001", "Fatal", "Warning"),
        ("0xF0030401", "Error", "Info"),
        ("0xF0080003", "Warning", "Error"),
    ]


def test_a_snapshot_whose_severities_is_shorter_than_its_codes_shows_the_tables_word_for_the_faults_without_a_number() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((GIMBAL_HOME, TIPPED_OVER, UNKNOWN_CODE), (0, 3)))
    assert shown(telemetry) == [
        ("0xF0031001", "Info", "Fatal"),
        ("0xF0030401", "Fatal", "Info"),
        ("0xF0FF0001", "Warning", "Warning"),
    ]


def test_a_snapshot_without_severities_shows_the_tables_word_of_every_fault() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((GIMBAL_HOME, TIPPED_OVER, UNKNOWN_CODE), ()))
    assert shown(telemetry) == [
        ("0xF0031001", "Fatal", "Fatal"),
        ("0xF0030401", "Info", "Info"),
        ("0xF0FF0001", "Warning", "Warning"),
    ]


def test_a_snapshot_with_a_number_above_3_shows_the_tables_word_for_that_fault_only() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((GIMBAL_HOME, TIPPED_OVER, UNKNOWN_CODE), (0, 4, 3)))
    assert shown(telemetry) == [
        ("0xF0031001", "Info", "Fatal"),
        ("0xF0030401", "Info", "Info"),
        ("0xF0FF0001", "Fatal", "Warning"),
    ]


def test_a_snapshot_with_more_severities_than_codes_ignores_the_extra_numbers() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((GIMBAL_HOME,), (2, 3, 1)))
    assert shown(telemetry) == [("0xF0031001", "Error", "Fatal")]


def test_a_snapshot_with_fewer_instances_and_modules_than_codes_reads_the_missing_ones_as_0() -> None:
    """The lists of instances and of modules were read so before the severities, and read through the same helper now."""
    telemetry = RobotTelemetrySnapshot()
    message = CATALOG.get_proto_class(SNAPSHOT)()
    message.data.count = 2
    message.data.fault_codes.extend([0x1001, 0x0001])
    message.data.module_ids.extend([0xF003])
    message.data.instance_ids.extend([7])
    message.data.recovery_state = 2
    message.data.ret_code = 0
    apply_topic_message(telemetry, SNAPSHOT, message.data)
    assert [(alert.code, alert.instance, alert.module_id) for alert in telemetry.hms_alerts] == [
        ("0xF0031001", 7, 0xF003),
        ("0x00000001", 0, 0),
    ]


def test_a_snapshot_gives_each_fault_the_word_of_its_own_entry_whatever_an_earlier_event_said() -> None:
    """The snapshot replaces the active faults, so a fault that it lists without a number shows the table's word, and not the
    one that an event of the same fault carried."""
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, EVENT, fault_event(TIPPED_OVER, severity=3))
    assert shown(telemetry) == [("0xF0030401", "Fatal", "Info")]
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((TIPPED_OVER,), (1,)))
    assert shown(telemetry) == [("0xF0030401", "Warning", "Info")]
    apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((TIPPED_OVER,), ()))
    assert shown(telemetry) == [("0xF0030401", "Info", "Info")]


# --- what the robot's number does not change --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "number", "recovery_kind"),
    [
        (GIMBAL_HOME, 0, "confirm"),
        (TIPPED_OVER, 3, "info"),
        (OBSTACLE_AVOIDANCE, 3, "auto"),
        (UNKNOWN_CODE, 3, ""),
    ],
)
@pytest.mark.parametrize("through", ["an event", "a snapshot"])
def test_the_way_out_still_comes_from_the_table_whatever_number_the_robot_sends(
    through: str, code: int, number: int, recovery_kind: str
) -> None:
    telemetry = RobotTelemetrySnapshot()
    if through == "an event":
        apply_topic_message(telemetry, EVENT, fault_event(code, severity=number))
    else:
        apply_topic_message(telemetry, SNAPSHOT, fault_snapshot((code,), (number,)))
    [alert] = telemetry.hms_alerts
    assert alert.recovery_kind == recovery_kind
    assert bool(alert.recovery_hint) == bool(recovery_kind)  # the hint reads the way out, and an unknown code has none


@pytest.mark.parametrize(
    ("code", "number", "robot_word", "table_word"),
    [
        (GIMBAL_HOME, 0, "Info", "Fatal"),
        (GIMBAL_HOME, 1, "Warning", "Fatal"),
        (GIMBAL_HOME, 2, "Error", "Fatal"),
        (TIPPED_OVER, 3, "Fatal", "Info"),
        (TIPPED_OVER, None, "Info", "Info"),
        (TIPPED_OVER, -1, "Info", "Info"),
        (TIPPED_OVER, 4, "Info", "Info"),
        (UNKNOWN_CODE, None, "Warning", "Warning"),
    ],
)
def test_hms_alert_takes_the_robots_severity_when_there_is_one_from_0_to_3(
    code: int, number: int | None, robot_word: str, table_word: str
) -> None:
    alert = hms_alert(code, 0, robot_severity=number)
    assert (alert.severity, alert.table_severity) == (robot_word, table_word)


# --- the simulator ----------------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_simulator_sends_the_tables_severity_as_a_number_so_that_a_simulated_fault_reads_as_the_table_says() -> None:
    # The severity of each code in nebi's table as the number that the robot sends (0 info, 1 warning, 2 error, 3 fatal), in the
    # order in which the faults are injected.
    sent = [(TIPPED_OVER, 0), (STORAGE_LOW, 1), (OBSTACLE_AVOIDANCE, 2), (GIMBAL_HOME, 3), (UNKNOWN_CODE, 1)]
    read = [
        ("0xF0030401", "Info", "Info"),
        ("0xF0010001", "Warning", "Warning"),
        ("0xF0080003", "Error", "Error"),
        ("0xF0031001", "Fatal", "Fatal"),
        ("0xF0FF0001", "Warning", "Warning"),
    ]
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            events: list[tuple[int, bool, int]] = []  # (code, whether severity is set, severity) of each event that arrives
            snapshots: list[list[tuple[int, int]]] = []  # (code, severity) of each fault of each snapshot that arrives
            robot.bus.subscribe_topic(
                EVENT,
                lambda _topic, msg, _seq: events.append((msg.data.fault_code, msg.data.HasField("severity"), msg.data.severity)),
            )
            robot.bus.subscribe_topic(
                SNAPSHOT,
                lambda _topic, msg, _seq: snapshots.append(list(zip(msg.data.fault_codes, msg.data.severities, strict=True))),
            )
            for code, _number in sent:
                sim.inject_hms_fault(f"0x{code:08X}", 0)
            assert await wait_until(lambda: len(robot.telemetry.hms_alerts) == len(sent))

            assert events == [(code, True, number) for code, number in sent]  # the 0 of info is sent as a field that is set
            assert shown(robot.telemetry) == read

            await robot.system.query_active_faults()

            assert snapshots[-1] == sent
            assert all(pair in sent for snapshot in snapshots for pair in snapshot)  # the snapshots of the refreshes too
            assert shown(robot.telemetry) == read
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_an_event_that_the_robot_sends_is_read_through_the_bus_with_a_zero_severity_and_with_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    # The robot does not answer the query, so that the events stand alone.
    monkeypatch.setattr(sim, "publish_hms_snapshot", lambda **_kw: None)
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            sim.bus.publish(EVENT, offset=1, module_id=0xF003, fault_code=0x1001, instance_id=0, kind=RAISED, severity=0)
            sim.bus.publish(EVENT, offset=2, module_id=0xF0FF, fault_code=0x0001, instance_id=0, kind=RAISED)
            assert await wait_until(lambda: len(robot.telemetry.hms_alerts) == 2)

            assert shown(robot.telemetry) == [("0xF0031001", "Info", "Fatal"), ("0xF0FF0001", "Warning", "Warning")]
    finally:
        await sim.stop()


@pytest.mark.asyncio
async def test_a_snapshot_that_the_robot_sends_is_read_through_the_bus_with_fewer_numbers_than_codes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()

    def answer(seq_num: int | None = None, request_id: int = 0) -> None:  # the robot, as of the first query
        sim.bus.publish(
            SNAPSHOT,
            seq_num=seq_num,
            request_id=request_id,
            count=3,
            module_ids=[0xF003, 0xF003, 0xF0FF],
            fault_codes=[GIMBAL_HOME, TIPPED_OVER, UNKNOWN_CODE],
            instance_ids=[0, 0, 0],
            severities=[0, 3],
            recovery_state=2,
            ret_code=0,
        )

    monkeypatch.setattr(sim, "publish_hms_snapshot", answer)
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            await robot.system.query_active_faults()

            assert shown(robot.telemetry) == [
                ("0xF0031001", "Info", "Fatal"),
                ("0xF0030401", "Fatal", "Info"),
                ("0xF0FF0001", "Warning", "Warning"),
            ]
    finally:
        await sim.stop()
