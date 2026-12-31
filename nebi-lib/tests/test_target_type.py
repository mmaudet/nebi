"""`switch_target_type` keeps sending its command, and its docstring no longer says what 0 and 1 select.

The topic `/cmd/tracking/model_switch_cmd` is not in Mondo Robotics' reference (https://github.com/Mondo-Robotics/Beni-SDK,
`protocol-reference.en.md`). The reference gives 0=person and 1=dog for the `target_type` of the tracking status, which is the
type of a tracked target, and says nothing of what this command takes. What 0, 1 and 2 select was not checked on a robot
(https://github.com/mmaudet/nebi/issues/75).
"""

from __future__ import annotations

import inspect

import pytest

from nebi import AsyncNebiClient
from nebi.domains.tracking import TrackingController
from nebi.simulator import MockNebiRobot


def collapse_whitespace(text: str) -> str:
    """The text with each run of whitespace, line breaks included, as one space: a docstring is wrapped, a phrase is not."""
    return " ".join(text.split())


def test_the_docstring_says_that_the_reference_does_not_list_the_topic_and_that_the_numbers_were_not_checked() -> None:
    doc = collapse_whitespace(inspect.getdoc(TrackingController.switch_target_type) or "")

    assert "/cmd/tracking/model_switch_cmd" in doc
    assert "not in the reference" in doc
    assert "what 0, 1 and 2 select was not checked" in doc
    assert "person" not in doc
    assert "dog" not in doc


@pytest.mark.asyncio
async def test_the_command_still_goes_to_the_robot_with_the_number_that_it_was_given() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            sent: list[tuple[str, int]] = []
            robot.add_publish_listener(lambda topic, msg: sent.append((topic, int(msg.data.target_type))))

            answer = await robot.tracking.switch_target_type(1)

            assert sent == [("/cmd/tracking/model_switch_cmd", 1)]
            assert answer["ret_code"] == 0
            assert answer["current_target_type"] == 1
    finally:
        await sim.stop()
