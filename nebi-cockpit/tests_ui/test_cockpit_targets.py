"""An entry that the robot reports as lost (`target_state` 2) is neither listed, drawn nor clickable on the page.

See https://github.com/mmaudet/nebi/issues/114. A `target_state` of 2 is the selected target after the robot lost it (Mondo
Robotics' reference, https://github.com/Mondo-Robotics/Beni-SDK), and `lock_target` refuses such an entry. The simulator never
loses a target by itself, and the page gets its telemetry from a server of its own, so each test hands the page a list of
targets that carries a lost entry, and reads what the page does with it. The page replaces its telemetry many times a second,
so each call does its work in one synchronous step: it gives the page the list, reads what the page shows, and puts back any
telemetry that it replaced.
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect

# Three entries of the telemetry's `targets`: the robot lost target 3 (state 2), 5 is only detected (state 0) and 8 is the
# target that was selected (state 1, which the page shows as locked). The boxes do not overlap.
LOST, CANDIDATE, SELECTED = 3, 5, 8


def entry(target_id: int, cx: float, state: int) -> dict[str, Any]:
    """An entry as the cockpit's API gives it (`DetectedTarget`)."""
    return {
        "target_id": target_id,
        "label": "person",
        "confidence": None,
        "cx": cx,
        "cy": 0.5,
        "width": 0.1,
        "height": 0.4,
        "distance_m": 2.0,
        "distance_estimated": True,
        "locked": state == 1,
        "target_state": state,
    }


TARGETS = [entry(LOST, 0.2, 2), entry(CANDIDATE, 0.5, 0), entry(SELECTED, 0.8, 1)]

# The list "Visible targets", drawn from the status that the page last got with its targets replaced: the ids of its rows, and the
# ids that have a Lock button. A list that is rebuilt at most every 450 ms is made to rebuild now.
DRAW_THE_LIST = """async (targets) => {
    const { updateTelemetryDom } = await import('/static/js/telemetry.js');
    const { state } = await import('/static/js/core.js');
    const { telemetry } = await (await fetch('/api/status')).json();
    state.lastListRender = 0;
    updateTelemetryDom({ ...telemetry, targets });
    const list = document.getElementById('targets-list');
    return {
        rows: [...list.querySelectorAll('.row-title')].map((title) => Number(title.textContent.match(/#(\\d+)/)[1])),
        lockButtons: [...list.querySelectorAll('[data-lock-target]')].map((button) => Number(button.dataset.lockTarget)),
        empty: list.querySelector('.empty')?.textContent ?? null,
    };
}"""

# The tags that the picture draws beside the boxes: one per box, drawn in the same turn of the loop.
DRAW_THE_BOXES = """async (targets) => {
    const { state } = await import('/static/js/core.js');
    const { drawHudOverlay } = await import('/static/js/video.js');
    const { telemetry } = await (await fetch('/api/status')).json();
    const held = state.telemetry;
    const tags = [];
    const fillText = CanvasRenderingContext2D.prototype.fillText;
    CanvasRenderingContext2D.prototype.fillText = function (text, ...rest) {
        tags.push(text);
        return fillText.call(this, text, ...rest);
    };
    state.telemetry = { ...telemetry, targets };
    try {
        drawHudOverlay();
    } finally {
        CanvasRenderingContext2D.prototype.fillText = fillText;
        state.telemetry = held;
    }
    return tags;
}"""

# A click at the centre of the box at `cx`, `cy` (as a share of the picture) on the stage, with `targets` in the telemetry. The
# handler reads the telemetry before its first await, so the page's own telemetry is back before the call returns.
CLICK_THE_PICTURE = """async ([targets, cx, cy]) => {
    const { state } = await import('/static/js/core.js');
    await import('/static/js/video.js');
    const { telemetry } = await (await fetch('/api/status')).json();
    const stage = document.getElementById('video-stage');
    const rect = stage.getBoundingClientRect();
    const hud = document.getElementById('hud-canvas');
    const fw = hud.width || 16;
    const fh = hud.height || 9;
    const scale = Math.min(rect.width / fw, rect.height / fh);
    const [dw, dh] = [fw * scale, fh * scale];
    const clientX = rect.left + (rect.width - dw) / 2 + cx * dw;
    const clientY = rect.top + (rect.height - dh) / 2 + cy * dh;
    const held = state.telemetry;
    state.telemetry = { ...telemetry, targets };
    try {
        stage.dispatchEvent(new MouseEvent('click', { clientX, clientY, bubbles: true }));
    } finally {
        state.telemetry = held;
    }
}"""


def test_the_list_of_targets_leaves_out_the_entry_that_the_robot_reports_lost(page) -> None:
    shown = page.evaluate(DRAW_THE_LIST, TARGETS)

    assert shown["rows"] == [CANDIDATE, SELECTED], "the lost entry has no row"
    assert shown["lockButtons"] == [CANDIDATE], "the selected target is shown as locked, and nobody can lock the lost one"
    assert shown["empty"] is None


def test_a_list_that_holds_only_a_lost_entry_says_that_no_target_is_detected(page) -> None:
    shown = page.evaluate(DRAW_THE_LIST, [entry(LOST, 0.2, 2)])

    assert shown == {"rows": [], "lockButtons": [], "empty": "No targets detected."}


def test_the_picture_draws_no_box_for_the_entry_that_the_robot_reports_lost(page) -> None:
    tags = page.evaluate(DRAW_THE_BOXES, TARGETS)

    assert tags == ["Person #5 · 2.0 m", "● Person #8 · 2.0 m"]


def test_a_click_on_the_box_of_a_lost_target_selects_the_point_and_not_the_target(page, page_log) -> None:
    expect(page.locator("#video-stage")).to_be_visible()

    # the control: the box of a target that is only detected is a target
    with page.expect_response("**/api/tracking/lock_target"):
        page.evaluate(CLICK_THE_PICTURE, [TARGETS, 0.5, 0.5])
    expect(page.locator("#toast-container")).to_contain_text("Track failed")  # the simulator does not see these targets
    page_log.forget_refusals(409)  # Chromium logged its refusal as a console error before the page showed the toast

    with page.expect_response("**/api/tracking/lock_point"):
        page.evaluate(CLICK_THE_PICTURE, [TARGETS, 0.2, 0.5])  # the centre of the box of the lost target

    selections = page_log.sent("POST", "/api/tracking/lock_target")
    assert [request.body for request in selections] == [{"target_id": CANDIDATE, "x": 0.5, "y": 0.5}]
    points = page_log.sent("POST", "/api/tracking/lock_point")
    assert len(points) == 1
    # the page maps the pixel that was clicked back into the picture, and a click lands on a whole pixel
    assert points[0].body["x"] == pytest.approx(0.2, abs=0.01) and points[0].body["y"] == pytest.approx(0.5, abs=0.01)
