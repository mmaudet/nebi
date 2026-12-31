"""What the cockpit page does not offer, because the reference does not document it or nobody has checked it on a robot.

Still photos: Mondo's reference marks the take-photo command reserved, a planned feature that is not active in the current
firmware, and says that the robot would return no error. The Photo button is off, the help of the shortcuts does not offer the
key P any more, and the key still does nothing: its handler clicks the button, which is off.

The Detect menu of the Follow tab: the topic that it sends, `/cmd/tracking/model_switch_cmd`, is not in the reference, and what
its values select was not checked (https://github.com/mmaudet/nebi/issues/75). The menu is off, and its title says so. The
Positioning menu next to it is not part of this: it stays on.
"""

from __future__ import annotations

import re

from playwright.sync_api import expect


def test_the_photo_button_is_off_and_gives_the_reason_of_the_reference(cockpit, page, page_log) -> None:
    photo = page.locator("#btn-photo")

    expect(photo).to_be_disabled()
    expect(photo).to_have_attribute("title", re.compile(r"reserved.*not active in the current firmware"))
    expect(photo).to_have_attribute("title", re.compile(r"/api/video/snapshot\.jpg"))
    expect(photo).not_to_have_attribute("title", re.compile(r"no photo capture"))  # what an LZ110 did is not known of this robot
    assert page_log.sent("POST", "/api/camera/photo") == []


def test_the_help_of_the_shortcuts_does_not_offer_photos_and_the_key_p_sends_nothing(cockpit, page, page_log) -> None:
    page.keyboard.press("p")  # its handler clicks the Photo button, which is off
    page.keyboard.press("?")
    shortcuts = page.locator("#help-modal dl.shortcuts")

    expect(shortcuts).to_be_visible()
    expect(shortcuts.locator("kbd", has_text=re.compile(r"^[Pp]$"))).to_have_count(0)
    expect(shortcuts).not_to_contain_text("photo", ignore_case=True)
    # the rows around it stay
    expect(shortcuts.locator("dt", has_text=re.compile(r"^R$"))).to_have_count(1)
    expect(shortcuts.locator("dd", has_text="Start / stop recording")).to_have_count(1)
    assert page_log.sent("POST", "/api/camera/photo") == []


def test_the_detect_menu_is_off_and_says_that_it_is_not_verified(cockpit, page, page_log) -> None:
    page.click('#domain-tabs [data-tab="follow"]')
    detect = page.locator("#select-target-type")

    expect(detect).to_be_visible()
    expect(detect).to_be_disabled()
    expect(detect).to_have_attribute("title", re.compile(r"not verified", re.IGNORECASE))
    expect(detect).to_have_attribute("title", re.compile(r"Mondo's reference"))
    expect(page.locator("#select-pnl-mode")).to_be_enabled()  # the menu next to it is another matter
    assert page_log.sent("POST", "/api/tracking/target_type") == []
