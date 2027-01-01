"""Changing a task that has not started, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, heading, task_menu, task_workflow, ui, w  # noqa: F401


def saved(w, **kw):  # noqa: F811
    return w.task("Add login", "Login", start=False, **kw)


def test_edit_the_text(w, ui):  # noqa: F811
    t = saved(w, body="With a **form**")
    page = ui(f"#task/{t}")
    button(page, "Edit").click()
    box = page.get_by_label("Task description")
    expect(box).to_be_focused()
    expect(box).to_have_value("Add login\n\nWith a **form**")
    box.fill("Something else")
    button(page, "Cancel").click()
    expect(box).to_have_count(0)
    expect(button(page, "Edit")).to_be_focused()
    button(page, "Edit").click()
    expect(box).to_have_value("Add login\n\nWith a **form**")
    box.fill("")
    expect(button(page, "Save")).to_be_disabled()
    box.fill("Add logout\n\nIn the *menu*")
    button(page, "Save").click()
    expect(box).to_have_count(0)
    expect(page.get_by_text("Add logout")).to_be_visible()
    expect(page.get_by_role("main").locator("em")).to_have_text("menu")
    row = w.store.task(t)
    assert (row["title"], row["body"]) == ("Add logout", "In the *menu*")


def test_a_task_of_one_line_can_be_edited(w, ui):  # noqa: F811
    t = w.store.new_task("Fix the footer", "app")
    page = ui(f"#task/{t}")
    button(page, "Edit").click()
    page.get_by_label("Task description").fill("Fix the header")
    page.keyboard.press("Meta+Enter")
    expect(heading(page, "Fix the header")).to_be_visible()


def test_start_takes_an_unsaved_edit_along(w, ui):  # noqa: F811
    t = saved(w)
    page = ui(f"#task/{t}")
    button(page, "Edit").click()
    page.get_by_label("Task description").fill("Add logout")
    page.goto(f"{w.url}/#queue")
    page.goto(f"{w.url}/#task/{t}")  # the text stays
    expect(page.get_by_label("Task description")).to_have_value("Add logout")
    button(page, "Save and start").click()
    expect(page.get_by_role("combobox", name="Workflow")).to_have_count(0)
    expect(button(page, "Edit")).to_have_count(0)
    expect(page.get_by_label("Task description")).to_have_count(0)
    assert "Add logout" in w.runner.started[0][1]


def test_pick_the_workflow(w, ui):  # noqa: F811
    w.workflow("lock-audit", projects=["website"])
    t = saved(w)
    page = ui(f"#task/{t}")
    menu = page.get_by_role("combobox", name="Workflow")
    expect(menu).to_have_text("Auto")
    menu.click()
    row = page.get_by_role("option", name="Lock audit")
    expect(row).to_have_attribute("aria-disabled", "true")
    expect(row).to_contain_text("Only for website")
    page.get_by_role("option", name="Simple Lead").click()
    expect(menu).to_have_text("Simple")
    expect(task_workflow(page)).to_have_count(0)
    expect(menu).to_have_attribute("title", "Simple, your choice")
    task_menu(page).get_by_role("menuitem", name="View workflow steps").click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog.get_by_role("list", name="Steps of Simple")).to_be_in_viewport()
    button(dialog, "Close").click()
    assert w.store.task(t)["workflow_by"] == "user"
    menu.click()
    page.get_by_role("option", name="Auto").click()
    expect(menu).to_have_text("Auto")
    assert w.store.task(t)["workflow"] is None
