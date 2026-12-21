"""The microphone source of the Sound tab: each button asks the robot for the source that it names.

The numbers are those of Mondo's public reference, topic `/cmd/mic/source_select_req`: 0 turns all audio capture off, 1 selects
the built-in microphone and 2 a Bluetooth one, which the request names by its address. The tab has no button for 0.
https://github.com/Mondo-Robotics/Beni-SDK/blob/main/docs/protocol-reference.en.md#t/cmd/mic/source_select_req
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

SELECT = "/api/audio/mic/select"
MARKED = re.compile(r"\bactive\b")  # the button that the page shows as the source in use
ADDRESS = "66:55:44:33:22:11"  # the page must send what was typed, not the example that the field shows as a hint
SHAPE_OF_AN_ADDRESS = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
ASKS_FOR_AN_ADDRESS = "Type the address of the wireless microphone"


def press(page, button: str) -> None:
    with page.expect_response(f"**{SELECT}") as answered:
        page.click(button)
    assert answered.value.ok


def test_the_built_in_button_selects_the_built_in_microphone(page, page_log) -> None:
    page.click('#domain-tabs [data-tab="audio"]')

    press(page, "#btn-mic-builtin")

    assert [r.body for r in page_log.sent("POST", SELECT)] == [{"kind": 1, "mac": ""}]


def test_the_wireless_button_selects_the_bluetooth_microphone_at_the_typed_address(page, page_log) -> None:
    page.click('#domain-tabs [data-tab="audio"]')
    page.fill("#mic-mac", ADDRESS)

    press(page, "#btn-mic-ble")

    assert [r.body for r in page_log.sent("POST", SELECT)] == [{"kind": 2, "mac": ADDRESS}]
    expect(page.locator("#btn-mic-ble")).to_have_class(MARKED)
    expect(page.locator("#btn-mic-builtin")).not_to_have_class(MARKED)


def test_the_address_field_starts_empty_and_shows_the_shape_of_an_address(page) -> None:
    page.click('#domain-tabs [data-tab="audio"]')

    expect(page.locator("#mic-mac")).to_have_value("")
    expect(page.locator("#mic-mac")).to_have_attribute("placeholder", SHAPE_OF_AN_ADDRESS)


@pytest.mark.parametrize("typed", [None, "", "   "], ids=["untouched", "emptied", "blank"])
def test_the_wireless_button_sends_nothing_when_the_field_holds_no_address(page, page_log, typed) -> None:
    page.click('#domain-tabs [data-tab="audio"]')
    if typed is not None:
        page.fill("#mic-mac", typed)

    page.click("#btn-mic-ble")

    expect(page.locator(".toast.error")).to_have_text(ASKS_FOR_AN_ADDRESS)
    assert page_log.sent("POST", SELECT) == []
    expect(page.locator("#btn-mic-ble")).not_to_have_class(MARKED)
    expect(page.locator("#btn-mic-builtin")).to_have_class(MARKED)


def test_an_address_that_is_not_one_is_refused_and_the_wireless_button_is_not_marked(page, page_log) -> None:
    page.click('#domain-tabs [data-tab="audio"]')
    page.fill("#mic-mac", "not an address")

    page.click("#btn-mic-ble")

    expect(page.locator(".toast.error")).to_contain_text("mac:")
    assert [r.status for r in page_log.sent("POST", SELECT)] == [422]
    expect(page.locator("#btn-mic-ble")).not_to_have_class(MARKED)
    expect(page.locator("#btn-mic-builtin")).to_have_class(MARKED)
    page_log.forget_refusals(422)
