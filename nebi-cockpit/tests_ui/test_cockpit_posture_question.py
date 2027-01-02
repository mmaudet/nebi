"""The Connect dialog asks "is Nebi seated or standing right now?" at every connection that reaches a robot, pre-selects the
answer from the latch entry of the target with its age and where it comes from, and posts what was chosen as `posture`
(https://github.com/mmaudet/nebi/issues/124).

The page cannot look for a real robot: what it posts to /api/connection is caught here and answered with the server's own status,
so the request reaches neither a robot nor the server. The latch is the one of the server's throwaway home."""

from __future__ import annotations

import json
import time
from typing import Any

from playwright.sync_api import Page, Route, expect

LAN_ROBOT = "192.0.2.10"
OTHER_ROBOT = "192.0.2.20"


def keep_latch(cockpit: Any, entries: dict[str, tuple[bool, float]]) -> None:
    """The stand or fold latch of the server, in its throwaway home: `{address: (folded, seconds ago)}`."""
    path = cockpit.home / ".config" / "pynebi" / "stand_fold_latch.json"
    assert cockpit.home.resolve() in path.resolve().parents  # never the file of the user
    path.parent.mkdir(parents=True, exist_ok=True)
    robots = {key: {"stand_up_fold": fold, "saved_at": time.time() - ago} for key, (fold, ago) in entries.items()}
    path.write_text(json.dumps({"robots": robots}))


def catch_connections(page: Page, cockpit: Any) -> list[dict[str, Any]]:
    """What the page posts to /api/connection, in order. Each post is answered with the status of the server, as a success."""
    posted: list[dict[str, Any]] = []

    def answer(route: Route) -> None:
        if route.request.method != "POST":
            route.fallback()
            return
        posted.append(route.request.post_data_json)
        route.fulfill(json=cockpit.get("/api/status"))

    page.route("**/api/connection", answer)
    return posted


def open_dialog_for_home_wifi(page: Page, host: str = LAN_ROBOT) -> None:
    page.click("#btn-conn-modal")
    page.click('.flow-card[data-flow="lan_sta"]')
    page.locator("#conn-host").fill(host)
    page.locator("#conn-host").press("Tab")  # the answer follows the address once it is given


def chosen(page: Page) -> list[str]:
    """Which of the answers is selected: none, or one."""
    return page.locator("#conn-posture [aria-checked=true]").evaluate_all("(buttons) => buttons.map((b) => b.dataset.posture)")


def test_the_dialog_asks_at_every_connect_from_the_latch_and_posts_the_answer(cockpit, page, page_log) -> None:
    keep_latch(cockpit, {LAN_ROBOT: (True, 7500.0), OTHER_ROBOT: (False, 60.0)})
    posted = catch_connections(page, cockpit)

    open_dialog_for_home_wifi(page)
    expect(page.locator("#conn-posture-box")).to_be_visible()
    expect(page.locator("#conn-posture-label")).to_have_text("Is Nebi seated or standing right now?")
    expect(page.get_by_role("radio", name="Seated")).to_have_attribute("aria-checked", "true")  # the entry of this robot
    expect(page.get_by_role("radio", name="Standing")).to_have_attribute("aria-checked", "false")
    expect(page.locator("#conn-posture-hint")).to_have_text(
        f"Pre-selected: the last value nebi sent to {LAN_ROBOT}, saved 2 h 5 min ago."
    )

    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [(b["flow"], b["host"], b["posture"]) for b in posted] == [("lan_sta", LAN_ROBOT, "seated")]

    # It asks again at the next connect, from the latch again, and the person's own answer is what is posted
    open_dialog_for_home_wifi(page)
    expect(page.get_by_role("radio", name="Seated")).to_have_attribute("aria-checked", "true")
    page.get_by_role("radio", name="Standing").click()
    assert chosen(page) == ["standing"]
    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [b["posture"] for b in posted] == ["seated", "standing"]


def test_an_entry_of_another_robot_is_offered_as_borrowed_and_the_answer_follows_the_address(cockpit, page) -> None:
    keep_latch(cockpit, {OTHER_ROBOT: (False, 3700.0), LAN_ROBOT: (True, 60.0)})
    posted = catch_connections(page, cockpit)

    open_dialog_for_home_wifi(page, host="192.0.2.30")  # nebi never sent anything to this one
    expect(page.get_by_role("radio", name="Seated")).to_have_attribute("aria-checked", "true")  # what it sent last, to another
    expect(page.locator("#conn-posture-hint")).to_have_text(
        f"Pre-selected: borrowed from the entry of {LAN_ROBOT}, the latest one, saved 1 min 0 s ago, "
        "as there is none for 192.0.2.30."
    )

    page.locator("#conn-host").fill(OTHER_ROBOT)
    page.locator("#conn-host").press("Tab")  # now it is the address of a robot that has an entry of its own
    expect(page.locator("#conn-posture-hint")).to_have_text(
        f"Pre-selected: the last value nebi sent to {OTHER_ROBOT}, saved 1 h 1 min ago."
    )
    assert chosen(page) == ["standing"]
    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [(b["host"], b["posture"]) for b in posted] == [(OTHER_ROBOT, "standing")]


def test_the_choice_of_the_person_is_kept_when_they_change_the_address_and_the_default_is_not(cockpit, page) -> None:
    keep_latch(cockpit, {LAN_ROBOT: (True, 60.0), OTHER_ROBOT: (True, 60.0)})
    posted = catch_connections(page, cockpit)

    open_dialog_for_home_wifi(page)
    page.get_by_role("radio", name="Standing").click()  # the person knows better than the latch
    page.locator("#conn-host").fill(OTHER_ROBOT)
    page.locator("#conn-host").press("Tab")
    expect(page.locator("#conn-posture-hint")).to_contain_text(f"the last value nebi sent to {OTHER_ROBOT}")
    assert chosen(page) == ["standing"]  # the entry of that robot says seated too, and the choice stands
    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [b["posture"] for b in posted] == ["standing"]


def test_with_nothing_to_pre_select_the_person_has_to_say_and_nothing_is_sent_before(cockpit, page, page_log) -> None:
    posted = catch_connections(page, cockpit)  # the latch of the throwaway home holds nothing

    open_dialog_for_home_wifi(page)
    expect(page.locator("#conn-posture-hint")).to_have_text(
        "Nebi has no record of this robot to pre-select from, so say it: the first heartbeat carries your answer."
    )
    assert chosen(page) == []

    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal-error")).to_have_text(
        "Say whether Nebi is seated or standing: the first heartbeat carries your answer."
    )
    assert posted == []
    assert page_log.sent("POST", "/api/connection") == []  # it never left the page

    page.get_by_role("radio", name="Seated").click()
    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [(b["flow"], b["posture"]) for b in posted] == [("lan_sta", "seated")]


def test_the_simulator_is_asked_nothing(cockpit, page) -> None:
    posted = catch_connections(page, cockpit)

    page.click("#btn-conn-modal")
    page.click('.flow-card[data-flow="simulator"]')
    expect(page.locator("#conn-posture-box")).to_be_hidden()
    page.click("#btn-conn-apply")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [(b["flow"], "posture" in b) for b in posted] == [("simulator", False)]


def test_trying_everything_from_the_simulator_card_shows_the_question_first(cockpit, page) -> None:
    keep_latch(cockpit, {LAN_ROBOT: (False, 60.0)})
    posted = catch_connections(page, cockpit)

    page.click("#btn-conn-modal")
    page.click('.flow-card[data-flow="simulator"]')
    expect(page.locator("#conn-posture-box")).to_be_hidden()
    page.locator("#conn-modal summary", has_text="Advanced").click()
    page.click("#btn-conn-auto")
    expect(page.locator("#conn-posture-box")).to_be_visible()  # the way is "auto" now, and it asks
    assert posted == []  # and nothing was sent yet

    page.get_by_role("radio", name="Standing").click()
    page.click("#btn-conn-auto")
    expect(page.locator("#conn-modal")).to_be_hidden()
    assert [(b["flow"], b["posture"]) for b in posted] == [("auto", "standing")]


def test_waking_nebi_up_over_bluetooth_goes_another_way_and_asks_nothing(cockpit, page) -> None:
    page.click("#btn-conn-modal")
    page.click('.flow-card[data-flow="ble_home_wifi"]')
    expect(page.locator("#conn-posture-box")).to_be_hidden()
