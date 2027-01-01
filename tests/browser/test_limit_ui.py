"""The warning that a plan has no usage left, in a real browser."""

import re

import pytest
from playwright.sync_api import expect
from test_ui import button, composer, ui, w  # noqa: F401

NOTICE = "Cursor’s plan had no usage left for {} just now. You can still start the task."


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


@pytest.mark.browser_context_args(timezone_id="America/New_York")
def test_it_says_when_the_limit_resets(w, ui, page):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "m-lead", "2126-12-28T22:13:50Z")
    page.clock.set_fixed_time("2126-12-28T15:00:00Z")
    ui(f"#task/{t}")
    expect(page.get_by_text(re.compile(r"Its limit resets at 5:13\sPM\. You can"))).to_be_visible()
    page.clock.set_fixed_time("2126-12-27T15:00:00Z")
    page.reload()
    expect(page.get_by_text(re.compile(r"resets on Dec 28 at 5:13\sPM\."))).to_be_visible()


def test_another_model_has_no_warning(w, ui):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "claude-opus-5-6-low")
    page = ui(f"#task/{t}")
    expect(button(page, "Start")).to_be_visible()
    expect(page.get_by_text("no usage left")).to_have_count(0)
    with w.store.tx():
        w.ops.pick_lead(t, "cursor", "claude-opus-5-6-high")
    expect(notice(page, "claude-opus-5-6")).to_be_visible()  # every effort of it


def test_a_limit_of_the_whole_plan(w, ui):  # noqa: F811
    t = w.task(start=False)
    w.store.add_limit("cursor", "")
    page = ui(f"#task/{t}")
    said = page.get_by_text("Cursor’s plan had no usage left just now. You can still")
    expect(said).to_be_visible()
    button(page, "Dismiss").click()
    expect(said).to_have_count(0)
    assert w.store.limits() == []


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


def test_continue_a_stopped_task_on_another_agent(w, ui):  # noqa: F811
    t = w.task()
    w.stopped(t)
    page = ui(f"#task/{t}")
    button(page, "Continue on…").click()
    expect(page.get_by_role("menuitem")).to_have_count(2)  # not the one it stopped on
    page.get_by_role("menuitem", name="Codex").click()
    expect(page.get_by_text("Continued on Codex")).to_be_visible()
    expect(button(page, "Continue on…")).to_have_count(0)
    assert w.store.session(t)["agent"] == "codex" and len(w.runner.started) == 2


def test_an_agent_without_models_opens_its_settings(w, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr("cabana.config.STANDARD", {})
    t = w.task()
    w.stopped(t)
    page = ui()
    button(page, "Continue on…").click()
    page.get_by_role("menuitem", name="Codex Set up its models").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    assert len(w.runner.started) == 1


def test_a_failed_pipeline_has_no_continue_on(w, ui):  # noqa: F811
    w.failed(w.task())
    page = ui()
    expect(button(page, "Ask agent to fix")).to_be_visible()
    expect(button(page, "Continue on…")).to_have_count(0)
