"""The 180° button: the robot turns for as long as the page holds the turn, and the page says how it ended."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import expect

BUTTON = "#btn-turn180"
TOASTS = "#toast-container"


def start_turn(page) -> None:
    page.click(BUTTON)
    expect(page.locator(BUTTON)).to_be_disabled()


def test_the_button_turns_the_robot_by_180_degrees(page, page_log) -> None:
    start_turn(page)
    expect(page.locator(TOASTS)).to_contain_text("Turned by about 180°")
    expect(page.locator(BUTTON)).to_be_enabled()
    assert page_log.sent("POST") == []  # everything went through the control socket


@pytest.mark.parametrize(
    ("end_it", "why"),
    [
        (lambda page: page.keyboard.down("w"), "a stick or another turn took over"),
        (lambda page: page.click("#btn-estop"), "emergency stop"),
        (lambda page: page.evaluate("() => void window.dispatchEvent(new Event('blur'))"), "stopped"),
    ],
    ids=["a key", "E-STOP", "the window loses the focus"],
)
def test_the_turn_ends_early_and_the_page_says_why(page, end_it, why: str) -> None:
    start_turn(page)
    end_it(page)
    expect(page.locator(TOASTS)).to_contain_text("Turn ended after about")
    expect(page.locator(TOASTS)).to_contain_text(why)
    expect(page.locator(BUTTON)).to_be_enabled()


def test_a_robot_that_cannot_turn_says_so(cockpit, page) -> None:
    page.click("#btn-sit")
    cockpit.wait_for_telemetry(lambda t: t["posture_name"] == "FOLDED", "the robot to fold")
    page.click(BUTTON)
    expect(page.locator(f"{TOASTS} .toast.error")).to_contain_text("only turn while it stands")
    expect(page.locator(BUTTON)).to_be_enabled()


def test_a_turn_asked_during_the_emergency_stop_is_refused_and_the_page_names_resume(page) -> None:
    page.click("#btn-estop")
    expect(page.locator("#estop-banner")).to_contain_text("Robot paused")
    page.click(BUTTON)
    refusal = page.locator(f"{TOASTS} .toast.error")
    expect(refusal).to_contain_text("Refusing to turn")
    expect(refusal).to_contain_text("click Resume in the cockpit")
    expect(page.locator(BUTTON)).to_be_enabled()


def test_a_page_that_loses_its_socket_gets_its_button_back(page) -> None:
    """The server ends the turn with the socket, and nothing starts it again when the page is back."""
    sent: list[str] = []

    def drop_at_the_start(socket) -> None:
        server = socket.connect_to_server()

        def relay(message) -> None:
            action = json.loads(message).get("action")
            if action:
                sent.append(action)
            server.send(message)
            if action == "start":
                socket.close()

        socket.on_message(relay)

    page.route_web_socket("**/ws/control", drop_at_the_start)
    page.reload()
    expect(page.locator("#conn-stage-badge")).not_to_contain_text("OFFLINE")
    page.wait_for_function("() => document.querySelector('#conn-dot').classList.contains('online')")
    page.click(BUTTON)
    expect(page.locator(BUTTON)).to_be_enabled()
    page.wait_for_function("() => document.querySelector('#conn-dot').classList.contains('online')")
    with page.expect_response("**/api/system/ping"):
        page.click("#btn-ping")
    assert sent[0] == "start" and "start" not in sent[1:]
