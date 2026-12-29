"""`nebi-cockpit serve --carried-source` is a request to the extensions: the cockpit tells them, and does nothing else with it."""

from __future__ import annotations

import pytest
import uvicorn
from fastapi import FastAPI

from nebi_cockpit.app import create_app
from nebi_cockpit.cli import main
from nebi_cockpit.extensions import ServerExtensionContext


@pytest.mark.parametrize(("options", "asked"), [([], False), (["--carried-source"], True)])
def test_the_option_of_the_command_is_what_an_extension_reads(
    monkeypatch: pytest.MonkeyPatch, options: list[str], asked: bool
) -> None:
    served: list[FastAPI] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **_: served.append(app))
    main(["serve", *options])
    assert ServerExtensionContext("an-extension", served[0]).carried_source is asked


@pytest.mark.parametrize("asked", [False, True])
def test_the_app_keeps_what_its_launcher_asked(asked: bool) -> None:
    app = create_app(start_simulator=False, carried_source=asked)
    assert ServerExtensionContext("an-extension", app).carried_source is asked


def test_the_app_leaves_it_off_when_the_launcher_says_nothing() -> None:
    assert ServerExtensionContext("an-extension", create_app(start_simulator=False)).carried_source is False
