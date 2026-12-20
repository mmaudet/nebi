"""E-STOP pauses the robot until Resume is clicked: a second press never releases it, and every page shows the pause."""

from __future__ import annotations

import json

from playwright.sync_api import expect

ESTOP = "/api/motion/estop"
RESUME = "/api/motion/resume"


def press_estop(page) -> dict:
    with page.expect_response(f"**{ESTOP}") as response:
        page.click("#btn-estop")
    return dict(response.value.json())


def is_paused(telemetry) -> bool:
    return telemetry["is_paused"] is True


def is_not_paused(telemetry) -> bool:
    return telemetry["is_paused"] is False


def test_only_resume_releases_the_robot_after_two_estops(cockpit, page, page_log) -> None:
    expect(page.locator("#estop-banner")).to_be_hidden()

    for _ in range(2):
        assert press_estop(page)["is_paused"] is True
        expect(page.locator("#estop-banner")).to_contain_text("Robot paused")
        assert is_paused(cockpit.telemetry())
    expect(page.locator("#toast-container")).to_contain_text("the robot is paused")

    page.click("#btn-resume")
    cockpit.wait_for_telemetry(is_not_paused, "the end of the pause")
    expect(page.locator("#estop-banner")).to_be_hidden()
    expect(page.locator("#toast-container")).to_contain_text("no longer paused")
    assert [request.path for request in page_log.sent("POST")] == [ESTOP, ESTOP, RESUME]


def test_two_presses_of_escape_pause_the_robot_and_two_more_change_nothing(cockpit, page, page_log) -> None:
    for _ in range(2):
        with page.expect_response(f"**{ESTOP}"):
            page.keyboard.press("Escape")
            page.keyboard.press("Escape")
        cockpit.wait_for_telemetry(is_paused, "the pause")
    expect(page.locator("#btn-resume")).to_be_visible()
    assert len(page_log.sent("POST", ESTOP)) == 2


def test_another_page_shows_the_pause_and_can_release_it(cockpit, page) -> None:
    press_estop(page)
    other = page.context.new_page()
    other.goto(cockpit.url)
    expect(other.locator("#estop-banner")).to_contain_text("Robot paused")

    other.click("#btn-resume")
    expect(other.locator("#estop-banner")).to_be_hidden()
    expect(page.locator("#estop-banner")).to_be_hidden()
    expect(page.locator("#toast-container")).to_contain_text("no longer paused")  # this page did not ask for it: it is told


def test_the_pause_stays_on_the_page_while_the_link_is_down(cockpit, page) -> None:
    press_estop(page)
    banner = page.locator("#estop-banner")
    expect(banner).to_contain_text("Robot paused")
    page.evaluate(
        """() => {
          const banner = document.getElementById("estop-banner");
          window.timesHidden = 0;
          new MutationObserver(() => { if (banner.classList.contains("hidden")) window.timesHidden++; })
            .observe(banner, { attributes: true, attributeFilter: ["class"] });
        }"""
    )
    page.request.post(f"{cockpit.url}/api/sim/link_drop", data={"duration_sec": 4.2})  # longer than the heartbeat timeout
    expect(banner).to_contain_text("does not report the pause")
    expect(banner).to_contain_text("Robot paused")  # the link is back, and the robot still paused
    assert page.evaluate("() => window.timesHidden") == 0


def test_the_resume_button_is_far_from_estop(page) -> None:
    """Someone who presses E-STOP several times must not hit Resume, which appears after the first press."""
    page.locator("#btn-estop").dblclick()
    expect(page.locator("#btn-resume")).to_be_visible()
    stop, resume = page.locator("#btn-estop").bounding_box(), page.locator("#btn-resume").bounding_box()
    assert stop and resume
    assert resume["x"] + resume["width"] < page.viewport_size["width"] / 2 < stop["x"]


def test_a_stop_that_the_robot_does_not_confirm_is_shown_as_such(page) -> None:
    """The simulator always confirms: the page gets the answer and the status of a robot that does not."""
    hint = "The stop was sent, but the robot does not report the pause: it may still move"
    page.route(f"**{ESTOP}", lambda route: route.fulfill(json={"ok": False, "seq": 1, "is_paused": False, "hint": hint}))

    def unconfirmed(socket) -> None:
        server = socket.connect_to_server()

        def relay(message) -> None:
            status = json.loads(message)
            if status.get("type") == "status":
                status["estop_unconfirmed"] = True
            socket.send(json.dumps(status))

        server.on_message(relay)

    page.route_web_socket("**/ws/control", unconfirmed)
    page.reload()
    expect(page.locator("#estop-banner")).to_contain_text("it may still move")
    expect(page.locator("#estop-banner")).not_to_contain_text("Robot paused")
    expect(page.locator("#btn-resume")).to_be_visible()

    press_estop(page)
    expect(page.locator("#toast-container .toast.error")).to_contain_text(hint)
    expect(page.locator("#toast-container")).not_to_contain_text("the robot is paused")
