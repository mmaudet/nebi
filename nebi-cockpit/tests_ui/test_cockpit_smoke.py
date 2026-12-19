"""First cases of the cockpit page tests: the real page, in Chromium, against the simulator."""

from __future__ import annotations

from pathlib import Path

from playwright.sync_api import expect


def test_page_shows_the_simulators_posture_and_battery(cockpit, page) -> None:
    # The telemetry snapshot starts with placeholders (88 % battery, posture UNKNOWN): read the simulator's own
    # values once its first posture and battery reports are in.
    sim = cockpit.wait_for_telemetry(
        lambda t: {"/status/robot/status", "/status/pmu/osd_status"} <= set(t["topic_ts"]),
        "the simulator's first posture and battery reports",
    )
    assert sim["posture_name"] == "BALANCING"  # the simulator boots standing

    expect(page.locator("#hud-posture")).to_have_text(sim["posture_name"])
    expect(page.locator("#hud-battery")).to_have_text(f"{sim['battery_soc']}%")


def test_fold_and_stand_buttons_reach_the_simulator(cockpit, page, page_log) -> None:
    with page.expect_response("**/api/motion/sit") as fold:
        page.click("#btn-sit")
    assert fold.value.ok
    cockpit.wait_for_telemetry(lambda t: t["posture_name"] == "FOLDED", "the simulator to fold")
    expect(page.locator("#hud-posture")).to_have_text("FOLDED")

    with page.expect_response("**/api/motion/stand") as stand:
        page.click("#btn-stand")
    assert stand.value.ok
    cockpit.wait_for_telemetry(lambda t: t["posture_name"] == "BALANCING", "the simulator to stand up")
    expect(page.locator("#hud-posture")).to_have_text("BALANCING")

    # each button sent its one command, and nothing else was commanded
    assert [r.path for r in page_log.sent("POST")] == ["/api/motion/sit", "/api/motion/stand"]


def test_the_page_cannot_look_for_a_real_robot(cockpit, page, page_log) -> None:
    post = """([path, body]) => fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body)}).then((r) => r.status, () => "blocked")"""
    for path, body in (
        ("/api/discovery/scan", {"include_ble": True, "include_lan": True}),
        ("/api/ble/bootstrap", {}),
        ("/api/ble/provision_home_wifi", {}),
        ("/api/connection", {"mode": "auto"}),
        ("/api/connection", {"mode": "simulator", "flow": "auto"}),
    ):
        assert page.evaluate(post, [path, body]) == "blocked", path
        assert any(f"POST {path} " in e for e in page_log.errors), (path, page_log.errors)
    page_log.errors.clear()  # expected here: without this, they would fail the test

    assert page.evaluate(post, ["/api/connection", {"mode": "simulator"}]) == 200
    assert cockpit.get("/api/health")["connected"]


def test_cockpit_server_keeps_its_files_in_a_throwaway_home(cockpit) -> None:
    # The server creates its MD-TS identity (the key pair of the pairing with a robot) as soon as it reports its
    # status: it must be the throwaway one, never ~/.config/pynebi/identity.json.
    identity = Path(cockpit.get("/api/status")["connection"]["md_ts_identity"]["identity_path"])
    assert cockpit.home.resolve() in identity.resolve().parents
