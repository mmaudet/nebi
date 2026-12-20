"""The Space key on the cockpit page: it sends nothing to the robot and presses nothing, but it still works in a text field
and in a dialog."""

from __future__ import annotations

import pytest
from playwright.sync_api import expect

STUNT_BUTTONS = ["#btn-jump", *(f'[data-flip="{n}"]' for n in (1, 2, 3, 4))]


def ping(page) -> None:
    """Click Ping and wait for the answer. The page has handled everything pressed before this, so an absence checked
    afterwards means the page did not send it, not that the check ran too early."""
    with page.expect_response("**/api/system/ping"):
        page.click("#btn-ping")


def posted(page_log) -> list[str]:
    return [request.path for request in page_log.sent("POST")]


def record_space_events(page) -> None:
    """Note, for every Space keydown and keyup that reaches `window` after the page's own handlers, whether one of them
    cancelled it."""
    page.evaluate(
        """() => {
            window.spaceEvents = [];
            for (const type of ["keydown", "keyup"])
                window.addEventListener(type, (e) => e.code === "Space" && window.spaceEvents.push([type, e.defaultPrevented]));
        }"""
    )


# ------------------------------------------------------------------------------------------- Space sends nothing


def test_space_sends_nothing_with_nothing_focused(page, page_log) -> None:
    page.keyboard.press("Space")
    ping(page)
    assert posted(page_log) == ["/api/system/ping"]


@pytest.mark.parametrize("button", STUNT_BUTTONS)
def test_space_on_a_focused_stunt_button_sends_nothing(page, page_log, button) -> None:
    page.focus(button)
    expect(page.locator(button)).to_be_focused()
    page.keyboard.press("Space")  # keydown, then keyup: a button is clicked on the keyup
    ping(page)
    assert posted(page_log) == ["/api/system/ping"]


def test_space_on_a_focused_switch_neither_flips_it_nor_sends_anything(page, page_log) -> None:
    """A switch keeps the focus after a click, so a Space pressed by reflex would undo what was just chosen."""
    switch = page.locator("#chk-eis")  # flipping it sends a request to the robot
    page.focus("#chk-eis")
    expect(switch).to_be_focused()
    before = switch.is_checked()
    page.keyboard.press("Space")
    ping(page)
    assert posted(page_log) == ["/api/system/ping"]
    assert switch.is_checked() == before


def test_space_presses_no_button_behind_an_open_dialog(page, page_log) -> None:
    """A dialog opened from the keyboard leaves the focus on the button behind it."""
    page.focus("#btn-jump")
    page.keyboard.press("?")
    expect(page.locator("#help-modal")).to_be_visible()
    expect(page.locator("#btn-jump")).to_be_focused()
    page.keyboard.press("Space")
    page.keyboard.press("Escape")
    expect(page.locator("#help-modal")).to_be_hidden()
    ping(page)
    assert posted(page_log) == ["/api/system/ping"]


def test_the_page_cancels_both_the_keydown_and_the_keyup_of_space(page) -> None:
    record_space_events(page)
    page.focus("#btn-jump")
    page.keyboard.press("Space")
    assert page.evaluate("() => window.spaceEvents") == [["keydown", True], ["keyup", True]]


def test_enter_presses_a_focused_button_but_space_does_not(page, page_log) -> None:
    page.focus("#btn-ping")
    page.keyboard.press("Space")
    with page.expect_response("**/api/system/ping"):
        page.keyboard.press("Enter")
    assert posted(page_log) == ["/api/system/ping"]  # Enter's: the Space before it pressed nothing


# ------------------------------------------------------------------------------ Space where it is the native key


def test_space_still_types_a_space_in_a_text_field(page, page_log) -> None:
    page.click('#domain-tabs [data-tab="audio"]')
    page.focus("#voice-text")
    record_space_events(page)
    page.keyboard.type("a b")
    expect(page.locator("#voice-text")).to_have_value("a b")
    assert page.evaluate("() => window.spaceEvents") == [["keydown", False], ["keyup", False]]
    ping(page)
    assert posted(page_log) == ["/api/system/ping"]


def test_space_still_presses_the_buttons_of_a_dialog(page, page_log) -> None:
    page.click("#btn-help")
    expect(page.locator("#help-modal")).to_be_visible()
    page.focus('[data-close="help-modal"]')
    page.keyboard.press("Space")
    expect(page.locator("#help-modal")).to_be_hidden()
    assert posted(page_log) == []


# -------------------------------------------------------------------------------------- no text says Space jumps


def test_no_text_on_the_page_says_that_space_jumps(page) -> None:
    assert "Space" not in page.get_attribute("#btn-jump", "title")
    page.click("#btn-help")
    expect(page.locator("#help-modal")).to_contain_text("Emergency stop")  # the dialog is the one that lists the keys
    expect(page.locator("#help-modal")).not_to_contain_text("Space")


def test_the_agent_pill_names_what_stops_an_agent(page) -> None:
    title = page.get_attribute("#agent-pill", "title")
    assert "E-STOP" in title
    assert "`nebi stop`" in title
    assert "Space" not in title
