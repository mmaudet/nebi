"""The page's side of the follow watchdog: an open page keeps a target locked, and the next one says why a lock ended."""

from __future__ import annotations

import re
import time
from typing import Any

from playwright.sync_api import expect

WATCHDOG_TIMEOUT_S = 2.0  # what the server ships with
TOAST = ".toast.error"


def lock_a_person(cockpit, page) -> None:
    page.click('#domain-tabs [data-tab="follow"]')
    page.locator("[data-lock-target]").first.click()
    cockpit.wait_for_telemetry(lambda t: t["tracking_active"], "the simulator to track the person")


def control(cockpit) -> dict[str, Any]:
    return dict(cockpit.get("/api/status")["control"])


def test_an_open_page_keeps_the_target_locked(cockpit, page) -> None:
    lock_a_person(cockpit, page)
    locked_at = time.monotonic()
    while time.monotonic() - locked_at < 2 * WATCHDOG_TIMEOUT_S:  # nothing to wait for: the lock has to last
        assert control(cockpit) == {"armed": True, "clients": 1, "last_stop": None}
        time.sleep(0.1)
    assert cockpit.telemetry()["tracking_active"]


def test_the_page_that_comes_back_says_once_why_the_target_was_released(cockpit, page) -> None:
    lock_a_person(cockpit, page)
    page.goto("about:blank")  # the page is gone, and its socket with it
    cockpit.wait_for_telemetry(lambda t: not t["tracking_active"], "the server to release the target")

    page.goto(cockpit.url)
    expect(page.locator(TOAST)).to_have_text("The robot's target was released: no control client answered for 2 s")
    assert control(cockpit)["armed"] is False

    page.reload()
    expect(page.locator("#conn-dot")).to_have_class(re.compile(r"\bonline\b"))  # the status messages arrive, the stop in each
    expect(page.locator(TOAST)).to_have_count(0)
