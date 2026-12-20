"""The uv workspace of the monorepo: the six packages are its members, `uv sync` installs each with its dev extra, and the
committed uv.lock pins them and the dev tools. That uv.lock agrees with the pyproject.toml files is not checked here: CI's
`uv sync --locked` does, and it needs uv, which scripts/check.sh does not.

Run from the monorepo root:  .venv/bin/python -m pytest tests
"""

from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ("nebi-lib", "nebi-cockpit", "nebi-cli", "nebi-voice", "nebi-patch", "nebi-ai")


def _toml(path: Path) -> dict:
    return tomllib.loads(path.read_text())


def test_the_workspace_is_the_six_packages_and_they_take_each_other_from_it() -> None:
    uv = _toml(ROOT / "pyproject.toml")["tool"]["uv"]
    assert sorted(uv["workspace"]["members"]) == sorted(PACKAGES)
    assert uv["sources"] == {pkg: {"workspace": True} for pkg in PACKAGES}


def test_uv_sync_installs_every_package_with_its_dev_extra() -> None:
    assert sorted(_toml(ROOT / "pyproject.toml")["dependency-groups"]["dev"]) == sorted(f"{pkg}[dev]" for pkg in PACKAGES)
    for pkg in PACKAGES:
        assert "dev" in _toml(ROOT / pkg / "pyproject.toml")["project"]["optional-dependencies"], pkg


def test_the_lock_pins_the_packages_and_the_dev_tools() -> None:
    lock = _toml(ROOT / "uv.lock")
    assert sorted(lock["manifest"]["members"]) == sorted(PACKAGES)
    assert {"ruff", "mypy"} <= {package["name"] for package in lock["package"]}
