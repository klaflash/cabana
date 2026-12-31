"""Revert on a finished task, in a real browser."""

import json
import re

from playwright.sync_api import expect
from server import PR, ago
from test_ui import button, row, task_menu, ui, w  # noqa: F401

QUESTION = "Revert this task?"
BUTTON = "Revert"


def merged(w, title="Add login"):  # noqa: F811
    """A task that is done, with a merged pull request."""
    t = w.task(title)
    q = w.request_push(t)
    answer = f"Approved. {PR}"
    w.store.set("item", q, state="answered", answer=answer, answered_at=ago(minutes=5))
    pr = json.dumps({"state": "merged", "checks": "passed"})
    w.store.set("task", t, pr_url=PR, pr=pr)
    w.ops.done(t)
    return t


def asked(page):
    return page.get_by_role("dialog", name=QUESTION)


def test_revert_from_the_task_page(w, ui):  # noqa: F811
    t = merged(w)
    page = ui(f"#task/{t}")
    expect(button(page, BUTTON)).to_have_count(0)
    expect(page.get_by_role("link", name="View PR")).to_have_count(0)
    menu = task_menu(page)
    expect(menu.get_by_role("menuitem", name="View PR")).to_have_attribute("href", PR)
    menu.get_by_role("menuitem", name=BUTTON).click()
    expect(asked(page)).to_contain_text("Later changes stay.")
    button(page, "Cancel").click()
    expect(asked(page)).to_have_count(0)
    assert w.store.task(t)["state"] == "done" and not w.store.pending(t)

    task_menu(page).get_by_role("menuitem", name=BUTTON).click()
    button(asked(page), BUTTON).click()
    expect(page.get_by_text("The agent prepares the revert")).to_be_visible()
    expect(asked(page)).to_have_count(0)
    menu = task_menu(page)
    expect(menu.get_by_role("menuitem", name=BUTTON)).to_have_count(0)  # once
    expect(menu.get_by_role("menuitem", name="Cancel task")).to_be_visible()
    assert w.store.task(t)["state"] == "active" and len(w.store.pending(t)) == 1


def test_revert_from_completed(w, ui):  # noqa: F811
    t = merged(w)
    plain = w.completed("Research", days=1)
    page = ui("#completed")
    row(page, "Research").click()
    expect(page.get_by_role("link", name="View task")).to_be_visible()
    expect(button(page, BUTTON)).to_have_count(0)  # it merged nothing

    row(page, "feat: add login").click()
    button(page, BUTTON).click()
    button(asked(page), BUTTON).click()
    expect(page).to_have_url(re.compile(f"#task/{t}$"))
    expect(page.get_by_role("main").get_by_role("heading", name="Login")).to_be_visible()
    assert w.store.task(plain)["state"] == "done"

    # Cancelled, so the task is as before, and can be reverted again.
    task_menu(page).get_by_role("menuitem", name="Cancel task").click()
    button(page.get_by_role("dialog"), "Cancel task").click()
    expect(task_menu(page).get_by_role("menuitem", name=BUTTON)).to_be_visible()
