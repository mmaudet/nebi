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


def test_the_status_grid_shows_ego_active_and_the_obstacle_flags_as_the_robot_reports_them(cockpit, page) -> None:
    page.click('.tab[data-tab="system"]')
    ego = page.locator("#status-grid .kv", has_text="Ego active").locator("strong")
    flags = page.locator("#status-grid .kv", has_text="Obstacle flags").locator("strong")
    expect(ego).to_have_text("off")
    expect(flags).to_have_text("0")  # the simulator sets no flag

    page.click("#btn-ego-mode")  # Pet mode: the simulator reports ego_active 1 while it is in it
    expect(ego).to_have_text("on")
    assert cockpit.telemetry()["ego_active"] is True


# What the grid says under each label, drawn from the status that the page last got with the two fields replaced. The drawing
# and the reading come in one call, so that the status that the page gets next cannot draw over it in between.
DRAW_THE_GRID = """async (fields) => {
    const { renderStatusGrid } = await import('/static/js/telemetry.js');
    const { telemetry } = await (await fetch('/api/status')).json();
    renderStatusGrid({ ...telemetry, ...fields });
    return Object.fromEntries([...document.querySelectorAll('#status-grid .kv')].map(
        (row) => [row.querySelector('span').textContent, [row.querySelector('strong').textContent, row.title]]));
}"""


def test_the_status_grid_says_so_when_a_robot_leaves_the_two_fields_out(page) -> None:
    page.click('.tab[data-tab="system"]')
    grid = page.evaluate(DRAW_THE_GRID, {"ego_active": None, "obstacle_avoidance_flags": None})
    assert grid["Ego active"][0] == "--" and grid["Obstacle flags"][0] == "--"


def test_the_status_grid_shows_the_obstacle_flags_as_the_number_without_reading_their_bits(page) -> None:
    page.click('.tab[data-tab="system"]')
    grid = page.evaluate(DRAW_THE_GRID, {"ego_active": True, "obstacle_avoidance_flags": 0b1011})
    assert grid["Ego active"][0] == "on"
    value, hint = grid["Obstacle flags"]
    assert value == "11", "the number, in decimal as the API gives it"
    assert "not decoded" in hint, "the page says that it does not know what the bits mean"


def test_the_status_grid_names_the_ego_flag_for_its_field_and_says_what_an_lz100_read(page) -> None:
    page.click('.tab[data-tab="system"]')
    grid = page.evaluate(DRAW_THE_GRID, {"ego_active": True, "obstacle_avoidance_flags": 0})
    assert "Ego Mode" not in grid, "an LZ100 read the flag at 1 in Camera Manual, so the label must not say that a mode is on"
    hint = grid["Ego active"][1]
    assert "apart from the mission" in hint, "what the reference says it is"
    assert "Camera Manual" in hint, "what an LZ100 read"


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
