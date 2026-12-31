"""An entry that the robot reports as lost (`target_state` 2) is stored with its state, and neither offered nor accepted.

See https://github.com/mmaudet/nebi/issues/114. Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK,
`protocol-reference.en.md`) gives `target_state` 0 for an ordinary candidate, 1 for the target that the user selected and 2 for
that target lost, and answers the selection of a target that is unavailable or lost with `result` 2. What state the entry of a
person who left the image carries, which stayed about 4 s with a frozen box (https://github.com/mmaudet/nebi/issues/10), was
not recorded. The messages here are hand-built, and nothing is sent to a robot.
"""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any

import pytest

from nebi.catalog.registry import CATALOG
from nebi.domains.tracking import TrackingController
from nebi.exceptions import NebiError
from nebi.telemetry import apply_topic_message
from nebi.types import DetectedTarget, RobotTelemetrySnapshot

TARGET_DATA = "/data/tracking/target_data"


def target_data(*entries: dict[str, float]) -> Any:
    """The `data` of a target list whose entries carry only the fields given (an entry without `target_state` leaves it out)."""
    cls = CATALOG.get_proto_class(TARGET_DATA)
    assert cls is not None
    message = cls()
    message.data.target_count = len(entries)
    for entry in entries:
        item = message.data.targets.add()
        for name, value in entry.items():
            setattr(item, name, value)
    return message.data


def entry(target_id: int, **fields: float) -> dict[str, float]:
    return {"id": target_id, "center_pos_x": 0.5, "center_pos_y": 0.5, "width": 0.2, "height": 0.5, **fields}


def test_an_entry_is_stored_with_the_state_that_the_robot_gave_it() -> None:
    telemetry = RobotTelemetrySnapshot()

    apply_topic_message(
        telemetry,
        TARGET_DATA,
        target_data(
            entry(1, target_state=0),
            entry(7, target_state=1),
            entry(9, target_state=2),
            entry(4),  # leaves the state out
        ),
    )

    assert [(t.target_id, t.target_state, t.locked) for t in telemetry.targets] == [
        (1, 0, False),
        (7, 1, True),
        (9, 2, False),
        (4, 0, False),
    ]


def test_the_state_of_an_entry_is_in_the_whole_telemetry_that_nebi_state_full_shows() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, TARGET_DATA, target_data(entry(9, target_state=2)))

    assert [(t["target_id"], t["target_state"]) for t in telemetry.to_dict()["targets"]] == [(9, 2)]


class _Bus:
    """The part of the bus that the tracking controller uses: records what it is sent and acknowledges it."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def request(self, _topic: str, _ack_topic: str, *, timeout: float, **fields: Any) -> Any:
        self.sent.append(fields)
        ack = {"result": 0, "selected_id": fields["selected_id"], "start_tracking": fields["start_tracking"]}
        return SimpleNamespace(data=SimpleNamespace(**ack))


def controller_seeing(bus: _Bus, *targets: DetectedTarget) -> TrackingController:
    """A controller whose telemetry holds exactly these targets, which were detected just now."""
    telemetry = RobotTelemetrySnapshot()
    telemetry.targets = list(targets)
    telemetry.topic_ts[TARGET_DATA] = time.monotonic()
    return TrackingController(bus, get_telemetry=lambda: telemetry)  # type: ignore[arg-type]


def person(target_id: int, cx: float, state: int = 0) -> DetectedTarget:
    return DetectedTarget(target_id, "person", None, cx, 0.5, 0.2, 0.5, target_state=state)


@pytest.mark.asyncio
@pytest.mark.parametrize("point", [None, (0.7, 0.5), (0.0, 0.0)])
async def test_a_lost_entry_is_refused_as_a_target_that_is_not_in_view_and_nothing_is_sent(
    point: tuple[float, float] | None,
) -> None:
    bus = _Bus()
    controller = controller_seeing(bus, person(7, 0.7, state=2))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(7, *(point or (None, None)))

    assert exc.value.code == "TARGET_NOT_IN_VIEW"
    assert exc.value.message == "Target 7 was reported lost by the robot (no target in view)."
    assert exc.value.details == {"target_id": 7, "in_view": []}
    assert bus.sent == []


@pytest.mark.asyncio
async def test_the_other_entries_stay_selectable_and_the_lost_one_is_not_listed_as_in_view() -> None:
    bus = _Bus()
    controller = controller_seeing(bus, person(3, 0.2, state=2), person(5, 0.5), person(8, 0.8, state=1))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(3)
    assert exc.value.message == "Target 3 was reported lost by the robot (in view: [5, 8])."
    assert exc.value.details == {"target_id": 3, "in_view": [5, 8]}
    assert bus.sent == []

    await controller.lock_target(5)
    await controller.lock_target(8)  # the target that the user selected is in view
    assert [(sent["selected_id"], sent["start_tracking"]) for sent in bus.sent] == [(5, 1), (8, 1)]


@pytest.mark.asyncio
async def test_a_target_that_is_not_in_the_list_at_all_is_still_not_in_view() -> None:
    bus = _Bus()
    controller = controller_seeing(bus, person(3, 0.2, state=2), person(5, 0.5))

    with pytest.raises(NebiError) as exc:
        await controller.lock_target(99)

    assert exc.value.message == "Target 99 is not in view (in view: [5])."
    assert exc.value.details == {"target_id": 99, "in_view": [5]}
    assert bus.sent == []


@pytest.mark.asyncio
async def test_two_entries_of_the_same_id_select_the_one_that_is_not_lost_whatever_the_point() -> None:
    bus = _Bus()
    controller = controller_seeing(bus, person(7, 0.2, state=2), person(7, 0.8))

    await controller.lock_target(7)  # no point: the first one that is in view, not the first one listed
    await controller.lock_target(7, x=0.2, y=0.5)  # the point is nearer to the lost entry

    assert [(sent["selected_id"], round(sent["selected_pos_x"], 2), round(sent["selected_pos_y"], 2)) for sent in bus.sent] == [
        (7, 0.8, 0.5),
        (7, 0.8, 0.5),
    ]
