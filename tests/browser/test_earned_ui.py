"""Automerge that a workflow earns, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, models_dialog, ui, w  # noqa: F401

from cabana import config
from cabana.store import now


def approved(w, times, workflow="simple", project="app"):  # noqa: F811
    for _ in range(times):
        q = w.request_push(w.task(workflow=workflow, project=project))
        w.store.set("item", q, state="answered", answer="Approved. https://x/1", answered_at=now())


def workflows(page):
    dialog = models_dialog(page)
    button(dialog, "Workflows").click()
    return dialog


def test_earn_it_and_lose_it(w, ui):  # noqa: F811
    approved(w, config.NEEDED - 1)
    config.save_automerge(w.ops.cfg.home, None, "earned")
    w.ops.cfg.reload()
    t = w.task(workflow="simple")
    w.request_push(t)
    page = ui(f"#task/{t}")
    button(page.get_by_role("main"), "Merge into main").click()
    expect(page.get_by_text("Simple now automerges in app")).to_be_visible()
    dialog = workflows(page)
    expect(dialog.get_by_text("Automerges in app")).to_be_visible()
    button(dialog, "Close").click()
    t = w.task(workflow="simple")
    w.request_push(t)
    page.goto(f"{w.url}/#task/{t}")
    page.get_by_label("Your message").fill("Use a button.")
    button(page.get_by_role("main"), "Request changes").click()
    expect(page.get_by_text("Automerge is off for Simple in app")).to_be_visible()


def test_how_close_each_project_is(w, ui):  # noqa: F811
    approved(w, 4)
    approved(w, 2, project="website")
    dialog = workflows(ui())
    shared = dialog.get_by_role("group", name="Routine pushes", exact=True)
    button(dialog, "Steps of Simple").click()
    counts = dialog.get_by_role("region", name="Approvals of Simple").get_by_role("listitem")
    expect(counts.first).to_contain_text("app4 of 10 · asks you")
    button(shared, "When earned").click()
    expect(counts.first).to_have_text("app4 of 10")
    expect(counts.nth(1)).to_have_text("website2 of 10")
    button(shared, "Automerge").click()
    expect(counts.first).to_have_text("appAutomerges")
    assert w.ops.cfg.now.automerge is True


def test_a_project_that_differs(w, ui):  # noqa: F811
    page = ui()
    dialog = workflows(page)
    dialog.get_by_role("combobox", name="Different in one project").click()
    page.get_by_role("option", name="website").click()
    own = dialog.get_by_role("group", name="Routine pushes in website", exact=True)
    expect(button(own, "When earned")).to_have_attribute("aria-pressed", "true")
    button(own, "Automerge").click()
    expect(button(own, "Automerge")).to_have_attribute("aria-pressed", "true")
    assert w.ops.cfg.now.projects["website"].automerge is True
    button(dialog, "Same as all projects: website").click()
    expect(own).to_have_count(0)
    assert w.ops.cfg.now.projects["website"].automerge is None
