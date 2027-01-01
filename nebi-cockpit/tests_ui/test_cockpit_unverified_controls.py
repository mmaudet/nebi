"""What the cockpit page does not offer, because Mondo's reference does not document it or nobody has checked it on a robot.

Still photos: Mondo's reference lists the take-photo command as reserved. The Photo button is off, and its title says why. The help
of the shortcuts does not offer the key P any more, and the key still does nothing: its handler clicks the button, which is off.
The empty album points to Record, and no longer to Photo.

The Detect menu of the Follow tab: the topic that it sends, `/cmd/tracking/model_switch_cmd`, is not in Mondo's reference, and what
its values select was not checked (https://github.com/mmaudet/nebi/issues/75). The menu is off, and its title says so. The
Positioning menu next to it is not part of this: it stays on.

What Mondo's reference reads otherwise than nebi, and nobody has checked on an LZ100 (issue 10,
https://github.com/mmaudet/nebi/issues/10, refused in https://github.com/mmaudet/nebi/issues/122): the Soft and Sport gears (it
names the two bits `nav_flag`), the dock and undock buttons (it lists no sub-mode 1 for the Pet mission and gives 2 to the
docking), and the Roll tilt switch (bit 61, third-person mode). They are off, with a title that says that they are not verified,
and whatever a click on them would have sent stays unsent. Standard stays on, and posts.
"""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import expect

NOT_VERIFIED = re.compile(r"not verified", re.IGNORECASE)


def test_the_photo_button_is_off_and_its_title_names_the_reference(cockpit, page, page_log) -> None:
    photo = page.locator("#btn-photo")

    expect(photo).to_be_disabled()
    expect(photo).to_have_attribute("title", re.compile(r"Mondo's reference"))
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


@pytest.mark.parametrize("serve_options", [["--allow-maintenance"]], ids=["allowed"])
def test_an_empty_album_points_to_record_and_not_to_photo(cockpit, page) -> None:
    page.click('.tab[data-tab="media"]')
    expect(page.locator(".media-item").first).to_be_visible()
    page.click("#btn-media-format")
    page.fill("#confirm-word", "FORMAT")
    page.click("#confirm-ok")
    empty = page.locator('[data-media-state="EMPTY"]')

    expect(empty).to_be_visible()
    expect(empty).to_contain_text("Record")
    expect(empty).not_to_contain_text("Photo")


def test_the_detect_menu_is_off_and_says_that_it_is_not_verified(cockpit, page, page_log) -> None:
    page.click('#domain-tabs [data-tab="follow"]')
    detect = page.locator("#select-target-type")

    expect(detect).to_be_visible()
    expect(detect).to_be_disabled()
    expect(detect).to_have_attribute("title", re.compile(r"not verified", re.IGNORECASE))
    expect(detect).to_have_attribute("title", re.compile(r"Mondo's reference"))
    expect(page.locator("#select-pnl-mode")).to_be_enabled()  # the menu next to it is another matter
    assert page_log.sent("POST", "/api/tracking/target_type") == []


def nothing_was_sent_to(page, page_log, path: str) -> None:
    """A later request goes out after any that a click would have made, so once its answer is in, the log is complete."""
    with page.expect_response("**/api/system/ping"):
        page.click("#btn-ping")
    assert page_log.sent("POST", path) == []


@pytest.mark.parametrize(("gear", "name", "number"), [("1", "Soft", "0"), ("3", "Sport", "2")])
def test_the_soft_and_sport_gears_are_off_and_say_that_they_are_not_verified(page, page_log, gear, name, number) -> None:
    button = page.locator(f'#gear-selector [data-gear="{gear}"]')

    expect(button).to_have_text(name)
    expect(button).to_be_disabled()
    expect(button).to_have_attribute("title", NOT_VERIFIED)
    expect(button).to_have_attribute("title", re.compile(r"Mondo's reference"))
    expect(button).to_have_attribute("title", re.compile(rf"{name} would send {number} on two bits.*nav_flag"))
    button.click(force=True)  # a button that is off does not click
    expect(button).not_to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator('#gear-selector [data-gear="2"]')).to_have_class(re.compile(r"\bactive\b"))
    nothing_was_sent_to(page, page_log, "/api/motion/speed_gear")


@pytest.mark.parametrize("gear", ["1", "3"], ids=["soft", "sport"])
def test_a_click_event_that_is_dispatched_on_a_gear_button_that_is_off_sends_nothing(page, page_log, gear) -> None:
    """A browser does not click a button that is off, so `drive.js` keeps a guard for an event that something else sends it.

    The event is dispatched by hand, and the test first checks that it reaches the selector: a browser that stopped delivering it
    would make the test say nothing about the guard, and it would rather fail than pass without it."""
    button = page.locator(f'#gear-selector [data-gear="{gear}"]')
    expect(button).to_be_disabled()

    reached = button.evaluate(
        """button => {
            let reached = false;
            button.parentElement.addEventListener("click", () => { reached = true; }, { once: true });
            button.dispatchEvent(new MouseEvent("click", { bubbles: true }));
            return reached;
        }"""
    )

    assert reached, (
        "this browser does not deliver a click event that is dispatched on a button that is off: the guard is not tested"
    )
    expect(button).not_to_have_class(re.compile(r"\bactive\b"))
    expect(page.locator('#gear-selector [data-gear="2"]')).to_have_class(re.compile(r"\bactive\b"))
    nothing_was_sent_to(page, page_log, "/api/motion/speed_gear")


def test_the_standard_gear_stays_on_and_posts(cockpit, page, page_log) -> None:
    standard = page.locator('#gear-selector [data-gear="2"]')

    expect(standard).to_be_enabled()
    expect(standard).not_to_have_attribute("title", NOT_VERIFIED)
    with page.expect_response("**/api/motion/speed_gear") as response:
        standard.click()

    assert response.value.status == 200
    assert [(r.body, r.status) for r in page_log.sent("POST", "/api/motion/speed_gear")] == [({"gear": 2}, 200)]
    expect(page.locator("#toast-container")).to_contain_text("Speed gear: Standard")


@pytest.mark.parametrize(
    ("button", "path", "words"),
    [
        ("btn-dock", "/api/motion/dock", r"sub-mode 1 of the Pet mission, which Mondo's reference does not list"),
        ("btn-undock", "/api/motion/undock", r"sub-mode 2 of the Pet mission.*does not say how to leave a base"),
    ],
)
def test_the_dock_and_undock_buttons_are_off_and_say_that_they_are_not_verified(page, page_log, button, path, words) -> None:
    control = page.locator(f"#{button}")

    expect(control).to_be_visible()
    expect(control).to_be_disabled()
    expect(control).to_have_attribute("title", NOT_VERIFIED)
    expect(control).to_have_attribute("title", re.compile(r"Mondo's reference"))
    expect(control).to_have_attribute("title", re.compile(words))
    control.click(force=True)
    nothing_was_sent_to(page, page_log, path)


def test_the_roll_tilt_switch_is_off_and_the_page_never_sets_bit_61(cockpit, page, page_log) -> None:
    """The switch cannot be turned on, so the sticks that the page sends keep `roll_mode` false, as the joystick word's bit 61."""
    frames: list[dict] = []

    def connect(socket) -> None:
        server = socket.connect_to_server()

        def relay(message) -> None:
            frames.append(json.loads(message))
            server.send(message)

        socket.on_message(relay)

    page.route_web_socket("**/ws/control", connect)
    page.reload()
    expect(page.locator("#conn-dot")).to_have_class(re.compile(r"\bonline\b"))
    roll = page.locator("#chk-roll-mode")
    tilt = page.locator("label.switch", has=roll)

    expect(tilt).to_contain_text("Roll tilt")
    expect(roll).to_be_disabled()
    expect(roll).to_have_attribute("title", NOT_VERIFIED)
    expect(tilt).to_have_attribute("title", NOT_VERIFIED)  # the one that shows when the pointer is on the switch
    expect(roll).to_have_attribute("title", re.compile(r"Mondo's reference.*bit 61.*third-person mode"))
    tilt.click(force=True)  # the input itself has no size, and a click on its label does nothing while it is off
    expect(roll).not_to_be_checked()

    page.keyboard.down("w")  # the page sends its sticks, with `roll_mode`, about every 40 ms while one is held
    for _ in range(100):
        if any(frame.get("ly", 0) > 0 for frame in frames):
            break
        page.wait_for_timeout(50)
    page.keyboard.up("w")
    sticks = [frame for frame in frames if frame.get("type") == "joystick"]
    assert any(frame["ly"] > 0 for frame in sticks), "the page sent no stick with W held"
    assert [frame["roll_mode"] for frame in sticks if frame["roll_mode"] is not False] == []
