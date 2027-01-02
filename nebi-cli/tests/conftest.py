"""Core tests are hermetic: installed nebi extensions (entry points, PYNEBI_EXTENSIONS) are never loaded.

Tests that exercise the extension API install their own test extensions with the `extensions` fixture.
"""

from __future__ import annotations

import os

os.environ["PYNEBI_DISABLE_EXTENSIONS"] = "1"
os.environ.pop("PYNEBI_EXTENSIONS", None)
os.environ["PYNEBI_TTS_SYSTEM"] = "0"  # never run the OS speech engine implicitly (tests opt in)

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from nebi_cli import posture, voice_ops
from nebi_cli.extensions import LoadedExtension, reset_extensions, use_extensions

# On the simulator, `say` and `emote` play on this computer: the tests run the same code with a player that makes no sound.
voice_ops.LOCAL_PLAYER = ["true"]


@pytest.fixture(autouse=True)
def nobody_is_asked_unless_a_test_brings_a_person(monkeypatch: pytest.MonkeyPatch) -> None:
    """`nebi up` and two tools ask at a terminal whether Nebi is seated or standing, and a test run from a terminal (`pytest -s`)
    has one: without this, such a run would wait for a person. A test that asks brings its own: `person`, in
    test_posture_answer.py."""
    monkeypatch.setattr(posture, "at_a_terminal", lambda: False)


@pytest.fixture()
def extensions() -> Iterator[Callable[..., list[LoadedExtension]]]:
    """`extensions(obj, ...)` makes these the process's extensions; everything is reset afterwards."""

    def install(*objs: Any) -> list[LoadedExtension]:
        reset_extensions()
        return use_extensions(objs)

    yield install
    reset_extensions()
