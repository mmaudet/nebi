"""Fixtures for the cockpit page tests: the real page, driven by Playwright in Chromium, against the simulator.

Every test gets its own `nebi-cockpit serve --sim --no-extensions` process on a free port, with a throwaway home so that
nothing under ~/.config/pynebi or ~/.cache/pynebi is read or written, and a fresh browser context on it:

  cockpit   the server: `url`, `home`, and `telemetry()` / `wait_for_telemetry()` to read the simulator's state through the API
            (parametrize `serve_options` to start it with more options)
  page      the cockpit page, open and showing the simulator connected
  page_log  what that page logged and sent: `errors` (console errors, uncaught exceptions) and `requests` (its /api/ calls)

A test fails when its page has logged an error, even if everything else passed. The page cannot look for a real robot: its
requests for a scan, for Bluetooth or for another connection than the simulator are blocked, and count as an error.

A failed test prints what the page showed, its console errors, its last requests and the end of the server's log, and
leaves a screenshot and a Playwright trace in nebi-cockpit/test-results/ (`playwright show-trace <file>-trace.zip`).
Run it with scripts/check-ui.sh (`--headed` shows the browser); scripts/check.sh needs no browser and does not run it.

No fixed sleeps: wait on a condition, with `expect(locator)` for what the page shows, `page.expect_response(...)` around
a click for what it sends, and `cockpit.wait_for_telemetry(...)` for what the simulator did. The page's Content Security
Policy has no `unsafe-eval`, so `page.wait_for_function("<expression>")` fails once its first check is false; pass a
function (`"() => ..."`), which works.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import (
    Browser,
    ConsoleMessage,
    Page,
    Request,
    Response,
    Route,
    ViewportSize,
    expect,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError

ARTIFACTS = Path(__file__).resolve().parents[1] / "test-results"  # screenshots and traces of the failed tests
VIEWPORT: ViewportSize = {"width": 1440, "height": 900}
# The limit of every wait on the page or on the simulator: a slow CI runner gets room, a passing test never waits it out.
TIMEOUT_MS = 15_000
# Chromium logs a failed resource as a console error. These two 404s are not faults of the page: it polls
# /agent/activity every second, which only exists when the `nebi` agent API (an extension) is loaded, and a browser
# with a window asks for /favicon.ico, which the cockpit does not have.
EXPECTED_404S = frozenset({"/agent/activity", "/favicon.ico"})
# The requests that make the cockpit look for a robot over Bluetooth or on the developer's network, where there may be one.
ROBOT_ROUTES = re.compile(r"/api/(discovery/scan|ble/\w+|connection)$")

expect.set_options(timeout=TIMEOUT_MS)

_REPORTS = pytest.StashKey[dict[str, pytest.TestReport]]()  # the reports of a test, by phase
_DESCRIBE_PAGE = pytest.StashKey[Callable[[], str]]()  # what the page of a test showed, for its failure report


# ---------------------------------------------------------------------------------------------------------------- server


_ACCESS_LINE = re.compile(r'^INFO: +\S+ - "')  # uvicorn's line for each request, or WebSocket, that the server got


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class CockpitServer:
    """`nebi-cockpit serve --sim --no-extensions` as a process of its own, started by `__init__`."""

    def __init__(self, workdir: Path, options: list[str]) -> None:
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.home = workdir / "home"
        self.home.mkdir()
        # Nothing of the developer's setup (PYNEBI_*, NEBI_*) reaches the server, and every Path.home() lookup of nebi
        # (the MD-TS identity, the stand/fold latch, the media token) lands in the throwaway home.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("PYNEBI_", "NEBI_"))}
        env.update(
            HOME=str(self.home),
            XDG_CONFIG_HOME=str(self.home / ".config"),
            XDG_CACHE_HOME=str(self.home / ".cache"),
            PYNEBI_TTS_SYSTEM="0",  # never speak through the OS
            NO_PROXY="127.0.0.1,localhost",  # the simulator is on this machine, whatever proxy the developer uses
            no_proxy="127.0.0.1,localhost",
            PYTHONUNBUFFERED="1",
        )
        self._log_path = workdir / "server.log"
        self._log = self._log_path.open("w")
        self._process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "nebi_cockpit",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--sim",
                "--no-extensions",
                *options,
            ],
            env=env,
            cwd=workdir,
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        self._http = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # a proxy variable must not catch 127.0.0.1

    def wait_until_up(self, timeout: float = 60.0) -> None:
        """Return once the simulator is connected to the server; fail with the server's log if it never is."""
        deadline = time.monotonic() + timeout
        while True:
            if self._process.poll() is not None:
                raise RuntimeError(f"the cockpit server exited with code {self._process.returncode}:\n{self.log_tail()}")
            try:
                if self.get("/api/health")["connected"]:
                    return
            except OSError:  # nothing listens yet
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"the cockpit server was not up after {timeout:.0f} s:\n{self.log_tail()}")
            time.sleep(0.05)

    def get(self, path: str) -> Any:
        with self._http.open(self.url + path, timeout=5) as response:
            return json.load(response)

    def telemetry(self) -> dict[str, Any]:
        """The simulator's state as the API reports it (`GET /api/status`)."""
        return dict(self.get("/api/status")["telemetry"])

    def wait_for_telemetry(
        self, done: Callable[[dict[str, Any]], bool], what: str, timeout: float = TIMEOUT_MS / 1000
    ) -> dict[str, Any]:
        """Poll `telemetry()` until `done(telemetry)`; fail with the last values read, saying what was awaited."""
        deadline = time.monotonic() + timeout
        while True:
            telemetry = self.telemetry()
            if done(telemetry):
                return telemetry
            if time.monotonic() > deadline:
                last = {k: telemetry.get(k) for k in ("posture_name", "mission_name", "sub_mode_name", "battery_soc")}
                raise AssertionError(f"timed out after {timeout:.0f} s waiting for {what}; last telemetry: {last}")
            time.sleep(0.05)

    def log_tail(self, lines: int = 20) -> str:
        """The end of the server's log, without its access lines: a failed test prints the page's requests apart."""
        kept = [line for line in self._log_path.read_text(errors="replace").splitlines() if not _ACCESS_LINE.match(line)]
        return "\n".join(kept[-lines:])

    def stop(self) -> None:
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        self._log.close()


@pytest.fixture()
def serve_options() -> list[str]:
    """The options that a test adds to `nebi-cockpit serve`."""
    return []


@pytest.fixture()
def cockpit(tmp_path: Path, serve_options: list[str]) -> Iterator[CockpitServer]:
    server = CockpitServer(tmp_path, serve_options)
    try:
        server.wait_until_up()
        yield server
    finally:
        server.stop()


# ------------------------------------------------------------------------------------------------------------------ page


@dataclass
class ApiRequest:
    """A request of the page to the cockpit's API."""

    method: str
    path: str
    body: Any = None  # the JSON body, None when there is none
    status: int | None = None  # None until the server has answered

    def __str__(self) -> str:
        body = f" {json.dumps(self.body)}" if self.body is not None else ""
        return f"{self.method} {self.path}{body} -> {self.status if self.status is not None else 'no answer'}"


class PageLog:
    """What a page logged and sent since `attach`: console errors and uncaught exceptions (`errors`), and its requests
    to the cockpit's API (`requests`, in the order they were sent; `sent()` picks some of them)."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.requests: list[ApiRequest] = []
        self._api = ""
        self._by_request: dict[Request, ApiRequest] = {}

    def attach(self, page: Page, origin: str) -> None:
        self._api = f"{origin}/api/"
        page.on("console", self._on_console)
        page.on("pageerror", self._on_page_error)
        page.on("request", self._on_request)
        page.on("response", self._on_response)

    def block_robot_routes(self, route: Route) -> None:
        """Handler of `ROBOT_ROUTES`: only a connection to the simulator goes through."""
        request = route.request
        path = urlsplit(request.url).path
        body = request.post_data_json or {}
        if path == "/api/connection" and body.get("mode") == "simulator" and not body.get("flow"):
            route.fallback()
            return
        self.errors.append(f"blocked, it looks for a real robot: {request.method} {path} {request.post_data or ''}".rstrip())
        route.abort()

    def sent(self, method: str | None = None, path: str | None = None) -> list[ApiRequest]:
        return [r for r in self.requests if (method is None or r.method == method) and (path is None or r.path == path)]

    def forget_refusals(self, status: int) -> None:
        """Drop from `errors` the requests answered with `status`, when that answer is what the test wanted: Chromium logs each
        of them as a console error."""
        self.errors = [e for e in self.errors if f"status of {status}" not in e]

    def _on_console(self, message: ConsoleMessage) -> None:
        if message.type != "error":
            return
        url = message.location["url"]
        if "status of 404" in message.text and urlsplit(url).path in EXPECTED_404S:
            return
        self.errors.append(f"console error: {message.text}" + (f" ({url})" if url else ""))

    def _on_page_error(self, error: PlaywrightError) -> None:
        self.errors.append(f"uncaught exception: {error.stack or f'{error.name}: {error.message}'}")

    def _on_request(self, request: Request) -> None:
        if not request.url.startswith(self._api):
            return
        try:
            body = json.loads(request.post_data or "null")
        except ValueError:  # an upload, not JSON
            body = None
        self._by_request[request] = entry = ApiRequest(request.method, urlsplit(request.url).path, body)
        self.requests.append(entry)

    def _on_response(self, response: Response) -> None:
        entry = self._by_request.get(response.request)
        if entry is not None:
            entry.status = response.status


@pytest.fixture()
def page_log() -> PageLog:
    return PageLog()


def wait_until_connected(page: Page) -> None:
    """The top bar shows the simulator connected. Its HTML already says SIMULATOR / CONNECTED before the page has talked to
    the server, so what proves it is the green dot, which the first status push from the server turns on."""
    expect(page.locator("#conn-dot")).to_have_class(re.compile(r"\bonline\b"))
    expect(page.locator("#conn-mode-badge")).to_have_text("SIMULATOR")
    expect(page.locator("#conn-stage-badge")).to_have_text("CONNECTED")


def describe_page(page: Page, log: PageLog, server: CockpitServer) -> str:
    """What the page showed and sent, for the report of a failed test."""
    try:
        shown = page.evaluate(
            "() => Object.fromEntries(['conn-mode-badge', 'conn-stage-badge', 'hud-posture', 'hud-battery', 'robot-meta']"
            ".map((id) => [id, document.getElementById(id)?.textContent]))"
        )
        top = (
            f"{shown['conn-mode-badge']} {shown['conn-stage-badge']}, posture {shown['hud-posture']}, "
            f"battery {shown['hud-battery']}, robot {shown['robot-meta']}"
        )
    except PlaywrightError as exc:
        top = f"unreadable ({exc})"
    errors = "".join(f"\n  {e}" for e in log.errors) or " none"
    requests = "".join(f"\n  {r}" for r in log.requests[-15:]) or " none"
    return (
        f"{page.url}\nthe page showed: {top}\nconsole errors:{errors}\n"
        f"its last {min(len(log.requests), 15)} requests to /api/:{requests}\nthe end of the server's log:\n{server.log_tail()}"
    )


@pytest.fixture(scope="session")
def browser(pytestconfig: pytest.Config) -> Iterator[Browser]:
    with sync_playwright() as playwright:
        try:
            chromium = playwright.chromium.launch(headless=not pytestconfig.getoption("--headed"))
        except PlaywrightError as exc:
            pytest.exit(
                f"Chromium did not start: {exc}\nInstall it with `python -m playwright install chromium` "
                "(on Linux add --with-deps for its system libraries).",
                returncode=1,
            )
        yield chromium
        chromium.close()


@pytest.fixture()
def page(browser: Browser, cockpit: CockpitServer, page_log: PageLog, request: pytest.FixtureRequest) -> Page:
    context = browser.new_context(viewport=VIEWPORT)
    context.set_default_timeout(TIMEOUT_MS)
    context.route(ROBOT_ROUTES, page_log.block_robot_routes)
    context.tracing.start(screenshots=True, snapshots=True)
    page = context.new_page()
    page_log.attach(page, cockpit.url)
    request.node.stash[_DESCRIBE_PAGE] = lambda: describe_page(page, page_log, cockpit)

    def finish() -> None:
        failed = any(report.failed for report in request.node.stash.get(_REPORTS, {}).values())
        try:
            if failed or page_log.errors:
                ARTIFACTS.mkdir(parents=True, exist_ok=True)
                name = re.sub(r"\W+", "-", request.node.nodeid).strip("-")
                with contextlib.suppress(PlaywrightError):
                    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)
                context.tracing.stop(path=ARTIFACTS / f"{name}-trace.zip")
            else:
                context.tracing.stop()
        finally:
            context.close()  # before the server stops, so that no websocket is left open on it
        if not failed and page_log.errors:
            pytest.fail("the page logged errors:\n" + "\n".join(page_log.errors), pytrace=False)

    request.addfinalizer(finish)  # also runs when the page never gets to show the simulator connected
    page.goto(cockpit.url)
    wait_until_connected(page)
    return page


# ------------------------------------------------------------------------------------------------------ pytest plumbing


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--headed", action="store_true", help="show the Chromium window instead of running it headless")


def pytest_sessionstart(session: pytest.Session) -> None:
    shutil.rmtree(ARTIFACTS, ignore_errors=True)  # only what the failures of this run leave


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item, call: pytest.CallInfo[None]
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    item.stash.setdefault(_REPORTS, {})[report.when] = report
    describe = item.stash.get(_DESCRIBE_PAGE, None)
    if report.failed and report.when in ("setup", "call") and describe is not None:
        with contextlib.suppress(PlaywrightError):  # a page that is gone has nothing more to tell
            report.sections.append(("What the page showed", describe()))
    return report
