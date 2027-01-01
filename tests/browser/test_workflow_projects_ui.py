"""The workflow page of the settings, in a real browser."""

import json
import re

from playwright.sync_api import expect
from test_ui import button, models_dialog, ui, w  # noqa: F401

from cabana import notify


def opened(page):
    dialog = models_dialog(page)
    button(dialog, "Workflows").click()
    return dialog


def projects(dialog, name):
    return dialog.get_by_role("combobox", name=f"Projects for {name}", exact=True)


def option(page, name):
    return page.get_by_role("option", name=re.compile(name))


def test_choose_the_projects_of_a_workflow(w, ui):  # noqa: F811
    w.workflow("lock-audit", projects=["website"])
    home = w.ops.cfg.home
    page = ui()
    dialog = opened(page)
    mine, simple = projects(dialog, "Lock audit"), projects(dialog, "Simple")
    expect(mine).to_have_text("website")
    expect(simple).to_have_text("All projects")
    mine.click()
    expect(option(page, "website")).to_have_attribute("aria-selected", "true")
    option(page, "app").click()
    expect(mine).to_have_text("website and app")
    option(page, "All projects").click()
    expect(mine).to_have_text("All projects")
    assert "projects" not in (home / "workflows/lock-audit.md").read_text()
    page.keyboard.press("Escape")
    expect(page.get_by_role("option")).to_have_count(0)
    simple.click()
    option(page, "app").click()
    expect(simple).to_have_text("app")
    assert json.loads((home / "workflow-projects.json").read_text()) == {"simple": ["app"]}
    option(page, "app").click()  # without any, it is for all
    expect(simple).to_have_text("All projects")


def test_the_page_follows_the_file(w, ui):  # noqa: F811
    w.workflow("lock-audit", projects=["website"])
    page = ui()
    dialog = opened(page)
    mine = projects(dialog, "Lock audit")
    expect(mine).to_have_text("website")
    w.workflow("lock-audit", projects=["app", "gone"])
    expect(mine).to_have_text("app and gone")
    expect(dialog.get_by_text("names projects that do not exist: gone").first).to_be_visible()
    mine.click()
    expect(option(page, "gone")).to_contain_text("No longer in Cabana")
    option(page, "gone").click()
    expect(mine).to_have_text("app")
    page.keyboard.press("Escape")
    button(dialog, "Close").click()
    expect(dialog).to_have_count(0)


def test_open_the_folder(w, ui, monkeypatch):  # noqa: F811
    ran = []
    monkeypatch.setattr(notify, "attempt", lambda cmd: ran.append(cmd))
    dialog = opened(ui())
    with dialog.page.expect_response("**/api/settings/workflows/open*") as got:
        button(dialog, "~/.cabana/workflows").click()
    assert got.value.ok
    assert ran == [["open", str(w.ops.cfg.home / "workflows")]]


def test_the_steps_of_a_workflow(w, ui):  # noqa: F811
    w.workflow("lock-audit", "Look (planner, ask)", "Fix (check: make locks)", projects=["app"])
    page = ui()
    dialog = opened(page)

    def steps(name):
        return dialog.get_by_role("list", name=f"Steps of {name}").get_by_role("listitem")

    button(dialog, "Steps of Simple").click()
    expect(steps("Simple").first).to_contain_text("Lead")
    button(dialog, "Steps of Lock audit").click()
    expect(steps("Simple").first).to_be_visible()  # to compare them
    button(dialog, "Steps of Simple").click()
    expect(steps("Simple")).to_have_count(0)
    mine = steps("Lock audit")
    expect(mine).to_have_count(4)
    expect(mine.nth(0)).to_contain_text("Needs you")
    expect(mine.nth(1)).not_to_contain_text("Needs you")
    expect(mine.nth(2)).to_contain_text("Run tests")
    expect(mine.nth(1)).to_contain_text("3 tries before it asks you")
    expect(mine.nth(3)).to_have_text("Approve the push")
    button(dialog, "Check: make locks").hover()
    expect(page.get_by_text("make locks", exact=True)).to_be_visible()
    button(dialog, "Pushes").click()
    segment = dialog.get_by_role("group", name="Routine pushes in app", exact=True)
    button(segment, "Automerge").click()
    button(dialog, "Workflows").click()
    expect(mine.last).to_contain_text("Auto push and merge")
    expect(mine.last).to_contain_text("Routine changes only")
    expect(mine.last).not_to_contain_text("Needs you")
    expect(mine.first).to_contain_text("Needs you")
    button(dialog, "Steps of Simple").click()
    expect(steps("Simple").last).to_contain_text("Approve the push")
    expect(steps("Simple").last).to_contain_text("Automatic in app")


def test_automerge_changes_only_the_push_step(w, ui):  # noqa: F811
    dialog = opened(ui())
    button(dialog, "Steps of Epic").click()
    steps = dialog.get_by_role("list", name="Steps of Epic").get_by_role("listitem")
    expect(steps.first).to_be_in_viewport()
    expect(steps.last).to_be_in_viewport()
    expect(steps.nth(1)).to_contain_text("Build in parallel")
    expect(steps.nth(1)).to_contain_text("One builder per part")
    shared = dialog.get_by_role("group", name="Routine pushes", exact=True)
    for choice, label in [("Automerge", "Auto push and merge"), ("Ask me", "Approve the push")]:
        button(dialog, "Pushes").click()
        button(shared, choice).click()
        expect(button(shared, choice)).to_have_attribute("aria-pressed", "true")
        button(dialog, "Workflows").click()
        expect(steps.first).to_contain_text("Needs you")
        expect(steps.last).to_contain_text(label)


def test_a_step_that_repeats_says_when(w, ui):  # noqa: F811
    w.workflow("audit", "Audit (verifier)", "Resolve findings")
    dialog = opened(ui())
    button(dialog, "Steps of Verified").click()
    steps = dialog.get_by_role("list", name="Steps of Verified").get_by_role("listitem")
    expect(steps.nth(2)).to_contain_text("Fix and recheck once")
    expect(steps.nth(2)).to_contain_text("Only if verification fails")
    button(dialog, "Steps of Audit").click()
    audit = dialog.get_by_role("list", name="Steps of Audit")
    expect(audit).to_contain_text("Back to Audit once, if something failed")


def test_open_the_steps_from_a_task(w, ui):  # noqa: F811
    task = w.task()
    w.store.choose_workflow(task, "epic")
    page = ui(f"#task/{task}")
    button(page, "Epic").click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    steps = dialog.get_by_role("list", name="Steps of Epic")
    expect(steps).to_be_in_viewport()
    expect(dialog.get_by_role("list", name=re.compile("^Steps of"))).to_have_count(1)
    button(dialog, "Close").click()
    expect(dialog).to_have_count(0)


def test_open_the_steps_from_the_queue(w, ui):  # noqa: F811
    task = w.task()
    item = w.ask(task)
    page = ui()
    card = page.locator(f"#item{item}")
    title = card.locator("[data-title]")
    if title.get_attribute("aria-expanded") == "false":
        title.click()
    expect(card.get_by_label("Your message")).to_be_visible()
    expect(card.get_by_title("Task workflow")).to_have_count(0)  # the lead has not chosen yet
    w.store.choose_workflow(task, "verified")
    button(card, "Verified").click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog.get_by_role("list", name="Steps of Verified")).to_be_in_viewport()
