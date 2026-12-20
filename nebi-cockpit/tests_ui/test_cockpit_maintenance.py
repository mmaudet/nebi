"""Firmware upload, format and media delete in the page: absent by default, behind a typed word with `--allow-maintenance`."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

with_maintenance = pytest.mark.parametrize("serve_options", [["--allow-maintenance"]], ids=["allowed"])
OPTION = "nebi-cockpit serve --allow-maintenance"


def open_tab(page: Page, name: str) -> None:
    page.click(f'.tab[data-tab="{name}"]')


def type_the_word(page: Page, word: str) -> None:
    """Type something else first: OK stays off, and Enter does nothing."""
    expect(page.locator("#confirm-word")).to_be_focused()
    for wrong in ("", word.lower(), word[:-1], f"{word}!"):
        page.fill("#confirm-word", wrong)
        expect(page.locator("#confirm-ok")).to_be_disabled()
        page.press("#confirm-word", "Enter")
        expect(page.locator("#confirm-modal")).to_be_visible()
    page.fill("#confirm-word", word)
    expect(page.locator("#confirm-ok")).to_be_enabled()


def test_by_default_the_page_offers_none_of_the_three(page) -> None:
    open_tab(page, "media")
    expect(page.locator(".media-item").first).to_be_visible()  # there is something to delete
    for control in ("[data-del]:visible", "#btn-media-format:visible"):
        expect(page.locator(control)).to_have_count(0)
    expect(page.locator("#tab-media")).to_contain_text(OPTION)

    open_tab(page, "system")
    for control in ("#ota-drop:visible", "#btn-ota-upload:visible"):
        expect(page.locator(control)).to_have_count(0)
    expect(page.locator("#tab-system")).to_contain_text(OPTION)


@with_maintenance
def test_format_does_nothing_until_its_word_is_typed(page, page_log) -> None:
    open_tab(page, "media")
    expect(page.locator(".media-item").first).to_be_visible()
    expect(page.get_by_text(OPTION)).to_have_count(2)
    expect(page.get_by_text(OPTION).locator("visible=true")).to_have_count(0)

    page.click("#btn-media-format")
    type_the_word(page, "FORMAT")
    assert page_log.sent("POST", "/api/media/format") == []
    with page.expect_response("**/api/media/format") as formatted:
        page.click("#confirm-ok")
    assert formatted.value.ok
    expect(page.locator('[data-media-state="EMPTY"]')).to_be_visible()


@with_maintenance
def test_delete_does_nothing_until_its_word_is_typed(page, page_log) -> None:
    open_tab(page, "media")
    files = page.locator(".media-item")
    expect(files.first).to_be_visible()
    count = files.count()
    page.locator("[data-del]").first.click()
    type_the_word(page, "DELETE")
    assert page_log.sent("DELETE") == []
    page.press("#confirm-word", "Enter")  # as good as a click on OK
    expect(files).to_have_count(count - 1)
    assert len(page_log.sent("DELETE")) == 1


@with_maintenance
def test_a_firmware_upload_does_nothing_until_its_word_is_typed(cockpit, page, page_log) -> None:
    open_tab(page, "system")
    page.set_input_files("#ota-file", {"name": "fw.tar", "mimeType": "application/x-tar", "buffer": b"firmware"})
    page.click("#btn-ota-upload")
    type_the_word(page, "UPGRADE")
    assert page_log.sent("POST", "/api/system/ota/upload") == []
    with page.expect_response("**/api/system/ota/upload") as uploaded:
        page.click("#confirm-ok")
    assert uploaded.value.ok
    cockpit.wait_for_telemetry(lambda t: t["ota_progress_pct"] > 0, "the simulator to start its upgrade")


@with_maintenance
def test_a_cancelled_word_does_not_confirm_the_next_action(page, page_log) -> None:
    open_tab(page, "media")
    page.click("#btn-media-format")
    page.fill("#confirm-word", "FORMAT")
    page.click("#confirm-cancel")
    expect(page.locator("#confirm-modal")).to_be_hidden()

    page.click("#btn-media-format")
    expect(page.locator("#confirm-word")).to_have_value("")
    expect(page.locator("#confirm-ok")).to_be_disabled()
    page.press("#confirm-word", "Escape")
    expect(page.locator("#confirm-modal")).to_be_hidden()
    assert page_log.sent("POST", "/api/media/format") == []
