"""A run of nebi-ai's tests leaves the developer's cache folder, `~/.cache/pynebi`, as it found it. A `look` that is given no path
saves its picture in `nebi_cli.settings.CACHE_DIR / "snapshots"`, next to the pictures of the real robot. `CACHE_DIR` comes from
`NEBI_CACHE_DIR` when `nebi_cli.settings` is first imported, so `conftest.py` sets the variable before that."""

from __future__ import annotations

from pathlib import Path

from nebi_ai.bridge import RobotBridge, RobotTarget
from nebi_cli import settings

DEVELOPERS_CACHE = Path.home() / ".cache" / "pynebi"


def is_inside(path: Path, folder: Path) -> bool:
    """Both resolved: `look` answers with a resolved path, and a home folder can sit behind a symbolic link."""
    return path.resolve().is_relative_to(folder.resolve())


def test_the_cache_folder_is_not_the_developers() -> None:
    assert not is_inside(settings.CACHE_DIR, DEVELOPERS_CACHE), (
        f"nebi_cli saves in {settings.CACHE_DIR}, the developer's cache folder: NEBI_CACHE_DIR must be set before "
        "nebi_cli.settings is imported (see conftest.py)"
    )


async def test_a_look_saves_its_picture_outside_the_developers_cache_folder() -> None:
    # Before the look, which saves in this folder: a broken conftest.py must not make this test fill the developer's folder.
    assert not is_inside(settings.CACHE_DIR, DEVELOPERS_CACHE), "a look would save its picture in the developer's cache folder"
    bridge = RobotBridge(RobotTarget(sim=True))
    await bridge.start()
    try:
        answer = await bridge.call("look")
        assert answer["ok"] is True, answer
    finally:
        await bridge.stop()
    picture = bridge.last_snapshot_path
    assert picture is not None and picture.is_file()
    assert not is_inside(picture, DEVELOPERS_CACHE), f"the picture of a look was saved in the developer's cache folder: {picture}"
