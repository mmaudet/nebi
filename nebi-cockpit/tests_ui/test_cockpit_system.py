"""The System tab: the rows of "Robot status", and what Refresh says about the faults."""

from __future__ import annotations

from playwright.sync_api import expect

# What POST /api/system/hms/refresh answers when the robot does not answer its query (`api_hms_refresh`): no `count`.
NO_ANSWER = {
    "ok": True,
    "source": "events",
    "active": [],
    "note": "The robot did not answer the active-fault query (this firmware does not forward it); "
    "the list is built from fault events received since connecting.",
}


def refresh(page) -> None:
    with page.expect_response("**/api/system/hms/refresh") as answered:
        page.click("#btn-hms-refresh")
    assert answered.value.ok


def test_the_status_grid_lists_no_heading_and_no_position(page) -> None:
    page.click('.tab[data-tab="system"]')
    labels = page.locator("#status-grid .kv > span")
    expect(labels.first).to_be_visible()  # the grid is drawn: the absences below do not come from an empty one
    names = labels.all_text_contents()  # not inner texts: the page shows the labels in capitals
    assert {"Attitude", "Trip odometer"} <= set(names)  # the rows around them are still there
    assert "Heading" not in names and "Position" not in names  # nothing sets them: they read 0 on every robot


def test_refresh_says_how_many_faults_the_robot_reports_or_why_it_does_not_say(page) -> None:
    page.clock.install()
    page.click('.tab[data-tab="system"]')
    toasts = page.locator("#toast-container")

    refresh(page)  # the simulator answers
    expect(toasts).to_contain_text("Robot reports 0 active faults")

    page.route("**/api/system/hms/refresh", lambda route: route.fulfill(json=NO_ANSWER))
    refresh(page)
    expect(toasts).to_contain_text(NO_ANSWER["note"])
    expect(toasts).not_to_contain_text("undefined")
    page.clock.run_for(4000)
    expect(toasts).to_have_text(NO_ANSWER["note"])  # a long text stays longer than the count, which is gone
