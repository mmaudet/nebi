"""docs/cockpit-api.md, which scripts/cockpit_api_doc.py writes from the cockpit's own code (scripts/check.sh checks that it is up
to date)."""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
from pathlib import Path
from types import ModuleType

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute, APIWebSocketRoute

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def script(monkeypatch, tmp_path) -> ModuleType:
    """The generator, which writes in a folder of the test."""
    monkeypatch.setenv("PYNEBI_DISABLE_EXTENSIONS", "1")  # the generator sets it for good
    spec = importlib.util.spec_from_file_location("cockpit_api_doc", ROOT / "scripts" / "cockpit_api_doc.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PAGE", tmp_path / "cockpit-api.md")
    return module


def titles_of_the_routes() -> set[str]:
    """The title that each route and WebSocket should have, from the routers rather than from the OpenAPI schema."""
    import nebi_cockpit

    titles = {"GET /api/extensions"}  # defined in app.py, apart from the routers
    for info in pkgutil.iter_modules(nebi_cockpit.__path__):
        if info.name.startswith("routes_") or info.name == "ws_routes":
            module = importlib.import_module(f"nebi_cockpit.{info.name}")
            for router in (value for value in vars(module).values() if isinstance(value, APIRouter)):
                for route in router.routes:
                    if isinstance(route, APIRoute):
                        titles |= {f"{method} {route.path}" for method in route.methods}
                    elif isinstance(route, APIWebSocketRoute):
                        titles.add(route.path)
    return titles


def sections(page: str) -> dict[str, str]:
    """The text under each title of a route, by its title."""
    parts = [part.partition("\n") for part in page.split("\n### ")[1:]]
    return {title.strip("`"): text.partition("\n## ")[0].strip() for title, _, text in parts}


def test_every_route_and_websocket_is_in_the_page_with_a_description(script) -> None:
    described = sections(script.cockpit_page())
    titles = titles_of_the_routes()
    assert len(titles) > 90
    assert sorted(described) == sorted(titles)
    assert [title for title, text in described.items() if not text or text.startswith(("Query:", "Body", "Errors:"))] == []


def test_every_error_with_a_status_of_its_own_is_on_the_page(script) -> None:
    from nebi_cockpit import errors

    page = script.cockpit_page()
    own = {"MAINTENANCE_DISABLED", "OTA_TOO_LARGE"}
    for codes in (errors._CONFLICT_CODES, errors._BAD_REQUEST_CODES, errors._UNSUPPORTED_CODES):
        own |= codes
    assert [code for code in sorted(own) if f"`{code}`" not in page] == []


def test_the_check_fails_on_a_page_that_is_out_of_date_and_names_the_command(script, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.argv", ["cockpit_api_doc.py"])
    assert script.main() == 0
    monkeypatch.setattr("sys.argv", ["cockpit_api_doc.py", "--check"])
    assert script.main() == 0

    page = script.PAGE.read_text(encoding="utf-8")
    script.PAGE.write_text(
        page.replace("- `gear`: integer, 1 to 3, default `2`.", "- `gear`: integer, 1 to 3, default `3`."), encoding="utf-8"
    )
    assert script.main() == 1
    assert script.COMMAND in capsys.readouterr().err


def test_the_limits_of_a_number_are_written_whole(script) -> None:
    """The schema holds its limits as floats: 4294967295 must not come out as 4.29497e+09, nor 2**64 - 1, which no float holds, as
    2**64."""
    page = script.cockpit_page()

    assert "- `iso`: integer, 0 to 4294967295, default `0`." in page
    assert "- `shutter_ns`: integer, 0 to 18446744073709551615, default `0`." in page
