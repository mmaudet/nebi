"""A firmware package reaches the robot whole, whether it is given as bytes, as an open file or as a path."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from nebi.client import AsyncNebiClient
from nebi.simulator import MockNebiRobot

PACKAGE = bytes(range(256)) * 10_000


@pytest.fixture()
def package(tmp_path: Path) -> Path:
    path = tmp_path / "fw.tar"
    path.write_bytes(PACKAGE)
    return path


@pytest.fixture()
async def link() -> AsyncIterator[tuple[MockNebiRobot, AsyncNebiClient]]:
    sim = MockNebiRobot(ucp_port=0, http_port=0)
    await sim.start()
    try:
        async with AsyncNebiClient(**sim.client_kwargs()) as robot:
            yield sim, robot
    finally:
        await sim.stop()


@pytest.mark.parametrize("given_as", ["bytes", "an open file", "a path"])
async def test_the_robot_receives_the_whole_package(link, package: Path, given_as: str) -> None:
    sim, robot = link
    if given_as == "bytes":
        answer = await robot.system.start_ota_upgrade(package.name, PACKAGE)
    elif given_as == "an open file":
        with package.open("rb") as file:
            file.read(10)  # a file that somebody has begun to read is sent from its start too
            answer = await robot.system.start_ota_upgrade(package.name, file)
    else:
        answer = await robot.system.start_ota_from_file(package)

    assert answer["ret_code"] == 0
    [received] = sim.ota_packages
    assert (received["filename"], received["bytes"]) == ("fw.tar", len(PACKAGE))
    assert received["md5"] == received["announced_md5"] == hashlib.md5(PACKAGE).hexdigest()


async def test_a_package_can_be_uploaded_without_starting_the_upgrade(link, package: Path) -> None:
    sim, robot = link
    await robot.ota_http.upload_file_path(package)
    assert [p["bytes"] for p in sim.ota_packages] == [len(PACKAGE)]
    assert sim.ota_stage == 0
