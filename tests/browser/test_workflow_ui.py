"""Workflows that are for certain projects only, in a real browser."""

import re

import pytest
from playwright.sync_api import expect
from test_ui import (  # noqa: F401
    bar_level,
    button,
    composer,
    dictate,
    project,
    tagged,
    task_workflow,
    ui,
    w,
)

NOTE = "Lock audit is only for website, so the lead chooses the workflow."


@pytest.fixture
def audit(w):  # noqa: F811
    w.workflow("lock-audit", projects=["website"])


def text_of(bar):
    return bar.get_by_label("Search or describe a task")


def row(bar, name):
    return bar.get_by_role("option", name=re.compile(name))


def off(row, why):
    expect(row).to_have_attribute("aria-disabled", "true")
    expect(row).to_contain_text(why)


def test_it_is_gray_for_another_project(w, ui, audit):  # noqa: F811
    page = ui()
    bar = composer(page)
    project(page, "app")
    bar_level(bar).click()
    off(row(bar, "Lock audit"), "Only for website")
    row(bar, "Lock audit").click(force=True)
    expect(bar_level(bar)).to_have_text("Auto")
    expect(row(bar, "Lock audit")).to_be_visible()  # the menu stays
    page.keyboard.press("Escape")
    page.keyboard.type("/lock")
    off(row(bar, "lock-audit"), "Only for website")
    expect(button(bar, "Select")).to_be_disabled()
    page.keyboard.press("Enter")
    page.keyboard.type("-audit now")  # the space does not pick it either
    expect(text_of(bar)).to_have_value("/lock-audit now")
    text_of(bar).fill("")
    dictate(page, "Look at them, slash lock audit.")
    expect(text_of(bar)).to_have_value("Look at them, slash lock audit.")
    tagged(bar, "app")


def test_its_only_project_is_chosen_with_it(w, ui, audit):  # noqa: F811
    page = ui()
    bar = composer(page)
    page.keyboard.type("/lock")
    expect(row(bar, "lock-audit")).to_contain_text("Check the lock files · Only for website")
    page.keyboard.press("Tab")
    tagged(bar, "website", "Lock audit")
    button(bar, "Remove website").click()  # and it does not come back by itself
    tagged(bar, "Lock audit")


def test_with_two_projects_only_those_can_be_chosen(w, ui):  # noqa: F811
    path = w.ops.cfg.home / "config.toml"
    third = path.read_text().split("[projects.website]")[1].replace("website", "docs")
    path.write_text(f"{path.read_text()}\n[projects.docs]{third}")
    w.ops.cfg.reload()
    w.workflow("lock-audit", projects=["website", "docs", "gone"])
    page = ui()
    bar = composer(page)
    page.keyboard.type("/lock-audit ")
    tagged(bar, "Lock audit")
    bar.get_by_role("button", name=re.compile("^Project")).click()
    off(row(bar, "^app"), "Not for Lock audit")
    for name in ("website", "docs"):
        expect(row(bar, f"^{name}")).not_to_have_attribute("aria-disabled", "true")
    row(bar, "^docs").click()
    tagged(bar, "docs", "Lock audit")


@pytest.mark.parametrize("how", ["menu", "typed", "said"])
def test_another_project_ends_it_with_a_note(w, ui, audit, how):  # noqa: F811
    page = ui()
    bar = composer(page)
    if how == "said":
        dictate(page, "In app, fix it, slash lock audit.")
        expect(text_of(bar)).to_have_value("fix it.")
    else:
        project(page, "website")
        page.keyboard.type("Fix it /lock-audit")
        page.keyboard.press("Tab")
        tagged(bar, "website", "Lock audit")
        expect(bar.get_by_text(NOTE)).to_have_count(0)
    if how == "menu":
        button(bar, "Project: website").click()
        row(bar, "^app").click()
    elif how == "typed":
        page.keyboard.type(" @app")
        page.keyboard.press("Tab")
    tagged(bar, "app")
    expect(bar_level(bar)).to_have_text("Auto")
    expect(bar.get_by_role("status").filter(has_text=NOTE)).to_be_visible()
    bar_level(bar).click()
    expect(bar.get_by_text(NOTE)).to_have_count(0)  # not over a menu
    page.keyboard.press("Escape")
    expect(bar.get_by_text(NOTE)).to_be_visible()
    bar_level(bar).click()
    row(bar, "Simple").click()
    tagged(bar, "app", "Simple")
    expect(bar.get_by_text(NOTE)).to_have_count(0)


def test_a_saved_task_says_that_it_dropped_it(w, ui, audit):  # noqa: F811
    t = w.task("Look", "Look", "", start=False, workflow="lock-audit")
    page = ui(f"#task/{t}")
    expect(task_workflow(page)).to_have_text("Lock audit, your choice")
    page.get_by_role("combobox", name="Project").click()
    page.get_by_role("option", name="app", exact=True).click()
    said = "Saved in app. Lock audit is not for it, so the lead chooses."
    expect(page.get_by_text(said)).to_be_visible()
    expect(task_workflow(page)).to_have_count(0)
    assert w.store.task(t)["workflow"] is None
