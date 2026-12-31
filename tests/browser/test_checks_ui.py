"""The card about a failed check, and the check's step, in a real browser."""

import pytest
from playwright.sync_api import expect
from test_ui import button, opened, option, ui, w  # noqa: F401

from cabana import gate
from cabana.workflows import Step

VERIFY = Step("Verify", check="npm run e2e")
OUTPUT = "  1) checkout.spec.ts\n\n  1 failed, 23 passed"


@pytest.fixture
def asked(w):  # noqa: F811
    w.workflow("ship", "Build", "Verify (check: npm run e2e)", "Report")
    t = w.task(workflow="ship")
    w.store.event(t, "step", "Verify")
    w.failed_check(t, "Verify", "npm run e2e", OUTPUT)
    return t


def test_the_card_after_the_last_try(w, ui, asked):  # noqa: F811
    page = ui()
    opened(page, "Verify failed 3 times")
    main = page.get_by_role("main")
    expect(main.get_by_text("npm run e2e")).to_be_visible()
    expect(main.get_by_text("1 failed, 23 passed")).to_be_visible()
    expect(option(page, "Try again")).to_be_checked()
    for label in ("Skip this check", "Stop the task"):
        expect(option(page, label)).to_be_visible()
    expect(button(page, "Show me a mockup")).to_have_count(0)
    expect(page.get_by_placeholder("Add a note for the agent")).to_be_visible()
    expect(button(page, "Go with Try again")).to_be_visible()
    page.keyboard.press("b")
    expect(option(page, "Skip this check")).to_be_checked()
    button(page, "Go with Skip this check").click()
    expect(page.get_by_text("Answer saved")).to_be_visible()
    assert gate.skipped(w.store, asked, VERIFY)


def test_the_step_says_which_try_it_is(w, ui):  # noqa: F811
    w.workflow("ship", "Build", "Verify (check: npm run e2e)", "Report")
    t = w.task(workflow="ship")
    w.store.event(t, "step", "Verify")
    w.ran(t, "Verify", "npm run e2e", False)
    page = ui(f"#task/{t}")
    step = page.get_by_role("listitem").filter(has_text="Verify")
    expect(step).to_contain_text("try 2 of 3")
    q = w.failed_check(t, "Verify", "npm run e2e", OUTPUT)
    expect(step).to_contain_text("failed 4 times")
    w.ops.answer(q, "b")
    w.store.event(t, "step", "Report")
    expect(step).to_contain_text("skipped")
