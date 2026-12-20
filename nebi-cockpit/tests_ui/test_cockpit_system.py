"""The System tab: the rows of "Robot status"."""

from __future__ import annotations

from playwright.sync_api import expect


def test_the_status_grid_lists_no_heading_and_no_position(page) -> None:
    page.click('.tab[data-tab="system"]')
    labels = page.locator("#status-grid .kv > span")
    expect(labels.first).to_be_visible()  # the grid is drawn: the absences below do not come from an empty one
    names = labels.all_text_contents()  # not inner texts: the page shows the labels in capitals
    assert {"Attitude", "Trip odometer"} <= set(names)  # the rows around them are still there
    assert "Heading" not in names and "Position" not in names  # nothing sets them: they read 0 on every robot
