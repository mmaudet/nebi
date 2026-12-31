"""An entry that the robot reports as lost (`target_state` 2) is stored with its state, which `is_lost` and `to_dict` give.

See https://github.com/mmaudet/nebi/issues/114. Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK,
`protocol-reference.en.md`) defines the three states of an entry for the user's selection, and has an answer of its own to the
selection of a target that was lost, `result` 2. What state the entry of a person who left the image carries, which stayed about
4 s with a frozen box (https://github.com/mmaudet/nebi/issues/10), was not recorded. The messages here are hand-built, and nothing
is sent to a robot. That `lock_target` refuses such an entry is tested in `test_tracking_selection.py`.
"""

from __future__ import annotations

from typing import Any

from nebi.catalog.registry import CATALOG
from nebi.telemetry import apply_topic_message
from nebi.types import RobotTelemetrySnapshot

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

    assert [(t.target_id, t.target_state, t.locked, t.is_lost) for t in telemetry.targets] == [
        (1, 0, False, False),
        (7, 1, True, False),
        (9, 2, False, True),
        (4, 0, False, False),
    ]


def test_a_state_that_is_not_one_of_the_three_is_kept_as_it_came_and_is_not_lost() -> None:
    telemetry = RobotTelemetrySnapshot()

    apply_topic_message(telemetry, TARGET_DATA, target_data(entry(6, target_state=7)))

    assert [(t.target_state, t.locked, t.is_lost) for t in telemetry.targets] == [(7, False, False)]


def test_the_state_of_an_entry_is_in_the_whole_telemetry_that_nebi_state_full_shows() -> None:
    telemetry = RobotTelemetrySnapshot()
    apply_topic_message(telemetry, TARGET_DATA, target_data(entry(9, target_state=2)))

    assert [(t["target_id"], t["target_state"]) for t in telemetry.to_dict()["targets"]] == [(9, 2)]
