"""A value that nebi cannot send comes back from the server as a 422 with a list of the fields it refused. The page says which field
and what is wrong in its toast; it used to show "[object Object]"."""

from __future__ import annotations

from playwright.sync_api import expect


def test_a_fault_code_that_is_not_hexadecimal_shows_the_field_and_what_is_wrong(page, page_log) -> None:
    page.click('#domain-tabs [data-tab="system"]')
    page.fill("#hms-inject-code", "zzz")

    page.click("#btn-inject-fault")

    expect(page.locator(".toast.error")).to_have_text("code: not a hexadecimal number of 32 bits, such as 0xF0010012")
    assert [r.status for r in page_log.sent("POST", "/api/system/hms/inject_sim_fault")] == [422]
    page_log.forget_refusals(422)


def test_a_422_with_several_fields_names_each_of_them(page, page_log) -> None:
    # Two of the three numbers of the exposure are outside their range. The page's controls cannot send them, so the call is
    # the page's own `post`, from the module that the page already loaded.
    page.evaluate(
        """() => import('/static/js/core.js').then(({ post }) =>
            post('/api/camera/pro_exposure', { iso: -1, wb_kelvin: 4294967296 }))"""
    )

    expect(page.locator(".toast.error")).to_have_text(
        "iso: Input should be greater than or equal to 0; wb_kelvin: Input should be less than or equal to 4294967295"
    )
    page_log.forget_refusals(422)
