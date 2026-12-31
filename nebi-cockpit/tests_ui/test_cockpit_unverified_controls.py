"""What the cockpit page does not offer, because the reference does not document it or nobody has checked it on a robot.

Still photos: Mondo's reference marks the take-photo command reserved, a planned feature that is not active in the current
firmware, and says that the robot would return no error. The Photo button is off.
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
