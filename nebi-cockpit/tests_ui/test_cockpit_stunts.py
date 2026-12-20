"""Jump and the flips ask for a second click: the first one arms the button for 2 s, the second one sends the command."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import expect

ARMED = re.compile(r"\barmed\b")
ONLINE = re.compile(r"\bonline\b")
# button, the route it posts to, the body fields it sends with `confirm`, the posture the simulator shows meanwhile
STUNT_PARAMS = [
    pytest.param("#btn-jump", "/api/motion/jump", {"height": 0.85}, "JUMPING", id="jump"),
    pytest.param('[data-flip="1"]', "/api/motion/flip", {"direction": 1}, "FLIPPING", id="front-flip"),
    pytest.param('[data-flip="2"]', "/api/motion/flip", {"direction": 2}, "FLIPPING", id="back-flip"),
    pytest.param('[data-flip="3"]', "/api/motion/flip", {"direction": 3}, "FLIPPING", id="left-flip"),
    pytest.param('[data-flip="4"]', "/api/motion/flip", {"direction": 4}, "FLIPPING", id="right-flip"),
]
BUTTONS = [param.values[0] for param in STUNT_PARAMS]


def hold_the_page_clock(page) -> None:
    """Take over the page's timers: none fires until the test advances the clock (`page.clock.run_for(ms)`), so the
    window of 2 s neither closes early nor stays open late on a slow runner."""
    now = datetime.now(UTC)
    page.clock.install(time=now)
    page.clock.pause_at(now + timedelta(seconds=1))


def posted(page_log, path=None) -> list:
    return [request for request in page_log.sent("POST", path) if request.path.startswith("/api/motion/")]


def next_tick(page) -> None:
    """Wait until the page's 25 Hz joystick loop, which also reads the gamepad, has run once more."""
    page.evaluate(
        """() => new Promise((resolve) => {
            const observer = new MutationObserver(() => { observer.disconnect(); resolve(); });
            observer.observe(document.getElementById("readout-left"), { childList: true });
        })"""
    )


def plug_in_a_gamepad(page) -> None:
    page.evaluate(
        """() => {
            window.pad = { axes: [0, 0, 0, 0], buttons: Array.from({ length: 16 }, () => ({ pressed: false })) };
            navigator.getGamepads = () => [window.pad];
        }"""
    )
    expect(page.locator("#pill-gamepad-txt")).to_have_text("Gamepad")


def hold_a(page, down: bool) -> None:
    page.evaluate("(down) => { window.pad.buttons[0].pressed = down; }", down)
    next_tick(page)


# ----------------------------------------------------------------------------------------------- the page's buttons


@pytest.mark.parametrize("button", BUTTONS)
def test_the_first_click_arms_the_button_and_sends_nothing(page, page_log, button) -> None:
    hold_the_page_clock(page)
    page.click(button)

    expect(page.locator(button)).to_have_class(ARMED)
    expect(page.locator("#toast-container")).to_contain_text("Click again")
    assert posted(page_log) == []


@pytest.mark.parametrize(("button", "path", "fields", "posture"), STUNT_PARAMS)
def test_a_second_click_within_two_seconds_sends_one_confirmed_request(
    cockpit, page, page_log, *, button, path, fields, posture
) -> None:
    hold_the_page_clock(page)
    with page.expect_response(f"**{path}") as response:
        page.click(button)
        page.click(button)

    assert response.value.status == 200
    assert [(r.path, r.body) for r in posted(page_log)] == [(path, {**fields, "confirm": True})]
    expect(page.locator(button)).not_to_have_class(ARMED)
    cockpit.wait_for_telemetry(lambda t: t["posture_name"] == posture, f"the simulator to show {posture}")


@pytest.mark.parametrize("button", BUTTONS)
def test_a_second_click_after_two_seconds_sends_nothing(page, page_log, button) -> None:
    hold_the_page_clock(page)
    page.click(button)
    expect(page.locator(button)).to_have_class(ARMED)

    page.clock.run_for(2100)
    expect(page.locator(button)).not_to_have_class(ARMED)

    page.click(button)  # a first click again
    expect(page.locator(button)).to_have_class(ARMED)
    assert posted(page_log) == []


def test_arming_a_button_disarms_the_others(page, page_log) -> None:
    hold_the_page_clock(page)
    page.click("#btn-jump")
    page.click('[data-flip="1"]')
    expect(page.locator('[data-flip="1"]')).to_have_class(ARMED)
    expect(page.locator("#btn-jump")).not_to_have_class(ARMED)

    page.click("#btn-jump")  # the first click on Jump was disarmed, so this is a first click again
    expect(page.locator("#btn-jump")).to_have_class(ARMED)
    expect(page.locator('[data-flip="1"]')).not_to_have_class(ARMED)
    assert posted(page_log) == []


def test_a_command_that_fails_leaves_nothing_armed(page, page_log) -> None:
    hold_the_page_clock(page)
    page.route(
        "**/api/motion/jump",
        lambda route: route.fulfill(status=502, json={"ok": False, "detail": "boom", "error": {"code": "X", "message": "boom"}}),
    )
    page.click("#btn-jump")
    page.click("#btn-jump")
    expect(page.locator(".toast.error")).to_contain_text("boom")
    page_log.errors = [e for e in page_log.errors if "status of 502" not in e]  # the browser logs the refused request
    expect(page.locator("#btn-jump")).not_to_have_class(ARMED)

    page.click("#btn-jump")  # a first click again, so it does not send
    expect(page.locator("#btn-jump")).to_have_class(ARMED)
    assert len(posted(page_log)) == 1


def test_a_lost_connection_disarms_and_the_arming_does_not_come_back(page, page_log) -> None:
    hold_the_page_clock(page)  # the 2 s never run out by themselves: only the lost connection can disarm
    page.click("#btn-jump")
    expect(page.locator("#btn-jump")).to_have_class(ARMED)

    page.evaluate("() => fetch('/api/connection/disconnect', { method: 'POST' })")
    expect(page.locator("#conn-dot")).not_to_have_class(ONLINE)
    expect(page.locator("#btn-jump")).not_to_have_class(ARMED)

    reconnect = """() => fetch('/api/connection', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: 'simulator' }) }).then((r) => r.status)"""
    assert page.evaluate(reconnect) == 200
    expect(page.locator("#conn-dot")).to_have_class(ONLINE)

    page.click("#btn-jump")  # a first click again, so it does not send
    expect(page.locator("#btn-jump")).to_have_class(ARMED)
    assert posted(page_log) == []


def test_a_stunt_button_needs_the_link_to_arm(page, page_log) -> None:
    hold_the_page_clock(page)
    page.evaluate("() => fetch('/api/connection/disconnect', { method: 'POST' })")
    expect(page.locator("#conn-dot")).not_to_have_class(ONLINE)

    page.click("#btn-jump")
    expect(page.locator(".toast.error")).to_contain_text("No stable link to the robot")
    expect(page.locator("#btn-jump")).not_to_have_class(ARMED)
    assert posted(page_log) == []


def test_enter_on_a_focused_stunt_button_asks_twice_as_well(page, page_log) -> None:
    hold_the_page_clock(page)
    page.focus("#btn-jump")
    page.keyboard.press("Enter")
    expect(page.locator("#btn-jump")).to_have_class(ARMED)
    assert posted(page_log) == []

    with page.expect_response("**/api/motion/jump"):
        page.keyboard.press("Enter")
    assert [r.body for r in posted(page_log)] == [{"height": 0.85, "confirm": True}]


@pytest.mark.parametrize("button", BUTTONS)
def test_holding_enter_on_a_stunt_button_is_not_a_second_click(page, page_log, button) -> None:
    hold_the_page_clock(page)
    page.focus(button)
    page.keyboard.down("Enter")
    expect(page.locator(button)).to_have_class(ARMED)
    page.keyboard.down("Enter")  # the key repeating while it is held
    page.keyboard.down("Enter")
    page.keyboard.up("Enter")

    expect(page.locator(button)).to_have_class(ARMED)
    assert posted(page_log) == []


def test_the_arming_is_announced_to_assistive_technology(page) -> None:
    expect(page.locator("#toast-container")).to_have_attribute("aria-live", "polite")


# ------------------------------------------------------------------------------------------------- the gamepad's A


def test_the_gamepads_a_button_asks_for_a_second_press(page, page_log) -> None:
    hold_the_page_clock(page)
    plug_in_a_gamepad(page)

    hold_a(page, True)
    expect(page.locator("#toast-container")).to_contain_text("Press A again")
    hold_a(page, False)
    assert posted(page_log) == []

    with page.expect_response("**/api/motion/jump"):
        hold_a(page, True)  # the press edge of the second press
    hold_a(page, False)
    assert [r.body for r in posted(page_log)] == [{"height": 0.8, "confirm": True}]


def test_holding_the_gamepads_a_button_is_one_press(page, page_log) -> None:
    hold_the_page_clock(page)
    plug_in_a_gamepad(page)

    hold_a(page, True)
    next_tick(page)
    next_tick(page)  # still held: not a second press
    expect(page.locator("#toast-container")).to_contain_text("Press A again")
    assert posted(page_log) == []


def test_a_second_press_of_a_after_two_seconds_sends_nothing(page, page_log) -> None:
    hold_the_page_clock(page)
    plug_in_a_gamepad(page)

    hold_a(page, True)
    hold_a(page, False)
    page.clock.run_for(2100)

    hold_a(page, True)  # a first press again
    expect(page.locator("#toast-container")).to_contain_text("Press A again")
    assert posted(page_log) == []


def test_a_press_of_a_does_not_complete_a_click_on_a_button(page, page_log) -> None:
    hold_the_page_clock(page)
    plug_in_a_gamepad(page)

    page.click("#btn-jump")
    expect(page.locator("#btn-jump")).to_have_class(ARMED)
    hold_a(page, True)  # another control: it arms itself and disarms the button
    expect(page.locator("#btn-jump")).not_to_have_class(ARMED)
    hold_a(page, False)
    assert posted(page_log) == []
