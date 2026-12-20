"""Probes that talk to a REAL robot.

Every test in this folder is marked `robot` and is skipped unless `NEBI_ROBOT_HOST` (the robot's LAN address) is set, so
neither CI nor `scripts/check.sh` ever reaches a robot. Run them by hand, with the robot's owner in the room:

    NEBI_ROBOT_HOST=<address> .venv/bin/python -m pytest nebi-lib/tests/robot -m robot -rs

A probe leaves the robot as it found it, also when it fails. One that moves the robot waits for the follow watchdog (see
https://github.com/mmaudet/nebi/issues/10).
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from nebi.client import AsyncNebiClient

ROBOT_HOST = os.environ.get("NEBI_ROBOT_HOST", "").strip()
_HERE = Path(__file__).parent


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if _HERE in item.path.parents:
            item.add_marker(pytest.mark.robot)
            if not ROBOT_HOST:
                item.add_marker(
                    pytest.mark.skip(reason="no real robot: set NEBI_ROBOT_HOST to its LAN address to run the probes")
                )


@pytest.fixture()
async def robot() -> AsyncIterator[AsyncNebiClient]:
    """A client connected to the robot at NEBI_ROBOT_HOST. It sends no joystick frame and starts no video, so it cannot
    drive the robot (the read-only connection nebi-cli's `status` tool makes)."""
    client = AsyncNebiClient(host=ROBOT_HOST)
    await client.connect(start_joystick_stream=False, auto_start_video=False)
    try:
        yield client
    finally:
        await client.close()
