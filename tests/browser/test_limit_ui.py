"""The warning that a plan has no usage left, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, composer, ui, w  # noqa: F401

NOTICE = "Cursor’s plan had no usage left for {} just now. You can still start the task, or pick another model."


def notice(page, model):
    return page.get_by_text(NOTICE.format(model))


def test_the_task_page_warns_but_never_blocks(w, ui):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "m-lead")
    page = ui(f"#task/{t}")
    expect(notice(page, "m-lead")).to_be_visible()
    button(page, "Start").click()
    expect(notice(page, "m-lead")).to_have_count(0)
    assert w.runner.started


def test_another_model_has_no_warning(w, ui):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "claude-opus-5-6-low")
    page = ui(f"#task/{t}")
    expect(button(page, "Start")).to_be_visible()
    expect(page.get_by_text("no usage left")).to_have_count(0)
    with w.store.tx():
        w.ops.pick_lead(t, "cursor", "claude-opus-5-6-high")
    expect(notice(page, "claude-opus-5-6")).to_be_visible()  # every effort of it


def test_dismiss(w, ui):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "m-lead")
    page = ui(f"#task/{t}")
    button(page, "Dismiss").click()
    expect(notice(page, "m-lead")).to_have_count(0)
    assert w.store.limits() == []


def test_the_bar_warns_before_a_start(w, ui):  # noqa: F811
    w.store.add_limit("cursor", "m-lead")
    page = ui()
    bar = composer(page)
    page.keyboard.type("@app")
    page.keyboard.press("Enter")
    page.keyboard.type("Rework the footer")
    expect(notice(page, "m-lead")).to_be_visible()
    button(page, "Dismiss").click()
    expect(notice(page, "m-lead")).to_have_count(0)
    expect(bar.get_by_label("Search or describe a task")).to_be_focused()
    page.keyboard.press("Enter")
    expect(button(page, "Stop")).to_be_visible()
    assert w.runner.started
