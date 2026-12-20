"""Write docs/cockpit-api.md from the cockpit's OpenAPI schema and the docstrings of its WebSockets.

    .venv/bin/python scripts/cockpit_api_doc.py           writes the page
    .venv/bin/python scripts/cockpit_api_doc.py --check   fails when the page is out of date (scripts/check.sh runs it)

It needs no robot, no network and no browser: the app is built, never started. Extensions are turned off, so that the page
does not depend on what is installed next to the cockpit.
"""

from __future__ import annotations

import inspect
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

PAGE = Path(__file__).resolve().parent.parent / "docs" / "cockpit-api.md"
COMMAND = ".venv/bin/python scripts/cockpit_api_doc.py"
HEADER = f"""\
<!-- Written by scripts/cockpit_api_doc.py: do not edit. Change the docstrings of nebi-cockpit, then run `{COMMAND}`. -->

# Cockpit API
"""
EXTENSIONS = """\
## Extensions

An installed extension can add routes of its own, which are not in this page: `GET /api/extensions` lists the extensions \
that are loaded. nebi-cli adds `/agent/call`, `/agent/ping` and `/agent/activity`, through which the `nebi` command works.
"""
# The answers that the introduction describes once for all the routes.
COMMON_STATUSES = {"200", "422"}
COLUMNS = 120


def limit_text(value: float) -> str:
    """A limit of a number, which is a float in the OpenAPI schema. A whole one is written whole: `:g` would write 4294967295 as
    4.29497e+09. A float cannot hold 2**64 - 1, where an unsigned number of 64 bits ends, and the schema says 2**64 instead."""
    if value == 2.0**64:
        return str(2**64 - 1)
    return str(int(value)) if value == int(value) else f"{value:g}"


def type_name(schema: dict[str, Any]) -> str:
    """The type of a field in words, such as "integer or null, 0 or more"."""
    if "anyOf" in schema:
        return " or ".join(type_name(option) for option in schema["anyOf"])
    name = str(schema.get("type", "any value"))
    limits = []
    if "minimum" in schema and "maximum" in schema:
        limits.append(f"{limit_text(schema['minimum'])} to {limit_text(schema['maximum'])}")
    elif "minimum" in schema:
        limits.append(f"{limit_text(schema['minimum'])} or more")
    if "maxLength" in schema:
        limits.append(f"at most {schema['maxLength']} characters")
    return ", ".join([name, *limits])


def default_text(value: Any) -> str:
    """A default as JSON writes it."""
    return f"default `{json.dumps(value, ensure_ascii=False)}`"


def field_line(name: str, schema: dict[str, Any], required: bool, description: str = "") -> str:
    needed = "required" if required else default_text(schema.get("default"))
    text = description or schema.get("description", "")
    return f"- `{name}`: {type_name(schema)}, {needed}." + (f" {text}" if text else "")


def body_lines(operation: dict[str, Any], schemas: dict[str, Any]) -> list[str]:
    """What the request carries in its body, one line for each field."""
    content = operation.get("requestBody", {}).get("content", {})
    if not content:
        return []
    (media_type, body), *_ = content.items()
    schema = body["schema"]
    for option in schema.get("anyOf", [schema]):  # an optional body is "the model or null"
        if "$ref" in option:
            schema = schemas[option["$ref"].rsplit("/", 1)[-1]]
    required = schema.get("required", [])
    title = "Body:" if media_type == "application/json" else f"Body (`{media_type}`):"
    return [title, "", *(field_line(name, field, name in required) for name, field in schema["properties"].items()), ""]


def parameter_lines(operation: dict[str, Any]) -> list[str]:
    """The parameters of the query. Those of the path are in the title of the route."""
    query = [p for p in operation.get("parameters", []) if p["in"] == "query"]
    if not query:
        return []
    lines = [field_line(p["name"], p["schema"], p.get("required", False), p.get("description", "")) for p in query]
    return ["Query:", "", *lines, ""]


def error_lines(operation: dict[str, Any]) -> list[str]:
    own = {status: r["description"] for status, r in operation["responses"].items() if status not in COMMON_STATUSES}
    return ["Errors:", "", *(f"- {status}: {codes}" for status, codes in own.items()), ""] if own else []


def route_lines(method: str, path: str, operation: dict[str, Any], schemas: dict[str, Any]) -> list[str]:
    title = f"### `{method.upper()} {path}`"
    about = [title, "", operation.get("description", ""), ""]
    return [*about, *parameter_lines(operation), *body_lines(operation, schemas), *error_lines(operation)]


def reflow(page: str) -> str:
    """The page with its paragraphs and list items cut at `COLUMNS`, however the docstrings cut them."""
    blocks: list[str] = []
    for line in page.split("\n"):
        if line and blocks and blocks[-1] and not line.startswith(("- ", "#")):
            blocks[-1] += " " + line.strip()
        else:
            blocks.append(line)
    return "\n".join(
        textwrap.fill(
            block,
            COLUMNS,
            subsequent_indent="  " if block.startswith("- ") else "",
            break_long_words=False,
            break_on_hyphens=False,
        )
        for block in blocks
    )


def render(schema: dict[str, Any], sockets: dict[str, str]) -> str:
    """The page, from an OpenAPI schema and the docstring of each WebSocket, by its path."""
    schemas = schema.get("components", {}).get("schemas", {})
    sections: dict[str, list[str]] = {}
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            section = sections.setdefault(operation["tags"][0], [])
            section += route_lines(method, path, operation, schemas)
    lines = [HEADER, schema["info"]["description"]]
    for tag, section in sections.items():
        lines += [f"## {tag.capitalize()}", "", *section]
    lines += ["## WebSockets", ""]
    for path, text in sockets.items():
        lines += [f"### `{path}`", "", text, ""]
    lines.append(EXTENSIONS)
    return reflow("\n".join(lines))


def cockpit_page() -> str:
    os.environ["PYNEBI_DISABLE_EXTENSIONS"] = "1"  # read when the app is built
    from nebi_cockpit.app import create_app
    from nebi_cockpit.ws_routes import router

    sockets = {route.path: inspect.getdoc(route.endpoint) or "" for route in router.routes}
    return render(create_app().openapi(), sockets)


def main() -> int:
    page = cockpit_page()
    if "--check" not in sys.argv[1:]:
        PAGE.write_text(page, encoding="utf-8")
        return 0
    if PAGE.exists() and PAGE.read_text(encoding="utf-8") == page:
        return 0
    print(f"docs/cockpit-api.md is out of date. Run `{COMMAND}` and commit the page.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
