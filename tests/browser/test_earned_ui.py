"""The offer to automerge a workflow, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, models_dialog, ui, w  # noqa: F401

from cabana import config
from cabana.store import now


def test_accept_the_offer_lose_it_and_remove_it(w, ui):  # noqa: F811
    for _ in range(config.NEEDED):
        q = w.request_push(w.task(workflow="simple"))
        w.store.set("item", q, state="answered", answer="Approved. https://x/1", answered_at=now())
    t = w.task(workflow="simple")
    w.request_push(t)
    page = ui(f"#task/{t}")
    offer = page.get_by_role("group", name="Automerge offer")
    expect(offer).to_contain_text("Automerge Simple in app from now on?")
    button(offer, "Automerge").click()
    expect(offer).to_have_count(0)
    expect(button(page.get_by_role("main"), "Merge into main")).to_be_visible()
    dialog = models_dialog(page)
    button(dialog, "Pushes").click()
    expect(dialog.get_by_text("Simple merges by itself")).to_be_visible()
    button(dialog, "Remove simple in app").click()
    expect(dialog.get_by_text("Simple merges by itself")).to_have_count(0)
    assert w.ops.cfg.now.projects["app"].automerge_workflows == []
    button(dialog, "Close").click()

    config.save_earned(w.ops.cfg.home, "app", "simple", True)
    w.ops.cfg.reload()
    page.get_by_label("Your message").fill("Use a button.")
    button(page.get_by_role("main"), "Request changes").click()
    expect(page.get_by_text("Automerge is off for Simple in app")).to_be_visible()
    assert w.ops.cfg.now.projects["app"].automerge_workflows == []


def test_turn_it_on_in_the_settings_after_the_last_approval(w, ui):  # noqa: F811
    for _ in range(config.NEEDED - 1):
        q = w.request_push(w.task(workflow="simple"))
        w.store.set("item", q, state="answered", answer="Approved. https://x/1", answered_at=now())
    t = w.task(workflow="simple")
    w.request_push(t)
    page = ui(f"#task/{t}")
    button(page.get_by_role("main"), "Merge into main").click()
    expect(page.get_by_text("Settings > Pushes can now automerge Simple in app")).to_be_visible()
    dialog = models_dialog(page)
    button(dialog, "Pushes").click()
    expect(dialog.get_by_text("Simple: 10 approved in a row")).to_be_visible()
    button(dialog, "Automerge simple in app").click()
    expect(dialog.get_by_text("Simple merges by itself")).to_be_visible()
    assert w.ops.cfg.now.projects["app"].automerge_workflows == ["simple"]
