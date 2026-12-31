"""The texts of the faults that nebi used to word further than the public list: charging through a wired connection (`0xF0010004`)
and a battery under 10 % (`0xF0010006`).

Mondo Robotics' public list of fault codes (https://github.com/Mondo-Robotics/Beni-SDK, `hms-fault-codes.en.md`) says what each
fault is and nothing of what follows from it. nebi's texts added that standing up is blocked and that driving is restricted,
which no document says. They now give the meaning and no more. `stand()` still refuses a robot that charges and is locked, with
`ROBOT_CHARGING_LOCKED`: that is nebi's own rule, and whether an LZ100 stands up with the cable plugged in waits for a check on
the robot (https://github.com/mmaudet/nebi/issues/10).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest

from nebi import CATALOG, AsyncNebiClient
from nebi.simulator import MockNebiRobot

CHARGING = "Charging through a wired connection."
BATTERY_UNDER_10 = "Battery under 10%."


async def wait_until(predicate: Callable[[], object], timeout: float = 3.0, interval: float = 0.02) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


def test_the_catalog_gives_the_texts_of_the_public_list() -> None:
    assert CATALOG.decode_hms(0xF0010004)["message_en"] == CHARGING
    assert CATALOG.decode_hms("0xF0010006")["message_en"] == BATTERY_UNDER_10


@pytest.mark.asyncio
async def test_a_fault_that_the_robot_raises_shows_the_text_of_the_public_list() -> None:
    sim = MockNebiRobot(ucp_port=0, http_port=0, video_fps=10)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            sim.inject_hms_fault("0xF0010004", 0)
            sim.inject_hms_fault("0xF0010006", 0)
            assert await wait_until(lambda: len(robot.telemetry.hms_alerts) == 2)
            shown = {alert.code: alert.message_en for alert in robot.telemetry.hms_alerts}
            assert shown == {"0xF0010004": CHARGING, "0xF0010006": BATTERY_UNDER_10}
    finally:
        await sim.stop()
