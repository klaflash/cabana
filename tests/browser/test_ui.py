"""The UI in a real browser. Everything is found by role, label or visible text, so the tests hold
for any markup. CABANA_STATIC serves the page from another folder."""

import functools
import json
import os
import plistlib
import re
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import sh
from playwright.sync_api import Error, expect
from server import BAR, DOTS, PR, World, ago, new_computer

from cabana import config, notify, onboard, robot, update
from cabana.config import REPO
from cabana.runner.base import Cost, SessionStatus
from cabana.web import app as web

expect.set_options(timeout=4000)


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.use_fakes(lambda *a: monkeypatch.setattr(*a))
    monkeypatch.setattr(web, "STREAM_SECONDS", 0.03)
    world.serve()
    yield world
    if world.sock:
        world.stop()
    world.store.db.close()


@pytest.fixture
def ui(w, page):
    """Opens a page. Afterwards nothing may have failed or been blocked."""
    problems = []
    page.on("pageerror", lambda e: problems.append(str(e)))
    page.on(
        "console",
        lambda m: problems.append(m.text) if "Content Security Policy" in m.text else None,
    )
    page.set_default_timeout(4000)
    # No test asks a real site for its icon.
    page.route(
        re.compile(r"^https?://(?!127\.0\.0\.1|localhost).*/favicon\.ico$"), lambda r: r.abort()
    )

    def go(hash=""):
        page.goto(f"{w.url}/{hash}")
        expect(page.get_by_label("Search or describe a task")).to_be_visible()
        return page

    yield go
    page.goto("about:blank")  # ends the stream, so the server can stop
    assert problems == []


def test_page_can_be_added_to_the_dock(w, ui):
    page = ui()
    manifest = page.locator("link[rel=manifest]").get_attribute("href")
    # The page's own rules apply to the manifest, but not to these requests.
    assert "manifest-src 'self'" in page.request.get(w.url).headers["content-security-policy"]
    app = page.request.get(f"{w.url}{manifest}").json()
    assert (app["display"], app["start_url"]) == ("standalone", "/")
    icon = page.request.get(f"{w.url}{app['icons'][0]['src']}")
    assert icon.ok and icon.headers["content-type"] == "image/png"


def card(page, title):
    """A card's header on the queue. Opens and closes it."""
    return page.get_by_role("main").get_by_role("button", name=re.compile(re.escape(title)))


def opened(page, title):
    expect(card(page, title)).to_have_attribute("aria-expanded", "true")


def shut(page, title):
    expect(card(page, title)).to_have_attribute("aria-expanded", "false")


def option(page, label):
    return page.get_by_role("radio", name=re.compile(label))


def button(page, name):
    return page.get_by_role("button", name=name, exact=True)


def task_menu(page):
    button(page, "More task actions").click()
    menu = page.get_by_role("menu")
    expect(menu).to_be_visible()
    return menu


def side(page):
    return page.get_by_role("complementary")


def dock(page):
    """The sidebar, opened by the pointer."""
    side(page).hover()
    expect(side(page)).to_have_css("width", "300px")
    return side(page)


def heading(page, name):
    return page.get_by_role("heading", name=name, exact=True)


def focused(page, locator):
    expect(locator).to_be_focused()


# queue


def three(w):
    return [w.ask(w.task(n, n), f"{n} question?") for n in ("One", "Two", "Three")]


def test_first_item_opens_and_the_next_follows_an_answer(w, ui):
    first, *_ = three(w)
    page = ui()
    expect(heading(page, "Queue")).to_be_visible()
    opened(page, "One question?")
    shut(page, "Two question?")
    expect(page).to_have_title("(3) Cabana")
    button(page, "Go with SQLite").click()
    expect(page.get_by_text("Answer saved")).to_be_visible()
    expect(card(page, "One question?")).to_have_count(0)
    opened(page, "Two question?")
    assert w.store.item(first)["answer"].startswith("a. SQLite")


def test_the_last_item_answered_opens_the_one_before(w, ui):
    three(w)
    page = ui()
    card(page, "Three question?").click()
    opened(page, "Three question?")
    button(page, "Go with SQLite").click()
    opened(page, "Two question?")


def test_a_closed_card_stays_closed(w, ui):
    three(w)
    page = ui()
    card(page, "One question?").click()
    shut(page, "One question?")
    w.ask(w.task("Four", "Four"), "Four question?")
    shut(page, "Four question?")
    shut(page, "One question?")


def test_keys_move_through_the_queue(w, ui):
    three(w)
    page = ui()
    opened(page, "One question?")
    for key, title in [
        ("k", "One"),
        ("j", "Two"),
        ("j", "Three"),
        ("j", "Three"),
        ("k", "Two"),
        ("k", "One"),
    ]:
        page.keyboard.press(key)
        opened(page, f"{title} question?")
        expect(page.get_by_role("radio")).to_have_count(2)


def press(page, *keys):
    for key in keys:
        page.keyboard.press(key)


def test_arrows_go_from_the_search_to_the_sidebar_and_approve(w, ui):
    q = w.request_push(w.task())
    other = w.request_push(w.task("Two", "Two"), title="feat: two")
    page = ui("#links")
    press(page, "Meta+k", "Escape", "ArrowLeft")
    focused(page, side(page).get_by_role("link", name="Links"))
    press(page, "ArrowUp")
    focused(page, side(page).get_by_role("link", name="Completed"))
    press(page, "ArrowUp", "Enter")
    focused(page, card(page, "add login"))
    opened(page, "add login")
    press(page, "ArrowRight")
    focused(page, button(page, "Approve and merge"))
    press(page, "Enter")
    focused(page, card(page, "two"))
    opened(page, "two")
    assert w.store.item(q)["state"] != "open"
    press(page, "Enter")  # one too many only folds the next card
    shut(page, "two")
    assert w.store.item(other)["state"] == "open"


def test_down_goes_through_a_card_and_then_to_the_next(w, ui):
    first, *_ = three(w)
    page = ui()
    press(page, "ArrowDown")
    focused(page, card(page, "One question?"))
    press(page, "ArrowDown")
    focused(page, option(page, "SQLite"))
    press(page, "ArrowDown")
    focused(page, option(page, "Postgres"))
    press(page, "ArrowDown")
    box = page.get_by_label("Your message")
    focused(page, box)
    page.keyboard.type("ab")
    press(page, "ArrowLeft", "ArrowDown")  # to the end of the text
    focused(page, box)
    press(page, "Backspace", "Backspace", "ArrowRight")
    focused(page, box)
    press(page, "ArrowDown")
    focused(page, button(page, "Go with SQLite"))
    press(page, "ArrowLeft")
    focused(page, button(page, "Show me a mockup"))
    press(page, "ArrowDown")
    focused(page, card(page, "Two question?"))
    opened(page, "Two question?")
    press(page, "ArrowUp", "ArrowUp")
    focused(page, card(page, "One question?"))
    press(page, "ArrowDown", "ArrowDown", "Enter")
    focused(page, button(page, "Go with Postgres"))
    assert w.store.item(first)["state"] == "open"
    press(page, "Enter")
    focused(page, card(page, "Two question?"))
    assert w.store.item(first)["answer"] == "b. Postgres: About b"


def test_a_long_card_scrolls_before_it_moves_on(w, ui, page):
    page.set_viewport_size({"width": 600, "height": 420})
    tall = "<div style='height:600px'>Look</div>"
    w.ask(w.task(), visuals=(tall, tall))
    page = ui()
    expect(page.locator("iframe")).to_have_count(2)
    press(page, "ArrowDown")
    page.wait_for_timeout(300)  # the pictures get their height
    for name in ("SQLite", "Postgres"):
        before = page.evaluate("document.querySelector('#main').scrollTop")
        press(page, "ArrowDown")
        expect(option(page, name)).not_to_be_focused()
        page.wait_for_function(
            "was => document.querySelector('#main').scrollTop > was + 50", arg=before
        )
        for _ in range(12):
            page.wait_for_timeout(250)
            if option(page, name).evaluate("e => e === document.activeElement"):
                break
            press(page, "ArrowDown")
        focused(page, option(page, name))
        expect(option(page, name)).to_be_in_viewport()


def test_arrows_move_through_the_sidebar(w, ui):
    w.task()
    w.task("Later", "Later", start=False)
    page = ui()
    bar = side(page)
    press(page, "ArrowLeft", "ArrowDown", "ArrowDown", "ArrowDown")
    focused(page, button(bar, "Active"))
    press(page, "ArrowRight", "ArrowRight", "Enter")
    focused(page, button(bar, "Backlog"))
    press(page, "ArrowDown")
    fold = bar.get_by_role("button", name=re.compile("^app"))
    focused(page, fold)
    press(page, "ArrowRight")
    focused(page, bar.get_by_role("button", name="Search app"))
    press(page, "ArrowLeft", "Enter")
    expect(fold).to_have_attribute("aria-expanded", "false")
    press(page, "Enter", "ArrowDown", "Enter")
    expect(heading(page, "Later")).to_be_visible()
    press(page, "ArrowDown")
    focused(page, button(page, "Start"))
    press(page, "ArrowUp")
    focused(page, button(page, "More task actions"))
    press(page, "ArrowDown")
    focused(page, button(page, "Start"))
    main = page.get_by_role("main")
    for label in ("Lead model", "Agent for this task", "Workflow", "Schedule"):
        press(page, "ArrowLeft")
        focused(page, main.get_by_label(label, exact=True))
    press(page, "ArrowLeft")
    focused(page, bar.get_by_role("link", name="Later, not started"))


def test_enter_stays_in_the_sidebar_without_a_card(w, ui):
    w.completed("Old app", days=9)
    w.completed("Site", "website", days=2)
    page = ui()
    bar = side(page)
    press(page, "ArrowLeft", "Enter", "ArrowDown")
    focused(page, bar.get_by_role("link", name="Completed"))
    press(page, "Enter")
    expect(heading(page, "Completed")).to_be_visible()
    focused(page, bar.get_by_role("link", name="Completed"))
    press(page, "ArrowDown")
    focused(page, bar.get_by_role("link", name="Links"))
    press(page, "ArrowRight")
    focused(page, page.get_by_role("tab", name="All"))


def test_the_page_stays_put_at_the_end_of_the_sidebar(w, ui):
    for n in range(40):
        w.completed(f"Finished {n:02}", hours=n + 1)
    page = ui("#completed")
    press(page, "ArrowLeft", *["ArrowDown"] * 8)
    focused(page, button(side(page), "Settings"))
    page.wait_for_timeout(300)
    assert page.evaluate("document.querySelector('#main').scrollTop") == 0


def test_arrows_follow_options_side_by_side(w, ui, page):
    page.set_viewport_size({"width": 1300, "height": 900})
    w.ask(w.task(), labels=("Red", "Blue", "Green", "Pink"), visuals=("<p>x</p>",) * 4)
    page = ui()
    expect(page.locator("iframe")).to_have_count(4)
    press(page, "ArrowDown", "ArrowDown")
    focused(page, option(page, "Red"))
    press(page, "ArrowRight")
    focused(page, option(page, "Blue"))
    press(page, "ArrowDown", "ArrowDown")  # its link, then the option below
    focused(page, option(page, "Pink"))
    press(page, "ArrowLeft")
    focused(page, option(page, "Green"))
    press(page, "ArrowUp")
    focused(page, option(page, "Red"))
    press(page, "ArrowRight", "ArrowRight")
    focused(page, button(page, "Go with Red"))


def test_arrows_open_the_sidebar_of_a_narrow_window(w, ui, page):
    page.set_viewport_size({"width": 400, "height": 700})
    w.ask(w.task())
    page = ui()
    press(page, "ArrowLeft")
    focused(page, side(page).get_by_role("link", name="Queue"))
    press(page, "ArrowRight")
    expect(side(page)).not_to_be_visible()
    focused(page, card(page, "Which store?"))
    press(page, "ArrowLeft", "ArrowDown", "Enter")
    expect(heading(page, "Completed")).to_be_visible()
    expect(side(page)).not_to_be_visible()
    press(page, "ArrowLeft")
    focused(page, side(page).get_by_role("link", name="Completed"))


def test_arrows_move_through_tabs_and_rows(w, ui):
    w.completed("Old app", days=9)
    w.completed("Site", "website", days=2)
    page = ui("#completed")
    press(page, "ArrowDown")
    focused(page, page.get_by_role("tab", name="All"))
    press(page, "ArrowRight")
    focused(page, page.get_by_role("tab", name="website"))
    press(page, "ArrowDown")
    focused(page, row(page, "Site"))
    press(page, "ArrowUp")
    focused(page, page.get_by_role("tab", name="website"))
    press(page, "ArrowLeft")
    focused(page, page.get_by_role("tab", name="All"))
    press(page, "ArrowLeft")
    focused(page, side(page).get_by_role("link", name="Completed"))


def test_arrows_and_enter_work_in_dialogs(w, ui):
    task = w.task()
    page = ui(f"#task/{task}")
    task_menu(page).get_by_role("menuitem", name="Close chat").click()
    dialog = page.get_by_role("dialog")
    focused(page, dialog.get_by_role("radio", name="Keep task as is"))
    press(page, "ArrowDown", "Enter")
    expect(dialog.get_by_role("radio", name="Waiting")).to_be_checked()
    press(page, "ArrowDown")
    focused(page, dialog.get_by_role("radio", name="Blocked"))
    expect(dialog.get_by_role("radio", name="Waiting")).to_be_checked()
    press(page, "ArrowDown")
    page.keyboard.type("Vendor")
    press(page, "ArrowDown", "ArrowDown")
    focused(page, button(dialog, "Close chat"))
    press(page, "ArrowLeft")
    focused(page, button(dialog, "Cancel"))
    press(page, "ArrowRight", "Enter")
    expect(dialog).to_have_count(0)
    expect(page.get_by_text("Chat closed", exact=True).first).to_be_visible()


def test_arrows_move_through_the_settings(w, ui):
    w.task()
    page = ui()
    press(page, "ArrowLeft", "ArrowUp")
    side(page).get_by_role("button", name="Settings").focus()
    press(page, "Enter")
    dialog = page.get_by_role("dialog")
    focused(page, button(dialog, "Models"))
    expect(dialog.get_by_label("Settings for")).to_be_visible()
    press(page, "ArrowRight")
    focused(page, dialog.get_by_role("combobox", name="Settings for"))
    press(page, "ArrowDown")
    focused(page, dialog.get_by_role("combobox", name="Default agent"))
    press(page, "Enter")
    expect(page.get_by_role("option", name="Codex")).to_be_visible()
    press(page, "ArrowDown", "Escape")
    focused(page, dialog.get_by_role("combobox", name="Default agent"))
    press(page, "ArrowDown")
    focused(page, models_tab(dialog, "Cursor"))
    press(page, "ArrowLeft", *["ArrowDown"] * 4, "Enter", "ArrowRight")
    focused(page, dialog.get_by_role("group", name="Theme").locator("[aria-pressed=true]"))


def test_arrows_reach_the_buttons_of_the_search(w, ui):
    w.task()
    page = ui()
    press(page, "Meta+k", "ArrowRight", "ArrowRight")
    focused(page, button(page, "Project"))
    press(page, "ArrowRight", "ArrowUp")
    focused(page, page.get_by_label("Search or describe a task"))


def test_control_keys_select_and_clear_the_text_of_the_search(w, ui):
    w.task()
    page = ui()
    box = page.get_by_label("Search or describe a task")
    press(page, "Meta+k", "Control+c")
    focused(page, box)
    page.keyboard.type("Fix the footer")
    press(page, "Control+a")
    assert page.evaluate("getSelection().toString()") == "Fix the footer"
    page.keyboard.type("Fix the header")
    expect(box).to_have_value("Fix the header")
    press(page, "ArrowLeft", "Control+c")
    expect(box).to_have_value("")
    focused(page, box)


def test_control_keys_work_in_the_other_text_boxes(w, ui):
    w.ask(w.task())
    t = w.store.new_task("Fix the footer", "app")
    page = ui()

    def check(box):
        box.fill("half an answer")
        press(page, "Control+a")
        page.keyboard.type("Something else")
        expect(box).to_have_value("Something else")
        press(page, "ArrowLeft", "Control+c")
        expect(box).to_have_value("")
        focused(page, box)

    check(page.get_by_label("Your message"))
    page.goto(f"{w.url}/#task/{t}")
    button(page, "Edit").click()
    check(page.get_by_label("Task description"))


def test_empty_queue(w, ui):
    w.working(w.task())
    page = ui()
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    expect(page.locator('[data-sketch="working"]')).to_be_visible()
    expect(page.get_by_role("paragraph").filter(has_text="1 working")).to_be_visible()
    expect(page).to_have_title("Cabana")
    w.ask(1)
    opened(page, "Which store?")
    expect(page.locator("[data-sketch]")).to_have_count(0)


def test_no_tasks_yet(w, ui):
    page = ui()
    expect(heading(page, "No tasks yet…")).to_be_visible()
    expect(page.locator('[data-sketch="new"]')).to_be_visible()
    expect(page.get_by_label("Search or describe a task")).to_be_visible()


def test_idle_queue_counts_only_the_backlog(w, ui):
    w.ops.close(w.task("Vendor", "Vendor", start=False), "waiting", "vendor")
    page = ui()
    expect(page.locator('[data-sketch="idle"]')).to_be_visible()
    expect(page.get_by_text("0 in backlog")).to_have_count(0)
    w.task("Later", "Later", start=False)
    expect(page.get_by_text("1 in backlog", exact=True)).to_be_visible()
    w.working(w.task())
    expect(page.locator('[data-sketch="working"]')).to_be_visible()
    expect(page.get_by_text("1 in backlog")).to_have_count(0)
    w.working(w.task("Second", "Second"))
    expect(page.locator('[data-sketch="team"]')).to_be_visible()
    expect(page.get_by_role("paragraph").filter(has_text="2 working")).to_be_visible()


def test_sketch_respects_reduced_motion(w, ui, page):
    page.emulate_media(reduced_motion="reduce")
    w.working(w.task())
    ui()
    sketch = page.locator('[data-sketch="working"]')
    expect(sketch).to_be_visible()
    still = sketch.inner_html()
    page.emulate_media(reduced_motion="no-preference")
    page.wait_for_function(
        "still => document.querySelector('[data-sketch]').innerHTML !== still", arg=still
    )
    page.emulate_media(reduced_motion="reduce")
    page.wait_for_function(
        "still => document.querySelector('[data-sketch]').innerHTML === still", arg=still
    )


# decisions


def test_answered_cards_can_be_read_again(w, ui):
    t = w.task()
    q = w.ask(t, visuals=("<p>one</p>", "<p>two</p>"))
    w.ops.followup(q, "Is it fast?")
    w.ops.reply(q, "Fast enough.")
    w.ops.answer(q, "b")
    w.ops.approve(w.request_push(t))
    w.ops.done(t, force=True)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    main.get_by_role("button", name="Which store?").click()
    chosen = main.get_by_role("listitem").and_(main.locator("[aria-current=true]"))
    expect(chosen).to_contain_text("Postgres")
    expect(main.get_by_text("Is it fast?")).to_be_visible()
    expect(main.get_by_text("Fast enough.")).to_be_visible()
    expect(main.locator("iframe")).to_have_count(2)
    expect(main.get_by_text("Adds a login page.")).to_be_visible()  # the newest starts open
    expect(main.get_by_text("Tests passed")).to_be_visible()
    for gone in ("Approve and merge", "Go with Postgres", "Ask"):
        expect(button(main, gone)).to_have_count(0)
    expect(main.get_by_role("radio")).to_have_count(0)


def test_one_task_menu_above_multiple_cards_on_a_phone(w, ui, page):
    t = w.task(name="Deploy the login page")
    w.stopped(t)
    w.store.add_item(t, "reminder", "Try again", "Ready?")
    page.set_viewport_size({"width": 320, "height": 700})
    ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_role("heading", level=1)).to_have_count(2)
    trigger = button(main, "More task actions")
    expect(trigger).to_have_count(1)
    name = main.get_by_text("app / Deploy the login page").first
    expect(name).to_be_visible()
    box, dots = name.bounding_box(), trigger.bounding_box()
    assert box["height"] == 20
    assert box["x"] + box["width"] < dots["x"]
    assert dots["y"] <= box["y"] < dots["y"] + dots["height"]


def test_task_menu_keys_leave_the_decision_alone(w, ui):
    t = w.task()
    w.ask(t)
    page = ui(f"#task/{t}")
    trigger = button(page, "More task actions")
    trigger.focus()
    press(page, "Enter")
    focused(page, page.get_by_role("menuitem", name="Copy chat path"))
    press(page, "b", "Escape")
    focused(page, trigger)
    expect(option(page, "SQLite")).to_be_checked()


def test_option_keys_pick_and_enter_sends_only_a_pick(w, ui):
    q = w.ask(w.task())
    page = ui()
    opened(page, "Which store?")
    expect(option(page, "SQLite")).to_contain_text("Recommended")
    expect(option(page, "SQLite")).to_be_checked()
    page.keyboard.press("Enter")
    page.keyboard.press("b")
    expect(option(page, "Postgres")).to_be_checked()
    expect(button(page, "Go with Postgres")).to_be_visible()
    page.keyboard.press("b")
    expect(option(page, "SQLite")).to_be_checked()  # back to the recommended one
    page.keyboard.press("Enter")
    expect(button(page, "Go with SQLite")).to_be_enabled()
    assert w.store.item(q)["state"] == "open"
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.item(q)["answer"] == "b. Postgres: About b"


def test_an_option_can_be_clicked_or_picked_with_space(w, ui):
    q = w.ask(w.task())
    page = ui()
    option(page, "Postgres").click()
    expect(option(page, "Postgres")).to_be_checked()
    option(page, "SQLite").focus()
    page.keyboard.press("Space")
    expect(option(page, "SQLite")).to_be_checked()
    expect(option(page, "Postgres")).not_to_be_checked()
    page.keyboard.press("Enter")
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.item(q)["answer"] == "a. SQLite: About a"


def test_own_answer(w, ui):
    q = w.ask(w.task())
    page = ui()
    page.get_by_label("Your message").click()
    box = page.get_by_label("Your message")
    focused(page, box)
    box.fill("Use files")
    expect(option(page, "SQLite")).not_to_be_checked()
    button(page, "Answer and continue").click()
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.item(q)["answer"] == "Use files"


def test_answer_with_an_option_and_a_note(w, ui):
    q = w.ask(w.task())
    page = ui()
    option(page, "Postgres").click()
    page.keyboard.press("/")
    page.keyboard.type("but small b")
    expect(page.get_by_label("Your message")).to_have_value("but small b")
    page.keyboard.press("Meta+Enter")
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.item(q)["answer"] == "b. Postgres: About b\n\nbut small b"


def test_followup_thread(w, ui):
    q = w.ask(w.task())
    page = ui()
    page.keyboard.press("/")
    page.keyboard.type("Why not")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("files?")
    page.keyboard.press("Enter")
    box = page.get_by_label("Your message")
    expect(box).to_have_value("")
    expect(page.get_by_text("Why not files?")).to_be_visible()
    expect(page.get_by_text("Sends when the agent is free")).to_be_visible()
    w.sup.tick()
    expect(page.get_by_role("main").get_by_text("Replying", exact=True)).to_be_visible()
    w.ops.reply(q, "Files are **slow**.")
    expect(page.get_by_role("main").locator("strong", has_text="slow")).to_be_visible()
    expect(page.get_by_role("main").get_by_text("Replying", exact=True)).to_have_count(0)
    assert [m["body"] for m in w.store.thread(q)] == ["Why not\nfiles?", "Files are **slow**."]


def test_a_card_links_to_its_task(w, ui):
    t = w.task(body="All of it.")
    w.ask(t, brief="Pick **one**.")
    page = ui()
    title = card(page, "Which store?").locator("span").first
    assert title.evaluate("e => getComputedStyle(e).color") == heading(page, "Queue").evaluate(
        "e => getComputedStyle(e).color"
    )
    page.get_by_role("main").get_by_role("link", name="app / Login").click()
    expect(page).to_have_url(re.compile(f"#task/{t}$"))
    main = page.get_by_role("main")
    expect(main.get_by_text("Half done.")).to_be_visible()
    expect(main.get_by_text("All of it.")).to_have_count(0)
    button(page, "Original brief").click()
    expect(main.get_by_text("All of it.")).to_be_visible()


def test_quick_questions(w, ui):
    q = w.ask(w.task())
    page = ui()
    button(page, "Show me a mockup").click()
    expect(page.get_by_text("Sends when the agent is free")).to_be_visible()
    assert w.store.thread(q)[0]["body"] == "Show me a mockup"


def test_clearing_the_field_brings_the_questions_back(w, ui):
    w.ask(w.task())
    page = ui()
    box = page.get_by_label("Your message")
    low = box.bounding_box()["height"]
    assert low < 45  # one line
    box.click()
    expect(button(page, "Show me a mockup")).to_be_visible()  # only typing swaps the buttons
    page.keyboard.type("a")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("b")
    expect(button(page, "Show me a mockup")).to_have_count(0)
    expect(button(page, "Ask")).to_be_visible()
    assert box.bounding_box()["height"] > low
    box.fill("")
    expect(button(page, "Show me a mockup")).to_be_visible()
    expect(button(page, "Go with SQLite")).to_be_visible()
    assert box.bounding_box()["height"] == low
    left = button(page, "Show me a mockup").bounding_box()["x"]
    assert 0 < left - box.locator("..").bounding_box()["x"] < 12  # inside the round corner


def select(page, text):
    """Double-click a word, like a person would."""
    page.get_by_role("main").get_by_text(text, exact=True).dblclick()
    return page.get_by_role("toolbar", name="Selected text")


def test_explain_selected_text(w, ui):
    q = w.ask(w.task())
    page = ui()
    bar = select(page, "one")
    button(bar, "Explain").click()
    expect(page.get_by_text("> one")).to_be_visible()
    expect(bar).to_have_count(0)
    [m] = w.store.thread(q)
    assert (m["kind"], m["body"]) == ("followup", "Explain this:\n\n> one")


def test_ask_about_selected_text(w, ui):
    q = w.ask(w.task())
    page = ui()
    page.get_by_label("Your message").click()
    page.keyboard.type("Hm.")
    button(select(page, "one"), "Ask about this").click()
    page.keyboard.type("Why?")
    expect(page.get_by_label("Your message")).to_have_value("Hm.\n\n> one\n\nWhy?")
    page.keyboard.press("Enter")
    expect(page.get_by_label("Your message")).to_have_value("")
    assert w.store.thread(q)[0]["body"] == "Hm.\n\n> one\n\nWhy?"


def test_selection_bar_goes_away_and_ignores_other_text(w, ui):
    w.ask(w.task())
    page = ui()
    bar = select(page, "one")
    expect(bar).to_be_visible()
    heading(page, "Queue").click()
    expect(bar).to_have_count(0)
    heading(page, "Queue").dblclick()
    page.wait_for_timeout(100)
    expect(bar).to_have_count(0)


def test_undelivered_followup_shows_why(w, ui):
    q = w.ask(w.task())
    w.ops.followup(q, "Why?")
    w.runner.down = True
    w.store.set("message", w.store.pending()[0]["id"], error="the runner is down")
    page = ui()
    expect(page.get_by_role("main").get_by_text("Not delivered, retrying")).to_be_visible()
    expect(page.get_by_text("the runner is down")).to_be_visible()


# pushes


def test_push_facts_and_approve(w, ui):
    t = w.task()
    w.store.event(t, "decided", "Used the old form")
    w.request_push(t, risks=["Signs everyone out"])
    page = ui()
    main = page.get_by_role("main")
    facts = ("Tests passed", "Lint passed", "3 files, +40 −2")
    for text in (*facts, "Signs everyone out", "R1", "Used the old form", "D1"):
        # a commit hash can contain "d1"
        expect(main.get_by_text(text, exact=text == "D1")).to_be_visible()
    button(page, "Approve and merge").click()
    expect(page.get_by_text("Pushed, merges when checks pass")).to_be_visible()
    assert w.store.task(t)["pr_url"] == PR


def test_merge_review_on_the_task_page(w, ui):
    t = w.task(automerge=False)
    w.request_push(t, local="release/next", before_merge="Check the local build.")
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text(f"app / Login · T{t}")).to_be_visible()
    expect(main.get_by_text("Reason for review")).to_have_count(0)
    expect(main.get_by_text("Check the local build.")).to_be_visible()
    expect(main.get_by_text("Merges into local", exact=False)).to_have_count(0)
    merge = button(main, "Merge into release/next")
    expect(merge).to_be_visible()
    row = main.locator("[data-row]").filter(has_text="Merge into release/next")
    expect(row.get_by_text("Tests passed")).to_be_visible()
    expect(row.get_by_text("3 files, +40 −2")).to_be_visible()
    expect(button(main, "Request preview")).to_be_visible()
    draft = main.get_by_label("Your message")
    height = draft.bounding_box()["height"]
    draft.fill("First line\nSecond line\nThird line")
    expect(merge).to_be_disabled()
    assert draft.bounding_box()["height"] > height
    expect(button(main, "Request changes")).to_be_visible()
    draft.fill("")
    expect(merge).to_be_enabled()


def test_merge_review_menu(w, ui):
    t = w.task()
    projects = w.ops.cfg.projects
    projects["website"] = replace(projects["website"], base="release/next")
    w.request_push(t, repo="website")
    page = ui(f"#task/{t}")
    expect(button(page, "Merge into release/next")).to_be_visible()
    trigger = button(page, "More task actions")
    trigger.focus()
    press(page, "Enter")
    menu = page.get_by_role("menu")
    expect(menu.get_by_text(re.compile("^Commit "))).to_be_visible()
    first = menu.get_by_role("menuitem", name="Copy chat path")
    focused(page, first)
    press(page, "End")
    cancel = menu.get_by_role("menuitem", name="Cancel task")
    focused(page, cancel)
    expect(cancel).to_have_css("outline-style", "solid")
    expect(cancel).to_have_css("outline-width", "2px")
    press(page, "ArrowUp")
    focused(page, menu.get_by_role("menuitem", name="Close chat"))
    press(page, "Escape")
    focused(page, trigger)
    trigger.click()
    cancel.click()
    expect(button(page.get_by_role("dialog"), "Cancel task")).to_be_visible()


def test_merge_review_with_remote_steps(w, ui):
    t = w.task()
    w.request_push(t, before_merge="Run the migration.", checks=[])
    page = ui(f"#task/{t}")
    expect(page.get_by_text("No tests configured")).to_be_visible()
    expect(page.get_by_text("Run the migration.")).to_be_visible()
    button(page, "Push and open PR").click()
    expect(page.get_by_text("Pushed, PR open")).to_be_visible()


@pytest.mark.parametrize(
    ("local", "label"), [(None, "Also in the description"), ("main", "Also in the commit message")]
)
def test_the_extra_text_shows_when_opened(w, ui, local, label):
    t = w.task()
    w.request_push(t, local=local, description_extra="Ticket: ABC-12\n<!-- template -->")
    for place in ("", f"#task/{t}"):
        page = ui(place)
        text = page.get_by_text("Ticket: ABC-12")
        expect(page.get_by_text("Adds a login page.").first).to_be_visible()
        expect(text).to_have_count(0)
        button(page, label).click()
        expect(text).to_contain_text("<!-- template -->")  # as it is, not rendered


def test_only_the_decided_list_is_hidden_when_empty(w, ui):
    w.ask(w.task())
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("RisksNone", exact=True)).to_be_visible()
    expect(main.get_by_text("Decided without you")).to_have_count(0)


def test_a_major_risk_stands_out(w, ui):
    w.request_push(w.task(), risks=["Opens all tasks", "Slow"], major=["R1"])
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_role("listitem").filter(has_text="Major")).to_have_text(
        "R1Opens all tasksMajor"
    )
    button(page, "Approve and merge").click()
    expect(page.get_by_text("Pushed, merges when checks pass")).to_be_visible()
    w.ask(w.task(), risks=["Slow"])
    page = ui()
    expect(button(page, "Go with SQLite")).to_be_visible()
    expect(main.get_by_text("Major")).to_have_count(0)


def proven(n, result, **more):
    about = {"n": n, "from": "task", "asked": f"Wish {n}", "result": result}
    return about | {"evidence": f"Output {n}", "screenshot": None} | more


def test_a_push_shows_what_the_verifier_found(w, ui):
    t = w.task()
    shot = f"Q{w.store.db.execute('SELECT coalesce(max(id), 0) + 1 FROM item').fetchone()[0]}-proof-4.png"
    folder = w.ops.cfg.home / "files" / f"T{t}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / shot).write_bytes((REPO / "ui/public/icon.png").read_bytes())
    items = [
        proven(1, "fail", evidence="<b>0 wk</b>"),
        proven(2, "untested"),
        proven(3, "yours", **{"from": "M4"}),
        proven(4, "pass", **{"from": "Q31"}, screenshot=shot),
    ]
    w.request_push(t, proof={"items": items})
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text("1 of 4 confirmed")).to_be_visible()
    expect(main.get_by_text("<b>0 wk</b>")).to_be_visible()  # output is never HTML
    for says in ("Task, Failed", "Task, Not tested", "Your message, For you to check"):
        expect(main.get_by_text(says)).to_be_visible()
    expect(main.get_by_text("Wish 4")).to_have_count(0)  # passed, so folded into the count
    main.get_by_role("button", name="1 of 4 confirmed").click()
    expect(main.get_by_text("Output 4")).to_have_count(0)
    main.get_by_role("button", name="Wish 4 Q31, Passed").click()
    expect(main.get_by_text("Output 4")).to_be_visible()
    picture = main.get_by_role("img", name="Screenshot: Wish 4")
    expect(picture).to_be_visible()
    assert picture.evaluate("e => e.decode().then(() => e.naturalWidth)") > 0


def test_a_push_says_when_the_verifier_did_not_finish(w, ui):
    problem = "The verifier did not finish, so nothing was checked"
    w.request_push(w.task(), proof={"items": [], "problem": problem})
    expect(ui().get_by_role("main").get_by_text(problem)).to_be_visible()


def test_push_without_tests_and_with_steps(w, ui):
    w.request_push(w.task(), checks=[], files=1, before_merge="Run `migrate` first.")
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("No tests configured")).to_be_visible()
    expect(main.get_by_text("1 file, +40 −2")).to_be_visible()
    expect(main.get_by_text("Do this before merging")).to_be_visible()
    expect(main.locator("code", has_text="migrate")).to_be_visible()
    button(page, "Approve and push").click()
    expect(page.get_by_text("Pushed, PR open")).to_be_visible()


def test_failed_push_can_be_retried(w, ui):
    w.request_push(w.task())
    w.forge.error = "remote said no"
    page = ui()
    button(page, "Approve and merge").click()
    expect(page.get_by_role("main").get_by_text("remote said no")).to_be_visible()
    expect(page.get_by_role("main").get_by_text("Push failed")).to_be_visible()
    w.forge.error = None
    button(page, "Retry push").click()
    expect(page.get_by_text("Pushed, merges when checks pass")).to_be_visible()


def test_merge_without_a_remote(w, ui):
    for args in (["remote", "remove", "origin"], ["config", "user.name", "t"]):
        sh("git", *args, cwd=w.repo)
    sh("git", "config", "user.email", "t@example.com", cwd=w.repo)
    (w.repo / "notes").write_text("one")
    sh("git", "add", "notes", cwd=w.repo)
    sh("git", "commit", "-m", "notes", cwd=w.repo)
    t = w.task()
    q = w.request_push(t, local="main", before_merge="Run `migrate` first.")
    branch, tree = w.store.task(t)["branch"], w.folder / "tree"
    sh("git", "worktree", "add", str(tree), branch, cwd=w.repo)
    (tree / "login").write_text("x")
    sh("git", "add", "login", cwd=tree)
    sh("git", "commit", "-m", "login", cwd=tree)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tree, text=True).strip()
    payload = json.loads(w.store.item(q)["payload"]) | {"commit": commit}
    w.store.set("item", q, payload=json.dumps(payload))
    (w.repo / "notes").write_text("mine")
    page = ui()
    main = page.get_by_role("main")
    for text in ("Approve merge", "Merges into local main", "Do this before you approve"):
        expect(main.get_by_text(text, exact=True)).to_be_visible()
    button(page, "Approve and merge").click()
    expect(main.get_by_text("Merge failed", exact=True)).to_be_visible()
    expect(main.get_by_text("main has uncommitted changes in")).to_be_visible()
    assert (w.repo / "notes").read_text() == "mine"
    sh("git", "checkout", "notes", cwd=w.repo)
    button(page, "Retry merge").click()
    expect(page.get_by_text("Merged into main, task done")).to_be_visible()
    assert (w.repo / "login").exists() and w.store.task(t)["state"] == "done"
    ui(f"#task/{t}")
    expect(main.get_by_text("Approved", exact=True)).to_be_visible()
    expect(main.get_by_text(re.compile("^Merged into main as "))).to_have_count(2)


def test_failed_pull_request_can_be_retried(w, ui):
    w.request_push(w.task(), pushed=True, error="no PR")
    page = ui()
    expect(page.get_by_role("main").get_by_text("PR failed")).to_be_visible()
    button(page, "Retry PR").click()
    expect(page.get_by_text("Pushed, merges when checks pass")).to_be_visible()


def test_request_changes(w, ui):
    q = w.request_push(w.task())
    page = ui()
    page.get_by_label("Your message").click()
    page.keyboard.type("Rename it")
    expect(button(page, "Approve and merge")).to_be_disabled()  # or the message would be lost
    button(page, "Request changes").click()
    expect(page.get_by_text("Changes requested")).to_be_visible()
    assert w.store.item(q)["answer"] == "Rename it"


def test_request_changes_already_discussed(w, ui):
    t = w.task()
    q = w.request_push(t)
    w.ops.followup(q, "Show me how it looks")
    page = ui(f"#task/{t}")
    changes = button(page.get_by_role("main"), "Request changes")
    changes.click()  # nothing of your own yet, so you type first
    expect(page.get_by_label("Your message")).to_be_focused()
    assert w.store.item(q)["state"] == "open"
    w.ops.followup(q, "Swap the logo")
    w.ops.followup(q, "Show me how it looks")
    expect(page.get_by_text("Swap the logo")).to_be_visible()
    changes.click()
    expect(page.get_by_text("Changes requested")).to_be_visible()
    answer = w.store.item(q)["answer"]
    assert "the changes we discussed" in answer and answer.endswith("> Swap the logo")


def test_option_keys_and_enter_never_approve(w, ui):
    q = w.request_push(w.task())
    page = ui()
    expect(button(page, "Approve and merge")).to_be_visible()
    for key in ("a", "Enter", "Meta+Enter"):
        page.keyboard.press(key)
    page.keyboard.press("/")
    page.keyboard.type("x")
    page.keyboard.press("Meta+Enter")
    expect(page.get_by_label("Your message")).to_have_value("x")
    assert w.store.item(q)["state"] == "open"


# other cards


def test_finished(w, ui):
    t = w.task()
    w.ops.done_step(t, "Did it.")
    page = ui()
    opened(page, "Login")
    expect(page.get_by_role("main").get_by_text("Finished", exact=True)).to_be_visible()
    expect(page.get_by_text("Did it.")).to_be_visible()
    button(page, "Mark done").click()
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.task(t)["state"] == "done"


def test_stopped_and_resumed(w, ui):
    w.stopped(w.task())
    page = ui()
    expect(page.get_by_text("last words")).to_be_visible()
    button(page, "Resume").click()
    expect(page.get_by_text("Resumed")).to_be_visible()
    assert w.runner.sent


def test_an_error_stands_out_on_a_stopped_card(w, ui):
    t = w.task()
    w.store.end_turn(t)
    payload = json.dumps({"problem": "Upgrade your plan to continue"})
    title = "Cursor's plan has no usage left"
    w.store.add_item(t, "stopped", title, "Round 1 is running.", payload=payload)
    page = ui()
    expect(page.get_by_text("Upgrade your plan to continue", exact=True)).to_be_visible()
    expect(page.get_by_text("Last message before the error")).to_be_visible()
    expect(page.get_by_text("Round 1 is running.")).to_be_visible()


def test_reminder(w, ui):
    q = w.store.add_item(w.task(), "reminder", "Reminder: Renew it", "vendor reply")
    page = ui()
    opened(page, "Renew it")
    expect(page.get_by_text("Reminder: Renew it")).to_have_count(0)
    expect(button(page, "Resume")).to_be_visible()
    button(page, "Dismiss").click()
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert w.store.item(q)["state"] == "withdrawn"


def test_reply_card(w, ui):
    t = w.task()
    w.ops.note(t, "Did you check the fonts?")
    w.sup.tick()
    w.ops.tell(t, "Yes.")
    page = ui()
    opened(page, "Did you check the fonts?")
    expect(button(page, "Dismiss")).to_be_visible()
    page.get_by_label("Your message").click()
    expect(button(page, "Send")).to_be_disabled()
    page.keyboard.type("And images?")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Sent", exact=True)).to_be_visible()
    assert w.store.notes(t)[-1]["body"] == "And images?"


def test_ready_to_merge(w, ui):
    w.ready(w.task())
    page = ui()
    expect(page.get_by_role("main").get_by_text("Ready to merge")).to_be_visible()
    expect(page.get_by_text("Run the migration.")).to_be_visible()
    expect(page.get_by_role("link", name="View PR")).to_have_attribute("href", PR)
    button(page, "Merge").click()
    expect(page.get_by_text("Merged, watching the pipeline")).to_be_visible()
    assert w.forge.merged


def test_a_working_agent_shows_beside_an_open_card(w, ui):
    t = w.task()
    w.ready(t)
    w.ops.note(t, "Also on the phone")
    w.sup.tick()
    page = ui()
    main, bar = page.get_by_role("main"), dock(page)
    expect(main.get_by_text("Ready to merge")).to_be_visible()
    expect(main.get_by_text("Working <1m")).to_have_count(0)  # the sidebar says it
    expect(bar.get_by_role("link", name="Login")).to_have_text(
        "Login<1mReady to merge · Making changes"
    )
    board = page.get_by_role("list", name="Unfinished tasks")
    counts = ["0 stopped or blocked", "1 need you", "1 working", "0 idle or waiting"]
    expect(board.get_by_role("listitem")).to_have_text(counts)
    bar.get_by_role("button", name=re.compile("^app")).click()
    for label in ("1 needs you", "1 working"):
        expect(bar.get_by_title(label)).to_be_visible()
    page.goto(f"{w.url}/#task/{t}")
    expect(main.get_by_text("Ready to merge")).to_be_visible()
    expect(main.get_by_text("Working <1m")).to_be_visible()
    w.ops.tell(t, "Done.")
    expect(main.get_by_text("Working <1m")).to_have_count(0)


def test_what_a_running_agent_does(w, ui, page):
    t = w.task(workflow="simple")
    chat = w.store.session(t)["runner_id"]
    test = "cd /tmp/app && true --all"
    before = [{"text": "The form is done. Now its tests."}, {"kind": "edit", "for": "/a/form.py"}]
    now = {"kind": "execute", "for": test, "since": ago(minutes=4), "recent": before}
    w.runner.busy_with = {chat: now}
    w.working(t)
    ui(f"#task/{t}")
    main = page.get_by_role("main")
    status = main.get_by_role("button", name="Build: Running tests 4m", exact=True)
    expect(status).to_be_visible()
    expect(main.get_by_text(test)).to_have_count(0)
    status.click()
    expect(main.get_by_text(test)).to_be_visible()
    expect(main.get_by_text("The form is done. Now its tests.")).to_be_visible()
    expect(main.get_by_text("/a/form.py")).to_be_visible()
    w.runner.busy_with = {chat: now | {"for": "npm run build", "since": ago(minutes=1)}}
    w.sup.tick()
    expect(
        main.get_by_role("button", name="Build: Building the project 1m")
    ).to_be_visible()  # stays open
    expect(main.get_by_text("npm run build", exact=True)).to_be_visible()
    # A command before it shows what it did, and unfolds.
    ran = [{"kind": "execute", "for": "git log --oneline | head", "says": ""}]
    ran += [{"kind": "execute", "for": "wc -l /a/*", "says": "Count the lines"}]
    w.runner.busy_with = {chat: now | {"for": "npm run build", "recent": ran}}
    w.sup.tick()
    expect(button(main, "Count the lines")).to_be_visible()
    expect(main.get_by_text("git log --oneline | head")).to_have_count(0)
    button(main, "Looking at Git history").click()
    expect(main.get_by_text("git log --oneline | head")).to_be_visible()
    # The lead waits for a sub-agent, so only that one shows.
    w.helper(t, "Builder: the form", "m-strong", state="working")
    w.runner.busy_with = {"xBuilder: the form": now | {"kind": "edit", "for": "/a/card.tsx"}}
    w.sup.tick()
    expect(main.get_by_role("button", name="Builder: Editing card.tsx 4m")).to_be_visible()
    w.runner.busy_with = {}
    w.sup.tick()
    expect(main.get_by_text("Working <1m")).to_be_visible()
    expect(main.get_by_text("Before that")).to_have_count(0)


def copies(page, place, label, text):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    button(place, label).click()
    expect(button(place, "Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == text
    expect(button(place, label)).to_be_visible()  # ready again


def test_copy_the_command_an_agent_runs(w, ui, page):
    t = w.task(workflow="simple")
    test = "cd /tmp/app &&\n" + "true --all\n" * 30 + "true"
    now = {"kind": "execute", "for": test, "since": ago(minutes=4), "recent": []}
    w.runner.busy_with = {w.store.session(t)["runner_id"]: now}
    w.working(t)
    ui(f"#task/{t}")
    main = page.get_by_role("main")
    main.get_by_role("button", name=re.compile("^Build: ")).click()
    main.locator("pre").evaluate("e => e.scrollTo(0, e.scrollHeight)")
    copies(page, main, "Copy command", test)  # all of it, also what is scrolled away


def test_copy_the_output_and_the_error_of_a_push(w, ui, page):
    items = [proven(1, "fail", evidence="<b>0 wk</b>\n  two")]
    w.request_push(w.task(), pushed=True, error="no PR", proof={"items": items})
    main = ui().get_by_role("main")
    copies(page, main, "Copy output", "<b>0 wk</b>\n  two")
    copies(page, main, "Copy error", "no PR")


def test_copy_the_steps_before_merging(w, ui, page):
    steps = (
        "1. First:\n\n```sh\ncd /tmp/app\nmake <all>\n```\n\nThen:\n\n```sh\n"
        + "long " * 60
        + "\n```"
    )
    t = w.task()
    w.request_push(t, before_merge=steps)
    main = ui(f"#task/{t}").get_by_role("main")
    blocks = main.locator(".md .code")
    expect(blocks).to_have_count(2)
    copies(page, blocks.first, "Copy code", "cd /tmp/app\nmake <all>")
    copies(page, blocks.last, "Copy code", "long " * 60)


def test_copy_the_path_of_a_chat(w, ui, page):
    t = w.task()
    w.store.set("session", w.store.session(t)["id"], runner_id="acp-1")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    ui(f"#task/{t}")
    menu = task_menu(page)
    menu.get_by_role("menuitem", name="Copy chat path").click()
    expect(menu.get_by_role("menuitem", name="Copied")).to_be_visible()
    path = page.evaluate("navigator.clipboard.readText()")
    assert path == str(w.ops.cfg.home / "chats" / "acp-1")


def test_task_conflict_keeps_the_pr_beside_the_fix(w, ui):
    t = w.task()
    w.conflict(t)
    page = ui(f"#task/{t}")
    expect(button(page, "Ask agent to fix")).to_be_visible()
    expect(page.get_by_role("link", name="View PR")).to_have_attribute("href", PR)
    expect(task_menu(page).get_by_role("menuitem", name="View PR")).to_have_count(0)


def test_a_conflict_the_agent_did_not_resolve(w, ui):
    t = w.task()
    w.conflict(t)
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("PR conflicts", exact=True)).to_be_visible()
    expect(button(page, "Merge")).to_have_count(0)
    expect(page.get_by_role("link", name="View pipeline")).to_have_count(0)
    expect(page.get_by_role("link", name="View PR")).to_have_attribute("href", PR)
    button(page, "Ask agent to fix").click()
    expect(page.get_by_text("Resumed")).to_be_visible()
    w.ops.watch_pr(t)
    expect(main.get_by_text("Nothing needs you!")).to_be_visible()
    assert "conflicts with main" in w.runner.sent[-1][1]


def test_failed_pipeline(w, ui):
    w.failed(w.task())
    page = ui()
    expect(page.get_by_role("main").get_by_text("Pipeline failed", exact=True)).to_be_visible()
    expect(page.get_by_role("link", name="View pipeline")).to_have_attribute("href", PR)
    button(page, "Ask agent to fix").click()
    expect(page.get_by_text("Resumed")).to_be_visible()


def test_a_pipeline_that_needs_a_click(w, ui):
    w.manual(w.task())
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("Pipeline needs a click", exact=True)).to_be_visible()
    expect(main.get_by_role("link", name="Open pipeline")).to_have_attribute("href", PR)
    expect(button(page, "Resume")).to_have_count(0)
    button(page, "Dismiss").click()
    expect(main.get_by_text("Nothing needs you!")).to_be_visible()


def test_a_pull_request_that_needs_someone_else(w, ui):
    w.approval(w.task())
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("Needs approval", exact=True)).to_be_visible()
    expect(main.get_by_role("link", name="Open PR")).to_have_attribute("href", PR)
    for name in ("Merge", "Resume"):
        expect(button(page, name)).to_have_count(0)
    button(page, "Dismiss").click()
    expect(main.get_by_text("Nothing needs you!")).to_be_visible()


# live updates


def caret(page):
    return page.evaluate("[document.activeElement.selectionStart, document.activeElement.value]")


@pytest.mark.parametrize("where", ["queue", "task"])
def test_draft_cursor_and_focus_survive_updates(w, ui, where):
    late = w.task("Late", "Late")
    t = w.task()
    w.ask(t)
    page = ui("" if where == "queue" else f"#task/{t}")
    page.get_by_label("Your message").click()
    page.keyboard.type("half a thought")
    for _ in range(5):
        page.keyboard.press("ArrowLeft")
    page.evaluate("document.activeElement.original = true")
    w.store.add_item(late, "stopped", "Stopped early twice", "x")  # a new card
    w.ops.followup(1, "Meanwhile?")  # the same card changes
    w.runner.down = True  # a banner appears above it
    with pytest.raises(Exception, match="the runner is down"):
        w.sup.tick()
    expect(page.get_by_text("Meanwhile?")).to_be_visible()
    expect(page.get_by_text("Agents unreachable.")).to_be_visible()
    if where == "queue":
        expect(card(page, "Stopped early twice")).to_be_visible()
    assert caret(page) == [9, "half a thought"]
    assert page.evaluate("document.activeElement.original")
    page.keyboard.type("new ")
    expect(page.get_by_label("Your message")).to_have_value("half a thnew ought")


def test_draft_survives_a_card_leaving_above_it(w, ui):
    first, *_ = three(w)
    page = ui()
    card(page, "Two question?").click()
    page.get_by_label("Your message").click()
    page.keyboard.type("keep me")
    w.ops.answer(first, "a")
    expect(card(page, "One question?")).to_have_count(0)
    opened(page, "Two question?")
    focused(page, page.get_by_label("Your message"))
    assert caret(page) == [7, "keep me"]


def test_drafts_survive_moving_between_pages(w, ui):
    t = w.task()
    w.ask(t)
    other = w.task("Other", "Other")
    page = ui()
    page.get_by_label("Your message").click()
    page.keyboard.type("later")
    dock(page).get_by_role("link", name=re.compile("Other")).click()
    page.get_by_label("Message the agent").fill("a note")
    dock(page).get_by_role("link", name=re.compile("^Queue")).click()
    expect(page.get_by_label("Your message")).to_have_value("later")
    page.goto(f"{w.url}/#task/{other}")
    expect(page.get_by_label("Message the agent")).to_have_value("a note")


def test_mockup_frames_do_not_reload(w, ui):
    late = w.task("Late", "Late")
    t = w.task()
    w.ask(t, visuals=(DOTS, BAR))
    page = ui()
    loads = []
    page.on("request", lambda r: loads.append(r.url) if "/files/" in r.url else None)
    frame = page.frame_locator("iframe[title=SQLite]")
    expect(frame.get_by_text("Habit")).to_be_visible()
    frame.locator("body").evaluate("e => { e.dataset.original = 'yes' }")
    loads.clear()
    w.ops.followup(1, "Meanwhile?")
    w.store.add_item(late, "stopped", "Stopped early twice", "x")
    option(page, "Postgres").click()
    page.keyboard.press("/")
    page.keyboard.type("typing")
    page.set_viewport_size({"width": 1000, "height": 700})
    expect(page.get_by_text("Meanwhile?")).to_be_visible()
    expect(card(page, "Stopped early twice")).to_be_visible()
    expect(frame.locator("body")).to_have_attribute("data-original", "yes")
    assert loads == []


def test_frames_fit_their_content(w, ui):
    wide = "<body style='margin:0'><div style='width:900px;height:450px'>Wide</div>"
    t = w.task()
    w.ask(t, visuals=(wide, "<body style='margin:0'><div style='height:60px'>Low</div>"))
    page = ui()
    for title, ratio in (("SQLite", 2), ("Postgres", None)):
        frame = page.get_by_title(title, exact=True)
        expect(frame).to_have_attribute("sandbox", "allow-scripts")
        page.wait_for_function(
            """([f, ratio]) => {
                const b = f.getBoundingClientRect(), room = f.parentElement.getBoundingClientRect();
                return Math.abs(b.width - room.width) < 3 && Math.abs(b.height - room.height) < 4
                    && (ratio ? Math.abs(b.width / b.height - ratio) < 0.05 : b.height < 80);
            }""",
            arg=[frame.element_handle(), ratio],
        )


def test_centered_content_wider_than_its_frame_shows_whole(w, ui):
    wide = (
        "<body style='margin:0'><div style='display:flex;justify-content:center'>"
        "<div id=box style='flex:none;width:900px;height:450px'>Wide</div></div>"
        "<i style='position:absolute;left:-9999px'>Hidden</i>"
    )
    w.ask(w.task(), visuals=(wide, BAR))
    page = ui()
    box = page.frame_locator("iframe[title=SQLite]").locator("#box")
    expect(box).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('iframe[title=SQLite]').clientWidth >= 900"
    )
    left, right, room = box.evaluate(
        "e => [e.getBoundingClientRect().left, e.getBoundingClientRect().right, innerWidth]"
    )
    assert left >= 0 and right <= room < 910


def test_open_larger_does_not_pick(w, ui):
    w.ask(w.task(), visuals=(DOTS, BAR))
    page = ui()
    link = page.get_by_role("link", name="Open larger").last
    expect(link).to_have_attribute("target", "_blank")
    with page.context.expect_page() as popup:
        link.click()
    popup.value.close()
    expect(option(page, "Postgres")).not_to_be_checked()
    expect(button(page, "Show me a mockup")).to_have_count(0)


# task page


def test_start_and_resume(w, ui):
    t = w.task(start=False, body="All of it.")
    page = ui(f"#task/{t}")
    expect(heading(page, "Login")).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_text(f"app / T{t}")).to_be_visible()
    expect(main.get_by_text("Add login")).to_be_visible()
    expect(main.get_by_text("All of it.")).to_be_visible()
    button(page, "Start").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    expect(main.get_by_text("Working <1m")).to_be_visible()
    expect(main.get_by_title("Lead model")).to_be_visible()
    w.ops.close(t)
    expect(main.get_by_text("Chat closed").first).to_be_visible()
    button(page, "Resume chat").click()
    expect(main.get_by_text("Chat open").first).to_be_visible()


def test_original_brief_is_markdown(w, ui):
    body = "First line\nsecond line\n\n- `/done` works\n- <b>not bold</b>"
    page = ui(f"#task/{w.task(start=False, body=body)}")
    main = page.get_by_role("main")
    expect(main.get_by_role("listitem").filter(has_text="works").locator("code")).to_have_text(
        "/done"
    )
    expect(main.get_by_text("<b>not bold</b>")).to_be_visible()
    lines = main.locator("p", has_text="First line")
    assert lines.inner_text() == "First line\nsecond line"


def test_close_with_a_reason_and_reminder(w, ui):
    t = w.task()
    w.working(t)
    page = ui(f"#task/{t}")
    task_menu(page).get_by_role("menuitem", name="Close chat").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("The agent is working. Closing interrupts it.")).to_be_visible()
    expect(dialog.get_by_label("Remind me")).to_be_hidden()
    dialog.get_by_text("Waiting", exact=True).click()
    expect(dialog.get_by_role("radio", name="Waiting")).to_be_checked()
    dialog.get_by_label("On", exact=True).fill("vendor")
    dialog.get_by_label("Remind me").fill("2030-01-05")
    button(dialog, "Close chat").click()
    expect(dialog).to_have_count(0)
    main = page.get_by_role("main")
    expect(main.get_by_text("Waiting: vendor")).to_be_visible()
    expect(main.get_by_text("Reminder Jan 5")).to_be_visible()
    assert w.store.task(t)["state"] == "waiting"


def test_close_and_keep_the_task_as_it_is(w, ui):
    t = w.task()
    page = ui(f"#task/{t}")
    task_menu(page).get_by_role("menuitem", name="Close chat").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("radio", name="Keep task as is")).to_be_checked()
    button(dialog, "Close chat").click()
    expect(button(page, "Resume chat")).to_be_visible()
    assert w.store.task(t)["state"] == "active"


def test_cancel_a_started_task(w, ui):
    t = w.task()
    w.working(t)
    page = ui(f"#task/{t}")
    expect(button(page, "Stop")).to_be_visible()
    expect(button(page, "Close chat")).to_have_count(0)
    expect(button(page, "Mark done")).to_have_count(0)
    menu = task_menu(page)
    expect(menu.get_by_role("menuitem", name="Close chat")).to_be_visible()
    menu.get_by_role("menuitem", name="Cancel task").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("The agent is working. This interrupts it.")).to_be_visible()
    expect(dialog.get_by_text("Its pull request stays open.")).to_have_count(0)
    button(dialog, "Keep task").click()
    expect(dialog).to_have_count(0)
    assert w.store.task(t)["state"] == "active"
    task_menu(page).get_by_role("menuitem", name="Cancel task").click()
    button(dialog, "Cancel task").click()
    main = page.get_by_role("main")
    expect(main.get_by_text("Cancelled", exact=True)).to_be_visible()
    expect(task_menu(page).get_by_role("menuitem")).to_have_text(["Copy chat path"])
    press(page, "Escape")
    expect(page.get_by_label("Message the agent")).to_have_count(0)
    expect(side(page).get_by_text("Login")).to_have_count(0)
    expect(side(page).get_by_text("1 done")).to_have_count(0)
    page.goto(f"{w.url}/#completed")
    expect(heading(page, "Login")).to_have_count(0)


def test_a_cancelled_task_says_what_it_left(w, ui):
    t = w.task()
    branch = w.store.task(t)["branch"]
    tree = w.folder / "tree"
    sh("git", "worktree", "add", "-b", branch, str(tree), cwd=w.repo)
    (tree / "new.txt").write_text("x")
    w.ops.cancel(t)
    page = ui(f"#task/{t}")
    said = f"there are uncommitted changes. Folder: {tree.resolve()}. Branch: {branch}."
    expect(page.get_by_role("main").get_by_text(said)).to_be_visible()


def test_a_merged_task_is_marked_done_not_cancelled(w, ui):
    busy, idle = w.task(), w.task("Other", "Other")
    for t in (busy, idle):
        size = {"files": 1, "added": 1, "removed": 0}
        payload = json.dumps({"commit": "c1", "checks": [], **size})
        q = w.store.add_item(t, "push", "feat: x", "x", payload=payload)
        w.store.set("item", q, state="answered", answer=f"Approved. {PR}", answered_at=ago())
        w.store.set("task", t, pr=json.dumps({"state": "merged", "checks": "failed"}))
    w.working(busy)
    page = ui(f"#task/{idle}")
    expect(button(page, "Mark done")).to_be_visible()
    expect(task_menu(page).get_by_role("menuitem", name="Cancel task")).to_have_count(0)
    press(page, "Escape")
    button(page, "Mark done").click()
    expect(page.get_by_role("main").get_by_text("Done", exact=True).first).to_be_visible()
    page.goto(f"{w.url}/#task/{busy}")
    button(page, "Mark done").click()
    dialog = page.get_by_role("dialog")
    button(dialog, "Cancel").click()
    expect(dialog).to_have_count(0)
    assert w.store.task(busy)["state"] == "active"
    button(page, "Mark done").click()
    button(dialog, "Mark done").click()
    expect(button(page, "Mark done")).to_have_count(0)
    assert w.store.task(busy)["state"] == "done"


def test_delete_a_task_that_has_not_started(w, ui):
    started, saved = w.task(), w.task("Other", "Other", start=False)
    page = ui(f"#task/{started}")
    menu = task_menu(page)
    expect(menu.get_by_role("menuitem", name="Close chat")).to_be_visible()
    expect(menu.get_by_role("menuitem", name="Delete")).to_have_count(0)
    page.goto(f"{w.url}/#task/{saved}")
    task_menu(page).get_by_role("menuitem", name="Delete").click()
    dialog = page.get_by_role("dialog")
    button(dialog, "Cancel").click()
    expect(dialog).to_have_count(0)
    assert w.store.task(saved)
    task_menu(page).get_by_role("menuitem", name="Delete").click()
    button(dialog, "Delete").click()
    expect(dialog).to_have_count(0)
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert [t["id"] for t in w.store.tasks()] == [started]


def test_message_box(w, ui):
    t = w.task()
    w.working(t)
    page = ui(f"#task/{t}")
    box = page.get_by_label("Message the agent")
    expect(button(page, "Queue")).to_be_disabled()  # the agent is at work
    box.click()
    page.keyboard.type("Use tabs")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("please")
    page.keyboard.press("Enter")
    expect(box).to_have_value("")
    expect(page.get_by_text("Use tabs please")).to_be_visible()
    expect(page.get_by_text("Sends when the agent is free")).to_be_visible()
    assert w.store.notes(t)[0]["body"] == "Use tabs\nplease"
    w.ask(t)
    expect(option(page, "SQLite")).to_be_visible()
    expect(box).to_have_count(0)


def test_add_link(w, ui):
    t = w.task()
    page = ui(f"#task/{t}")
    button(page, "Add link").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("URL").fill("https://www.example.com/spec")
    dialog.get_by_label("Note").fill("Spec")
    page.keyboard.press("Enter")
    link = page.get_by_role("link", name=re.compile("Spec"))
    expect(link).to_contain_text("example.com/spec")
    expect(link).to_have_attribute("href", "https://www.example.com/spec")
    expect(dialog).to_have_count(0)


def test_sections_and_steps(w, ui):
    t = w.task(workflow="complex")
    w.helper(t, "Researcher: reading the docs", "m-cheap", "working")
    w.helper(t, "Builder: writing it", "m-strong", "working", 4)
    w.helper(t, "Planner: the plan", "claude-opus-5-6@medium", "done", 72)
    w.store.set("task", t, summary="Half **done**.")
    w.store.event(t, "decided", "Kept the form")
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    for text in ("reading the docs", "writing it", "m-cheap", "Half done."):
        expect(main.get_by_text(text)).to_be_visible()
    expect(main.get_by_text("claude-opus-5-6@medium")).to_be_visible()
    expect(main.get_by_title("Time worked")).to_have_text(["1h 12m", "4m", "<1m"])
    expect(main.get_by_text("Kept the form")).to_have_count(0)
    main.get_by_role("button", name="Decisions 1").click()
    expect(main.get_by_text("Kept the form")).to_be_visible()
    main.get_by_role("button", name="Summary").click()
    expect(main.get_by_text("Half done.")).to_have_count(0)
    rows = ["Plan (Done)", "Build (Now)", "Research (Now)", "Review (Not started)"]
    rows += ["Fix review findings (Not started)", "Run tests (Not started)"]
    steps = main.get_by_role("listitem").filter(has_text=re.compile(r"\((Now|Done|Not started)\)"))
    expect(steps).to_contain_text([*rows, "Your approval (Not started)"])
    bar = dock(page)
    expect(bar.get_by_role("link", name="Login")).to_have_text("Login<1mReading the docs")


def test_only_the_page_scrolls_not_the_window(w, ui):
    t = w.task(workflow="complex")
    w.store.set("task", t, summary="\n\n".join(["Half done."] * 60))
    page = ui(f"#task/{t}")
    expect(page.get_by_role("main").get_by_text("Half done.").first).to_be_visible()
    page.evaluate("document.querySelector('#main').scrollTo(0, 1e6)")
    assert page.evaluate("document.querySelector('#main').scrollTop") > 1000
    assert page.evaluate("document.documentElement.scrollHeight - innerHeight") == 0


def test_a_split_build_shows_its_rounds_and_time_on_the_clock(w, ui):
    t = w.task(workflow="epic")
    w.ops.parts(t, "1: storage\n1: import\n2: page\n2: export\n3: docs")
    w.helper(t, "Builder: part 1: storage", "m", minutes=5, ended=25)
    w.helper(t, "Builder: part 2: import", "m", minutes=10, ended=20)
    w.helper(t, "Builder: part 3: page", "m", minutes=5, ended=5)
    w.helper(t, "Builder: part 4: export", "m", "working", minutes=10)
    main = ui(f"#task/{t}").get_by_role("main")
    build = main.get_by_role("button", name="Build")
    expect(build).to_have_text(re.compile(r"^Build \(Now\) 3 of 5 parts20m$"))
    expect(main.get_by_role("button", name="Steps")).to_have_text(re.compile("1/6$"))
    first, second, third = (main.get_by_role("region", name=f"Round {n}") for n in (1, 2, 3))
    expect(first).to_contain_text("Round 1, in parallel10m")
    expect(first.get_by_role("listitem")).to_have_text(
        ["Part 1: storage (Done)m5m", "Part 2: import (Done)m10m"]
    )
    expect(second.get_by_role("listitem")).to_have_text(
        ["Part 3: page (Done)m5m", "Part 4: export (Now)m10m"]
    )
    expect(third).to_have_text("Round 3Part 5: docs (Not started)")
    build.click()
    expect(first).to_have_count(0)
    expect(build).to_contain_text("20m")


def test_a_finished_subagent_of_a_closed_chat_is_just_done(w, ui):
    t = w.task(workflow="complex")
    w.helper(t, "Planner: the plan", "m")
    w.runner.helpers.clear()
    w.helper(t, "Planner: the plan", "m", "ended")
    row = ui(f"#task/{t}").get_by_role("main").get_by_role("listitem").filter(has_text="the plan")
    expect(row).to_have_text(re.compile(r"the planm<1m$"))


def test_a_subagent_you_stopped_says_cancelled(w, ui):
    t = w.task(workflow="complex")
    w.helper(t, "Builder: the page", "m", "done")
    w.store.event(t, "cancelled", "xBuilder: the page")
    w.sup.tick()
    page = ui(f"#task/{t}")
    row = page.get_by_role("main").get_by_role("listitem").filter(has_text="the page")
    expect(row).to_have_text(re.compile(r"^Build \(Cancelled\) the page, cancelledm"))
    expect(dock(page).get_by_role("link", name="Login")).not_to_contain_text("failed")


def test_cost_by_subagent(w, ui):
    t = w.task()
    w.helper(t, "Planner: the plan", "claude-opus-5-6@medium")
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_role("button", name="Steps")).to_be_visible()
    expect(main.get_by_role("button", name="Cost")).to_have_count(0)  # like on Cursor
    w.runner.spent = {"s1": Cost(1.144, True)}
    w.sup.tick()
    expect(main.get_by_role("button", name="Cost at least $1.14")).to_be_visible()
    w.runner.spent = {"s1": Cost(1.144, True), "xPlanner: the plan": Cost(0.004, True)}
    w.sup.tick()
    main.get_by_role("button", name="Cost $1.15").click()
    rows = main.get_by_role("listitem").filter(has_text="$")
    expect(rows).to_have_text(["Leadm-lead$1.14", "Planner the planclaude-opus-5-6@medium<$0.01"])


def test_the_sidebar_says_what_failed_and_what_happens_now(w, ui):
    t = w.task(workflow="complex")
    row = dock(ui()).get_by_role("link", name="Login")
    expect(row).to_have_text(re.compile("Planning$"))
    w.helper(t, "Researcher: reading the docs", "m-cheap", "working")
    expect(row).to_have_text(re.compile("mReading the docs$"))
    w.runner.helpers.clear()
    w.helper(t, "Researcher: reading the docs", "m-cheap", "failed")
    expect(row).to_have_text(re.compile("Research failed · Planning$"))
    w.ask(t)
    expect(row).to_have_text("LoginQuestion · Research failed")


def test_the_sidebar_icon_turns_while_a_task_works(w, ui):
    t = w.task(workflow="complex")
    mark = dock(ui()).get_by_role("link", name="Login").locator("svg")
    expect(mark).to_have_css("animation-name", "spin")
    expect(mark).to_have_css("animation-duration", "3s")
    expect(mark).to_have_css("color", "rgb(122, 178, 240)")
    w.ask(t)
    expect(mark).to_have_css("animation-name", "none")


def test_steps_say_what_the_lead_is_doing(w, ui):
    t = w.task(workflow="simple")
    page = ui(f"#task/{t}")
    now = page.get_by_role("main").locator("[aria-current=step]")
    expect(now).to_have_text("Build (Now)m-lead")
    row = side(page).get_by_role("link", name="Login")
    expect(row).to_contain_text("Building")
    w.store.set("session", w.store.session(t)["id"], checks_pid=os.getpid())
    expect(now).to_have_text("Run tests (Now)")
    expect(row).to_contain_text("Running tests")
    w.request_push(t)
    expect(now).to_have_text("Your approval (Now)")
    expect(row).to_have_text("LoginApprove push")


def test_a_finished_task_puts_its_decisions_first(w, ui):
    t = w.task(workflow="simple", body="All of it.")
    w.ops.answer(w.ask(t), "b")
    w.store.event(t, "decided", "Kept the form")  # newer, but not a card
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    sections = main.locator("h2 button")
    expect(sections).to_have_text(
        [re.compile(x) for x in ("Summary", "Original brief", "Steps", "Links", "Decisions")]
    )
    expect(button(main, "Decisions 2")).to_have_attribute("aria-expanded", "false")
    w.store.add_item(
        t,
        "push",
        "feat: x",
        "b",
        state="answered",
        answer="Approved. https://x/pr/1",
        answered_at=ago(),
        payload=json.dumps({"commit": "c", "checks": [], "files": 1, "added": 1, "removed": 0}),
    )
    w.ops.done(t, force=True)
    names = ("Summary", "Decisions", "Original brief", "Steps", "Links")
    expect(sections).to_have_text([re.compile(x) for x in names])
    for name, is_open in zip(names, ("true", "true", "false", "false", "false"), strict=True):
        section = main.locator("h2").get_by_role("button", name=name)
        expect(section).to_have_attribute("aria-expanded", is_open)
    expect(main.get_by_text("Kept the form")).to_be_visible()
    card = main.get_by_role("button", name="feat: x")
    expect(card).to_have_attribute("aria-expanded", "true")
    expect(main.get_by_role("link", name="View PR")).to_have_attribute("href", "https://x/pr/1")
    expect(main.get_by_role("button", name="Which store?")).to_have_attribute(
        "aria-expanded", "false"
    )
    # Opened here, it does not count as closed on a task that is still going.
    button(main, "Links 0").click()
    ui(f"#task/{w.task()}")
    expect(button(main, "Links 0")).to_have_attribute("aria-expanded", "true")


def test_steps_show_how_long_they_took(w, ui):
    t = w.task(workflow="simple")
    for name, ago_ in (("Build", 200), ("", 190), ("Build", 100), ("Run tests", 48)):
        w.store.stage(t, name)
        last = w.store.events(t, "stage")[-1]["id"]
        w.store.db.execute(
            "UPDATE event SET created_at = ? WHERE id = ?", (ago(minutes=ago_), last)
        )
    w.request_push(t)
    w.store.stage(t, "Your approval")
    main = ui(f"#task/{t}").get_by_role("main")
    expect(main.get_by_title("Time worked")).to_have_text(["1h 2m", "48m"])
    # The lead built it. cabana ran the tests, and the approval is yours.
    steps = main.get_by_role("listitem").filter(has_text=re.compile(r"\((Now|Done)\)"))
    expect(steps).to_have_text(
        ["Build (Done)m-lead1h 2m", "Run tests (Done)48m", "Your approval (Now)<1m"]
    )
    expect(main.get_by_title("Time it waited for you")).to_have_text("<1m")


def test_answering_on_the_task_page(w, ui):
    t = w.task()
    q = w.ask(t)
    page = ui(f"#task/{t}")
    expect(option(page, "Postgres")).to_be_visible()
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Answer saved")).to_be_visible()
    expect(page.get_by_label("Message the agent")).to_be_visible()
    assert w.store.item(q)["answer"] == "b. Postgres: About b"


def test_undelivered_answer_can_be_retried(w, ui):
    t = w.task()
    w.ops.answer(w.ask(t), "a")
    w.store.set("message", w.store.pending()[0]["id"], error="network", tried_at="2030")
    page = ui(f"#task/{t}")
    expect(page.get_by_text("Not delivered to Login, retrying.")).to_be_visible()
    button(page, "Retry now").click()
    expect(page.get_by_text("Retrying", exact=True)).to_be_visible()
    assert w.store.pending()[0]["tried_at"].startswith("1970")  # due now, and still tried


@pytest.mark.parametrize("dismissed", [False, True])
def test_merge_from_the_task_page(w, ui, dismissed):
    t = w.task()
    w.ready(t)
    if dismissed:
        w.ops.dismiss(w.store.ready_item(t)["id"])
    page = ui(f"#task/{t}")
    expect(button(page, "Merge")).to_be_visible()
    expect(page.get_by_role("link", name="View PR")).to_have_count(0)
    expect(task_menu(page).get_by_role("menuitem", name="View PR")).to_have_attribute("href", PR)
    press(page, "Escape")
    button(page, "Merge").click()
    expect(page.get_by_text("Merged, watching the pipeline")).to_be_visible()


def test_missing_task(w, ui):
    expect(heading(ui("#task/99"), "No task T99")).to_be_visible()


# sidebar


def test_sidebar_groups_and_done_tasks(w, ui):
    w.ask(w.task("Site", "Site", "website"))
    w.working(w.task())
    old = w.task("Old", "Old one", start=False)
    w.ops.done(old)
    page = ui()
    bar = dock(page)
    groups = bar.get_by_role("button", name=re.compile("^(app|website)"))
    expect(groups).to_have_count(2)
    expect(groups.first).to_have_accessible_name("website, 1 active task")
    counts = bar.get_by_title(re.compile("^1 (working|needs you)$"))
    expect(counts.filter(visible=True)).to_have_count(0)  # the tasks below say it themselves
    for group in (groups.first, groups.last):
        group.click()
    expect(counts.filter(visible=True)).to_have_count(2)
    for group in (groups.first, groups.last):
        group.click()
    expect(bar.get_by_role("link", name=re.compile("Old one"))).to_have_count(0)
    groups.last.click()
    expect(bar.get_by_role("link", name=re.compile("Login"))).to_have_count(0)
    expect(bar.get_by_role("link", name=re.compile("Site"))).to_be_visible()
    expect(bar.get_by_role("link", name=re.compile("^Queue"))).to_have_attribute(
        "aria-current", "page"
    )


def test_the_address_opens_a_projects_tab(w, ui):
    w.completed("Site one", "website", days=1)
    w.completed("App one", days=2)
    page = ui("#completed/app")
    expect(tab(page, "app 1")).to_have_attribute("aria-selected", "true")
    expect(heading(page, "Completed")).to_be_visible()
    row(page, "App one")
    expect(page.get_by_role("main").get_by_text("Site one")).to_have_count(0)
    nav = dock(page).get_by_role("link", name="Completed")
    expect(nav).to_have_attribute("aria-current", "page")
    queue = side(page).get_by_role("link", name=re.compile("^Queue"))
    expect(queue).not_to_have_attribute("aria-current", "page")


# completed tasks


def tab(page, name):
    return page.get_by_role("tab", name=name, exact=True)


def row(page, title):
    """A finished task's row, on its page or at the bottom of the queue."""
    found = page.get_by_role("main").get_by_role("button", name=re.compile(re.escape(title)))
    expect(found).to_be_visible()
    return found


def test_completed_tabs_follow_the_last_finish_and_the_address(w, ui):
    w.completed("Old app", days=9)
    w.completed("Site", "website", days=2)
    w.completed("New app", days=1)
    w.completed("Loose", "", days=5)
    w.task("Still open", "Still open")
    page = ui("#completed")
    tabs = page.get_by_role("tab")
    expect(tabs).to_have_text(["All 4", "app 2", "website 1", "No project 1"])
    tab(page, "website 1").click()
    expect(page).to_have_url(re.compile("#completed/website$"))
    focused(page, tab(page, "website 1"))
    expect(page.get_by_role("main").get_by_text("Old app")).to_have_count(0)
    page.keyboard.press("ArrowRight")
    expect(page).to_have_url(re.compile("#completed/No%20project$"))
    row(page, "Loose")
    page.reload()
    expect(tab(page, "No project 1")).to_have_attribute("aria-selected", "true")
    row(page, "Loose")
    ui("#completed/gone")
    page.reload()
    expect(tab(page, "All 4")).to_have_attribute("aria-selected", "true")


def test_arrows_scroll_the_tabs_that_do_not_fit(w, ui):
    for n in range(12):
        w.completed(f"Task {n}", f"project-number-{n}", days=n)
    page = ui("#completed/project-number-6")
    left, right = button(page, "Scroll projects left"), button(page, "Scroll projects right")
    expect(tab(page, "project-number-6 1")).to_be_in_viewport(ratio=1)
    expect(left).to_be_visible()
    for _ in range(8):
        if not right.count():
            break
        right.click()
        page.wait_for_timeout(350)  # the smooth scroll
    expect(right).to_have_count(0)
    expect(tab(page, "project-number-11 1")).to_be_in_viewport(ratio=1)
    page.reload()
    expect(tab(page, "project-number-6 1")).to_be_in_viewport(ratio=1)
    ui("#completed")
    page.reload()
    expect(right).to_be_visible()
    expect(left).to_have_count(0)


@pytest.mark.browser_context_args(timezone_id="America/New_York")
def test_days_follow_your_time_zone(w, ui, page):
    # In New York it is Sunday evening, November 1, the day the clocks go back.
    page.clock.set_fixed_time("2026-11-02T03:00:00Z")
    for title, at in (
        ("Tonight", "2026-11-02T02:00:00+00:00"),  # November 1 there
        ("Early", "2026-11-01T04:30:00+00:00"),  # half past midnight
        ("Late", "2026-11-01T03:30:00+00:00"),  # October 31 there
        ("Before", "2026-10-30T16:00:00+00:00"),
        ("Last year", "2025-12-23T16:00:00+00:00"),
    ):
        w.store.set("task", w.completed(title), done_at=at)
    ui("#completed")
    rows = page.get_by_role("tabpanel")
    expect(rows.get_by_role("heading")).to_have_text(
        ["Today", "Yesterday", "Friday, 30 October", "Tuesday, 23 December 2025"]
    )
    said = rows.inner_text()
    order = ["Today", "Tonight", "Early", "Yesterday", "Late", "Friday", "Before", "2025"]
    assert [said.index(x) for x in order] == sorted(said.index(x) for x in order)


def test_a_completed_row_shows_its_push_request(w, ui):
    shipped = w.completed(
        "Add login",
        push="feat: let people sign in",
        brief="Adds a **login** page.",
        try_it="Open `/login`",
        visual=BAR,
        hours=1,
    )
    old = w.completed("Rename it", push="Rename the page", answer="Merged into main as abc1234.")
    plain = w.completed("Research", hours=2)
    for t in (shipped, old, plain):
        w.store.set("task", t, summary="A handoff note")
    page = ui("#completed")
    main = page.get_by_role("main")
    row(page, "feat: let people sign in").click()
    expect(main.get_by_text("Adds a login page.")).to_be_visible()
    expect(main.get_by_text("Try it", exact=True)).to_be_visible()
    expect(main.get_by_text("Open /login")).to_be_visible()
    frame = page.frame_locator("iframe[title='feat: let people sign in']")
    expect(frame.get_by_text("Habit")).to_be_visible()
    expect(main.get_by_role("link", name="View PR")).to_have_attribute("href", PR)
    row(page, "feat: let people sign in").click()
    row(page, "Rename the page").click()
    expect(main.get_by_text("Adds it.")).to_be_visible()
    for gone in ("Try it", "View PR"):
        expect(main.get_by_text(gone, exact=True)).to_have_count(0)
    row(page, "Rename the page").click()
    row(page, "Research").click()
    expect(main.get_by_text("Finished without an approved push request.")).to_be_visible()
    expect(main.get_by_text("A handoff note")).to_have_count(0)
    main.get_by_role("link", name="View task").click()
    expect(page).to_have_url(re.compile(f"#task/{plain}$"))
    expect(heading(page, "Research")).to_be_visible()
    expect(button(page, "More task actions")).to_have_count(0)


def test_a_completed_row_shows_its_cost(w, ui):
    for n, spent in enumerate((Cost(1.144, True), Cost(2, False), None)):
        t = w.completed(f"Finished {n}", hours=n)
        w.store.add_session(t, f"c{n}", "m-lead")
        if spent:
            w.runner.spent[f"c{n}"] = spent
    w.sup.tick()
    page = ui("#completed")
    expect(row(page, "Finished 0")).to_contain_text("app· T1· $1.14")
    expect(row(page, "Finished 1")).to_contain_text("app· T2· at least $2.00")
    expect(row(page, "Finished 2")).not_to_contain_text("$")


def test_the_queue_page_ends_with_the_last_completed_tasks(w, ui):
    three(w)
    for n in range(6):
        w.completed(f"Finished {n}", push=f"Shipped {n}", days=n + 1)
    page = ui()
    section = page.get_by_role("region", name="Completed tasks")
    rows = section.get_by_role("button", name=re.compile("Shipped|Finished"))
    expect(rows).to_have_count(0)
    button(page, "Completed").click()
    expect(rows).to_have_count(5)
    expect(rows.first).to_contain_text("Shipped 0")
    expect(section.get_by_role("heading")).to_have_count(0)
    rows.nth(1).click()
    # A change on the queue closes neither the list nor the row.
    w.completed("Newest", push="Newest shipped")
    w.ask(w.task("Four", "Four"), "Four question?")
    expect(card(page, "Four question?")).to_be_visible()
    expect(row(page, "Newest shipped")).to_be_visible()
    expect(row(page, "Shipped 1")).to_have_attribute("aria-expanded", "true")
    expect(section.get_by_text("Adds it.")).to_be_visible()
    section.get_by_role("link", name="Show all").click()
    expect(page).to_have_url(re.compile("#completed$"))
    row(page, "Shipped 5")


def test_without_completed_tasks_there_is_only_an_empty_page(w, ui):
    w.task()
    page = ui()
    expect(page.get_by_text("Nothing needs you!")).to_be_visible()
    expect(button(page, "Completed")).to_have_count(0)
    dock(page).get_by_role("link", name="Completed").click()
    expect(page.get_by_text("No completed tasks yet.")).to_be_visible()
    expect(page.locator('[data-sketch="completed"]')).to_be_visible()


def test_a_failed_load_says_so_and_tries_again(w, ui):
    w.completed("Add login", push="Let people sign in")
    page = ui()
    page.route("**/api/completed", lambda r: r.fulfill(status=500, body="{}"))
    button(page, "Completed").click()
    expect(page.get_by_text("Failed (500).")).to_be_visible()
    row(page, "Add login")
    page.unroute("**/api/completed")
    ui("#completed")  # the same page goes on, so this is not a reload
    row(page, "Let people sign in")


def test_tab_goes_from_the_projects_to_the_first_row_in_view(w, ui):
    for n in range(20):
        w.completed(f"Finished {n:02}", hours=n + 1)
    page = ui("#completed")
    page.get_by_role("tab", name="All").focus()
    page.keyboard.press("Tab")
    expect(row(page, "Finished 00")).to_be_focused()
    for _ in range(19):
        page.keyboard.press("Tab")
    expect(row(page, "Finished 19")).to_be_focused()
    header = page.locator("main header").bounding_box()
    for _ in range(19):
        page.keyboard.press("Shift+Tab")
        top = page.evaluate("document.activeElement.getBoundingClientRect().top")
        assert top >= header["y"] + header["height"]
    expect(row(page, "Finished 00")).to_be_focused()


def test_completed_fits_a_narrow_window(w, ui, page):
    page.set_viewport_size({"width": 400, "height": 700})
    for n in range(6):
        w.completed("A long title that needs two lines here", f"a-long-project-{n}", hours=n)
    ui("#completed")
    main = page.get_by_role("main")
    expect(main.get_by_role("tab").first).to_be_visible()
    assert main.evaluate("e => e.scrollWidth - e.clientWidth") == 0
    main.get_by_role("tabpanel").get_by_role("button").first.click()
    expect(main.get_by_role("link", name="View task")).to_be_in_viewport()


def test_an_approved_push_stays_working(w, ui):
    t = w.task()
    w.request_push(t)
    page = ui()
    bar = dock(page)
    board = page.get_by_role("list", name="Unfinished tasks")
    bar.get_by_role("button", name=re.compile("^app")).click()
    expect(bar.get_by_title("1 needs you")).to_be_visible()
    button(page, "Approve and merge").click()
    expect(page.get_by_text("Pushed, merges when checks pass")).to_be_visible()
    # cabana has not looked at the pull request yet.
    expect(board.get_by_role("listitem").nth(2)).to_have_text("1 working")
    dock(page)
    expect(bar.get_by_title("1 working")).to_be_visible()


def test_a_folded_project_counts_every_unfinished_task(w, ui):
    w.task("Idle", "Idle", start=False)
    w.ops.close(w.task("Waiting", "Waiting", start=False), "waiting", "vendor")
    w.ops.close(w.task("Blocked", "Blocked", start=False), "blocked", "a key")
    w.ops.done_step(w.task("Finished", "Finished"), "Found it.")
    late = w.task("Late", "Late")
    w.ops.answer(w.ask(late), "a")
    w.store.set("message", w.store.pending()[0]["id"], error="network", tried_at="2030")
    page = ui()
    summary = side(page).get_by_role("img", name=re.compile("^All projects"))
    expect(summary).to_have_accessible_name(
        "All projects, 1 needs you, 2 stopped, blocked or retrying, 2 idle, waiting or not started"
    )
    bar = dock(page)
    expect(summary).to_have_count(0)
    fold = bar.get_by_role("button", name=re.compile("^app"))
    fold.click()
    for label in ("1 needs you", "2 stopped, blocked or retrying"):
        expect(bar.get_by_title(label)).to_be_visible()
    button(bar, "Waiting").click()
    expect(bar.get_by_role("link", name="Waiting")).to_be_visible()  # each tab folds its own
    fold.click()
    expect(bar.get_by_title("1 idle or waiting")).to_be_visible()
    button(bar, "Backlog").click()
    expect(button(bar, "app, 1 saved task")).to_be_visible()
    expect(bar.get_by_role("link", name="Idle, not started")).to_be_visible()
    page.reload()
    expect(dock(page).get_by_title("1 needs you")).to_be_visible()  # it stays folded


def test_counts_in_the_closed_sidebar_can_be_vertical(w, ui):
    w.task()
    page = ui()
    count = side(page).get_by_role("img", name=re.compile("^All projects")).locator("span")
    expect(count).to_have_css("flex-direction", "row")
    look(page, "Vertical")
    page.reload()
    expect(count).to_have_css("flex-direction", "column")


def test_the_tab_follows_the_open_task(w, ui):
    w.task()
    late = w.task("Later", "Later", start=False)
    page = ui(f"#task/{late}")
    bar = dock(page)
    backlog, active = button(bar, "Backlog"), button(bar, "Active")
    expect(active).to_have_text("Active 1")
    expect(backlog).to_have_text("Backlog 1")
    expect(backlog).to_have_attribute("aria-pressed", "true")
    expect(bar.get_by_role("link", name="Later")).to_have_attribute("aria-current", "page")
    w.ops.start(late)
    expect(active).to_have_text("Active 2")
    expect(backlog).to_have_text("Backlog 0")
    expect(active).to_have_attribute("aria-pressed", "true")
    button(bar, "Waiting").click()
    w.ops.close(late, "waiting", "vendor", force=True)
    expect(button(bar, "Waiting")).to_have_text("Waiting 1")
    expect(bar.get_by_role("link", name="Later")).to_contain_text("Waiting: vendor")
    backlog.click()  # another tab than the task's stays
    w.ops.close(late, "blocked", "a key", force=True)
    page.get_by_role("main").get_by_text("Blocked: a key").wait_for()
    expect(backlog).to_have_attribute("aria-pressed", "true")
    page.goto(f"{w.url}/#task/1")
    expect(active).to_have_attribute("aria-pressed", "true")


def test_the_search_icon_of_a_project_searches_it(w, ui):
    w.ask(w.task())
    w.ops.close(w.task("Vendor", "Vendor", start=False), "waiting", "vendor")
    for n in range(12):
        w.task(f"Idea {n}", f"Idea {n}", start=False)
    w.completed("Shipped", days=1)
    w.ops.done(w.task("Other", "Other", "website", start=False))
    page = ui()
    dock(page).get_by_role("button", name="Search app").click()
    bar = page.get_by_role("form", name="Search or start a task")
    tagged(bar, "app")
    focused(page, bar.get_by_label("Search or describe a task"))
    for group in ("Active · 1", "Waiting · 1", "Backlog · 12", "Completed · 1"):
        expect(bar.get_by_text(group)).to_have_count(1)
    rows = bar.get_by_role("option")
    expect(rows).to_have_count(16)  # Completed starts open, below the rest
    expect(rows.last).to_contain_text("Shipped")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    expect(button(bar, "Hide")).to_be_visible()
    page.keyboard.press("Enter")
    expect(rows).to_have_count(15)
    expect(button(bar, "Show")).to_be_visible()
    page.keyboard.press("Enter")
    expect(rows).to_have_count(16)
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(heading(page, "Shipped")).to_be_visible()


def test_a_projects_search_ends_with_its_links(w, ui):
    task = w.task()
    for n in range(5):
        w.store.add_link(task, f"https://example.com/spec/{n}", f"Spec {n}")
    w.completed("Shipped", days=1)
    w.store.add_link(
        w.task("Site", "Site", "website", start=False), "https://example.com/site", "Site"
    )
    page = ui()
    dock(page).get_by_role("button", name="Search app").click()
    bar = page.get_by_role("form", name="Search or start a task")
    expect(bar.get_by_text("Links · 5")).to_have_count(1)
    rows = bar.get_by_role("option")
    expect(rows).to_have_count(7)  # Login, Completed, Shipped and the four newest links
    expect(rows.nth(2)).to_contain_text("Shipped")
    for n, spec in ((3, "Spec 4"), (6, "Spec 1")):
        expect(rows.nth(n)).to_contain_text(spec)
    expect(rows.first).to_have_attribute("aria-selected", "true")


def test_a_projects_row_folds_it(w, ui, browser):
    w.task()
    page = ui()
    bar = dock(page)
    fold = bar.get_by_role("button", name=re.compile("^app"))
    search = bar.get_by_role("button", name="Search app")
    expect(search).to_have_css("opacity", "0")
    bar.get_by_text("app", exact=True).click()
    expect(fold).to_have_attribute("aria-expanded", "false")
    expect(search).to_have_css("opacity", "1")
    box = fold.bounding_box()
    fold.click(position={"x": box["width"] / 2, "y": box["height"] / 2})
    expect(fold).to_have_attribute("aria-expanded", "true")
    expect(page.get_by_role("option")).to_have_count(0)
    page.mouse.move(900, 600)
    fold.focus()
    page.keyboard.press("Tab")
    focused(page, search)
    expect(search).to_have_css("opacity", "1")
    context = browser.new_context(
        has_touch=True, is_mobile=True, viewport={"width": 1100, "height": 800}
    )
    touch = context.new_page()
    touch.goto(w.url)
    expect(side(touch).get_by_role("button", name="Search app")).to_have_css("opacity", "1")
    context.close()


def test_a_project_links_to_its_repository(w, ui):
    w.task()
    w.sup.refresh()
    page = ui()
    row = dock(page).get_by_role("button", name=re.compile("^app"))
    link = side(page).get_by_role("link", name="Open app on GitHub")
    expect(row).to_be_visible()
    expect(link).to_have_count(0)  # its remote is a folder
    header = dock(page).get_by_role("heading", name=re.compile("^app"))
    icons = header.locator("svg")
    expect(icons).to_have_count(3)  # arrow, search, folder
    icons.last.click()
    expect(row).to_have_attribute("aria-expanded", "false")
    icons.last.click()
    expect(row).to_have_attribute("aria-expanded", "true")
    sh("git", "remote", "set-url", "origin", "git@github.com:me/app.git", cwd=w.repo)
    w.sup.refresh()
    expect(link).to_have_attribute("href", "https://github.com/me/app")
    expect(link).to_have_attribute("target", "_blank")
    row.click()
    expect(row).to_have_attribute("aria-expanded", "false")
    expect(link).to_be_visible()


# dialogs


def composer(page):
    """Opens the bar at the top."""
    bar = page.get_by_role("form", name="Search or start a task")
    is_closed(bar)
    bar.get_by_label("Search or describe a task").click()
    is_open(bar)
    return bar


def is_open(bar):
    expect(button(bar, "Options")).to_be_visible()


def is_closed(bar):
    """Closed, it is only a text field."""
    expect(button(bar, "Options")).to_have_count(0)


def project(page, name):
    bar = page.get_by_role("form", name="Search or start a task")
    bar.get_by_role("button", name=re.compile("^Project")).click()
    bar.get_by_role("option", name=name).click()
    focused(page, page.get_by_label("Search or describe a task"))


def add_name(page, name):
    page.keyboard.type("/name")
    page.keyboard.press("Enter")
    focused(page, page.get_by_label("Short name"))
    page.keyboard.type(name)
    page.keyboard.press("Enter")
    focused(page, page.get_by_label("Search or describe a task"))


def tagged(bar, *names):
    """These options are set, and no others."""
    expect(bar.get_by_role("button", name=re.compile("^Remove "))).to_have_count(len(names))
    for name in names:
        expect(button(bar, f"Remove {name}")).to_be_visible()


def bar_level(bar):
    return bar.get_by_role("button", name=re.compile("^Workflow: "))


def task_workflow(page):
    return page.get_by_title("Task workflow")


def bar_agent(bar):
    return bar.get_by_role("button", name=re.compile("^Agent: "))


def bar_model(bar, words):
    """Picks the lead model in the bar."""
    bar.get_by_label("Lead model").click()
    bar.get_by_label("Search models").fill(words)
    bar.page.keyboard.press("Enter")
    focused(bar.page, bar.get_by_label("Search or describe a task"))


def test_new_task(w, ui):
    page = ui()
    bar = composer(page)
    expect(button(bar, "Search")).to_be_disabled()  # no tasks and no text yet
    page.keyboard.type("Fix the footer, see https://example.com/footer.")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("It overlaps the page.")
    expect(bar.locator("[data-links] span")).to_have_text("https://example.com/footer")
    expect(bar.get_by_label("Lead model")).to_have_text(
        "Fake lead"
    )  # before you pick a project too
    page.keyboard.type(" /mockup")
    page.keyboard.press("Enter")
    add_name(page, "Footer")
    project(page, "website")
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    button(bar, "Start task").click()
    expect(heading(page, "Footer")).to_be_visible()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    expect(page.get_by_text("Show me a mockup before you build.")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["project"]) == (
        "Fix the footer, see https://example.com/footer.",
        "website",
    )
    assert t["body"].startswith("It overlaps the page.")
    assert [x["url"] for x in w.store.links(t["id"])] == ["https://example.com/footer"]
    assert w.runner.started
    bar = composer(page)  # the next one starts empty
    expect(bar.get_by_label("Search or describe a task")).to_have_value("")
    tagged(bar)


def test_the_handoff_plays_once_after_you_submit(w, ui):
    page = ui()
    page.clock.install()
    bar = composer(page)
    page.keyboard.type("Fix the footer")
    project(page, "website")
    button(bar, "Start task").click()
    sketch = page.locator('[data-sketch="handoff"]')
    expect(sketch).to_be_visible()
    page.clock.run_for(9000)
    expect(sketch).to_have_count(0)
    expect(heading(page, "Fix the footer")).to_be_visible()


def test_leaving_the_page_ends_the_handoff(w, ui):
    page = ui()
    bar = composer(page)
    page.keyboard.type("Fix the footer")
    project(page, "website")
    button(bar, "Start task").click()
    sketch = page.locator('[data-sketch="handoff"]')
    expect(sketch).to_be_visible()
    page.evaluate("location.hash = 'links'")
    expect(sketch).to_have_count(0)
    page.evaluate("location.hash = 'task/1'")
    expect(heading(page, "Fix the footer")).to_be_visible()
    expect(sketch).to_have_count(0)


def test_new_task_by_keyboard_alone(w, ui):
    page = ui()
    page.keyboard.press("Meta+k")
    text = page.get_by_label("Search or describe a task")
    page.keyboard.type("@")
    menu = page.get_by_role("listbox", name="Projects").get_by_role("option")
    expect(menu).to_have_text(
        ["app0 tasks", "website0 tasks", "No projectSearch, or save for later", "Add project"]
    )
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(button(page, "Remove website")).to_be_visible()
    page.keyboard.type("Fix the footer /mo")
    page.keyboard.press("Tab")
    tagged(page, "website", "Mockup first")
    add_name(page, "Footer")
    tagged(page, "website", "Mockup first", "Footer")
    expect(text).to_have_value("Fix the footer ")
    page.keyboard.press("Enter")
    expect(heading(page, "Footer")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["name"], t["project"]) == ("Fix the footer", "Footer", "website")


def test_save_for_later(w, ui):
    page = ui()
    bar = composer(page)
    page.keyboard.type("/save")
    expect(page.get_by_role("listbox", name="Options").get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")
    tagged(bar, "Save for later")
    expect(button(bar, "Save for later").last).to_be_disabled()  # no text yet
    page.keyboard.type("/save")
    page.keyboard.press("Enter")
    tagged(bar)
    page.keyboard.type("/save Fix the footer @app")  # in one go
    page.keyboard.press("Enter")
    tagged(bar, "Save for later", "app")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    expect(page.get_by_text("Not started").first).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["project"]) == ("Fix the footer", "app")
    assert not w.runner.started
    bar = composer(page)  # the next one starts right away again
    tagged(bar)


def test_save_without_a_project_and_assign_it_later(w, ui):
    page = ui()
    bar = composer(page)
    expect(dock(page).get_by_role("button", name=re.compile("^No project"))).to_have_count(0)
    bar.get_by_label("Search or describe a task").click()
    page.keyboard.type("Fix the footer /save")
    page.keyboard.press("Enter")
    expect(button(bar, "Save for later").last).to_be_enabled()
    expect(bar.get_by_role("status")).to_have_count(0)
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_text("No project / T1")).to_be_visible()
    expect(button(page, "Start")).to_have_count(0)
    group = dock(page).get_by_role("button", name=re.compile("^No project"))
    expect(group).to_be_visible()  # the tab follows the open task
    main.get_by_role("combobox", name="Project").click()
    page.get_by_role("option", name="website", exact=True).click()
    expect(main.get_by_text("website / T1")).to_be_visible()
    expect(button(page, "Start")).to_be_visible()
    expect(main.get_by_role("combobox", name="Project")).to_have_count(0)
    expect(group).to_have_count(0)
    assert w.store.task(1)["project"] == "website"
    assert not w.runner.started


def test_no_project_searches_and_saves(w, ui):
    w.task("Loose idea", "Loose idea", "", start=False)
    w.task("App idea", "App idea", start=False)
    page = ui()
    bar = composer(page)
    page.keyboard.type("@no")
    expect(bar.get_by_role("option")).to_have_text(["No projectSearch, or save for later"])
    page.keyboard.press("Enter")
    tagged(bar, "No project")
    rows = bar.get_by_role("option")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Loose idea")
    page.keyboard.type("idea")
    expect(rows).to_have_count(2)
    expect(rows.last).to_contain_text("Save new task for later")
    page.keyboard.press("ArrowDown")
    expect(button(bar, "Save for later")).to_be_enabled()
    expect(button(bar, "Task actions")).to_have_count(0)  # it cannot start
    page.keyboard.press("Enter")
    expect(heading(page, "idea")).to_be_visible()
    assert (w.store.task(3)["title"], w.store.task(3)["project"]) == ("idea", "")
    assert not w.runner.started


def test_no_project_in_the_sidebar_searches_it(w, ui):
    w.task("Loose idea", "Loose idea", "", start=False)
    w.task("App idea", "App idea", start=False)
    page = ui()
    button(dock(page), "Backlog").click()
    dock(page).get_by_role("button", name="Search No project").click()
    bar = page.get_by_role("form", name="Search or start a task")
    tagged(bar, "No project")
    focused(page, bar.get_by_label("Search or describe a task"))
    expect(bar.get_by_role("option")).to_have_count(1)
    expect(bar.get_by_role("option")).to_contain_text("Loose idea")


def test_a_project_replaces_no_project(w, ui):
    page = ui()
    bar = composer(page)
    project(page, "No project")
    page.keyboard.type("Fix the footer")
    expect(button(bar, "Save for later")).to_be_enabled()
    page.keyboard.type(" @app")
    page.keyboard.press("Enter")
    tagged(bar, "app")
    button(bar, "Start task").click()
    expect(heading(page, "Fix the footer")).to_be_visible()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.store.task(1)["project"] == "app"
    assert w.runner.started


def test_a_match_can_still_become_a_new_task(w, ui):
    w.task()
    page = ui()
    bar = composer(page)
    rows = page.get_by_role("listbox", name="Matching tasks").get_by_role("option")
    page.keyboard.type("login")
    expect(rows).to_have_count(2)
    expect(rows.last).to_contain_text("New task")
    rows.last.hover()  # the mouse alone does not change what Enter does
    expect(rows.first).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowDown")
    button(bar, "New task").click()
    expect(rows).to_have_count(0)
    button(bar, "Task actions").click()
    button(bar, "Save for later").click()
    tagged(bar, "Save for later")
    page.keyboard.press("Enter")
    expect(heading(page, "login")).to_be_visible()
    assert (w.store.task(2)["title"], w.store.task(2)["project"]) == ("login", "")
    assert len(w.runner.started) == 1  # only the first task's


def test_level_is_yours_or_the_leads(w, ui):
    page = ui()
    bar = composer(page)
    level = bar_level(bar)
    expect(level).to_have_text("Auto")
    level.click()
    expect(page.get_by_role("option", name="Auto")).to_be_visible()
    page.keyboard.press("Escape")  # only the menu closes
    expect(page.get_by_role("option", name="Auto")).to_have_count(0)
    expect(level).to_be_visible()
    level.click()
    page.get_by_role("option", name="Complex").click()
    expect(level).to_have_text("Complex")
    focused(page, bar.get_by_label("Search or describe a task"))
    page.keyboard.type("Fix it /simple")
    page.keyboard.press("Tab")
    expect(level).to_have_text("Simple")
    project(page, "app")
    button(bar, "Start task").click()
    expect(task_workflow(page)).to_have_text("Simple, your choice")
    [t] = w.store.tasks()
    assert (t["workflow"], t["workflow_by"]) == ("simple", "user")
    expect(bar_level(composer(page))).to_have_text("Auto")
    other = w.task()
    page.goto(f"{w.url}/#task/{other}")
    expect(heading(page, "Login")).to_be_visible()
    expect(task_workflow(page)).to_have_count(0)
    w.store.choose_workflow(other, "complex")
    expect(task_workflow(page)).to_have_text("Complex, lead’s choice")


def test_your_own_workflow(w, ui):
    folder = w.ops.cfg.home / "workflows"
    folder.mkdir(exist_ok=True)
    text = "---\ndescription: Check the lock files\nmodel: strong\n---\nCheck them."
    (folder / "lock-audit.md").write_text(text)
    (folder / "broken.md").write_text("No header")
    page = ui()
    bar = composer(page)
    bar_level(bar).click()
    expect(page.get_by_role("option", name="Lock audit")).to_contain_text("Check the lock files")
    expect(page.get_by_role("option", name="Broken")).to_have_count(0)
    page.keyboard.press("Escape")
    page.keyboard.type("Look /lock-audit")
    page.keyboard.press("Tab")
    expect(bar_level(bar)).to_have_text("Lock audit")
    expect(bar.get_by_label("Lead model")).to_contain_text("Fake strong")
    button(bar, "Remove Lock audit").click()
    bar.get_by_label("Search or describe a task").fill("")
    project(page, "app")
    dictate(page, "Look at them, slash lock audit.")
    expect(bar_level(bar)).to_have_text("Lock audit")
    button(bar, "Start task").click()
    expect(task_workflow(page)).to_have_text("Lock audit, your choice")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "m-strong")]
    composer(page)
    page.keyboard.type("/guide")
    page.keyboard.press("Enter")
    guide = page.get_by_role("region", name="Workflows")
    expect(guide.get_by_text("/lock-audit")).to_be_visible()
    expect(guide.get_by_role("status")).to_contain_text("workflows/broken.md needs a header")


def test_quick_moves_the_task_to_cursor(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    project(page, "app")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    bar.get_by_label("Search or describe a task").focus()
    page.keyboard.type("Fix it /quick")
    page.keyboard.press("Tab")
    expect(bar_level(bar)).to_have_text("Quick")
    expect(bar_agent(bar).get_by_title("Cursor")).to_be_visible()
    expect(bar.get_by_label("Lead model")).to_contain_text("claude-opus-5-5-low-fast")
    button(bar, "Remove Quick").click()
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    bar.get_by_label("Search or describe a task").fill("")
    dictate(page, "Fix it, make it quick.")
    expect(bar_agent(bar).get_by_title("Cursor")).to_be_visible()
    button(bar, "Start task").click()
    expect(task_workflow(page)).to_have_text("Quick, your choice")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "claude-opus-5-5-low-fast")]


def test_another_agent_ends_quick(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    project(page, "app")
    text = bar.get_by_label("Search or describe a task")
    text.focus()
    for command in ("Fix it /quick", " /claude"):
        page.keyboard.type(command)
        page.keyboard.press("Tab")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    expect(bar_level(bar)).to_have_text("Auto")
    tagged(bar, "app")
    page.keyboard.type(" /quick")  # and quick again drops the agent
    page.keyboard.press("Tab")
    expect(bar_agent(bar).get_by_title("Cursor")).to_be_visible()
    pick_bar_agent(bar, "Claude Code")
    tagged(bar, "app")
    button(bar, "Start task").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("claude-code", "claude-opus-5-6@low")]
    [t] = w.store.tasks()
    assert t["workflow"] is None


def test_codex_keeps_quick(w, ui):
    page = ui()
    bar = composer(page)
    project(page, "app")
    bar.get_by_label("Search or describe a task").focus()
    for command in ("Fix it /codex", " /quick"):
        page.keyboard.type(command)
        page.keyboard.press("Tab")
    expect(bar_agent(bar).get_by_title("Codex")).to_be_visible()
    expect(bar_level(bar)).to_have_text("Quick")
    pick_bar_agent(bar, "Cursor")
    expect(bar_level(bar)).to_have_text("Quick")
    pick_bar_agent(bar, "Codex")
    expect(bar_level(bar)).to_have_text("Quick")
    button(bar, "Start task").click()
    expect(task_workflow(page)).to_have_text("Quick, your choice")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("codex", "gpt-6.3-astra@low")]
    assert w.runner.fast == ["s1"]


def test_quick_without_cursor_stays_on_the_projects_agent(w, ui, monkeypatch):
    use_claude(w)
    monkeypatch.setattr(config, "has_cursor", lambda: False)
    page = ui()
    bar = composer(page)
    project(page, "app")
    dictate(page, "Fix it, make it quick.")
    expect(bar_level(bar)).to_have_text("Quick")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    button(bar, "Start task").click()
    expect(task_workflow(page)).to_have_text("Quick, your choice")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("claude-code", "claude-opus-5-6@low")]


def test_pick_the_quick_model_of_codex(w, ui):
    page = ui()
    dialog = models_dialog(page)
    models_tab(dialog, "Codex").click()
    expect(dialog.get_by_label("Quick model")).to_contain_text("gpt-6.3-astra")
    search_model(page, dialog, "Quick", "sol")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    assert config.load(w.ops.cfg.home).quick == config.QUICK | {"codex": "gpt-6.2-sol@low"}


def test_another_model_ends_quick(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    project(page, "app")
    dictate(page, "Fix it, make it quick.")
    tagged(bar, "app", "Quick")
    bar.get_by_label("Lead model").click()
    page.keyboard.type("grok high")
    page.get_by_role("option", name="Grok 4.7 High").click()
    tagged(bar, "app")
    expect(bar_agent(bar).get_by_title("Cursor")).to_be_visible()  # the model's own agent
    button(bar, "Start task").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "grok-4.7-high")]


def test_another_agent_ends_quick_on_a_saved_task(w, ui):
    use_claude(w)
    t = w.store.new_task("Fix it", "app", name="Fix it", workflow="quick")
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    workflow = main.get_by_role("combobox", name="Workflow")
    expect(workflow).to_have_text("Quick")
    pick_agent(page, main, "Claude Code")
    expect(workflow).to_have_text("Auto")


def test_pick_the_model_of_quick_tasks(w, ui):
    page = ui()
    dialog = models_dialog(page)
    expect(dialog.get_by_label("Quick model")).to_contain_text("claude-opus-5-5-low-fast")
    search_model(page, dialog, "Quick", "grok high")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    assert config.load(w.ops.cfg.home).quick["cursor"] == "grok-4.7-high"
    choose(page, dialog.get_by_label("Settings for"), "app")
    expect(dialog.get_by_label("Lead model")).to_have_count(0)
    expect(dialog.get_by_label("Quick model")).to_have_count(0)


def test_pick_the_lead_of_a_new_task(w, ui):
    page = ui()
    bar = composer(page)
    lead = bar.get_by_label("Lead model")
    lead.click()
    expect(page.get_by_label("Search models")).to_be_visible()
    page.keyboard.press("Escape")  # only the list closes
    expect(page.get_by_label("Search models")).to_have_count(0)
    expect(lead).to_be_visible()
    bar_model(bar, "opus max")
    expect(lead).to_have_text("Claude Opus 5.6 Max")
    focused(page, bar.get_by_label("Search or describe a task"))
    page.keyboard.type("Fix it")
    project(page, "app")
    expect(lead).to_have_text("Claude Opus 5.6 Max")
    button(bar, "Start task").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_title("Lead model")).to_have_text("claude-opus-5-6-max")
    expect(main.get_by_title("Lead model").get_by_role("combobox")).to_have_count(0)
    assert w.runner.agents == [("cursor", "claude-opus-5-6-max")]
    expect(main.get_by_role("img", name="Cursor")).to_be_visible()
    expect(composer(page).get_by_label("Lead model")).to_have_text("Fake lead")


def test_a_picked_lead_stays_with_its_agent(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    lead, effort = bar.get_by_label("Lead model"), bar.get_by_label("Lead effort")
    agent = bar_agent(bar)
    expect(agent.get_by_title("Cursor")).to_be_visible()
    bar_model(bar, "opus max")
    project(page, "app")
    expect(lead).to_have_text("Claude Opus 5.6")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    expect(effort).to_have_text("Low")
    effort.click()
    page.get_by_role("option", name="High", exact=True).click()
    expect(effort).to_have_text("High")
    bar.get_by_label("Search or describe a task").click()
    page.keyboard.type("Fix it")
    button(bar, "Start task").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("claude-code", "claude-opus-5-6@high")]


def use_claude(w):
    claude = {r: "claude-opus-5-6@low" for r in config.ROLES}
    config.save_models(w.ops.cfg.home, "app", "claude-code", claude)
    w.ops.cfg.reload()


def without_cursor(w):
    """As on a computer that was set up with Claude Code. Cursor has no models there."""
    path = w.ops.cfg.home / "config.toml"
    claude = config.STANDARD["claude-code"]
    path.write_text(config.edited(path.read_text(), None, "claude-code", claude))
    w.ops.cfg.reload()


def test_model_command(w, ui):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    lead = bar.get_by_label("Lead model")
    rows = page.get_by_role("listbox", name=re.compile("Lead model|Models")).get_by_role("option")
    expect(lead).to_have_text("Fake lead")
    page.keyboard.type("Fix the footer /mod")
    page.keyboard.press("Enter")
    expect(text).to_have_value("Fix the footer /model ")
    expect(rows.first).to_contain_text("Fake lead")  # Enter would change nothing
    page.keyboard.type("opus")
    expect(rows).to_have_count(5)
    page.keyboard.type(" max")
    expect(rows).to_have_count(1)
    page.keyboard.press("Enter")
    expect(lead).to_have_text("Claude Opus 5.6 Max")
    expect(text).to_have_value("Fix the footer")
    focused(page, text)
    page.keyboard.type(" /model sonet")  # close enough
    expect(rows.first).to_contain_text("Claude Sonnet 5.6 Low")
    page.keyboard.press("Enter")
    expect(lead).to_have_text("Claude Sonnet 5.6 Low")
    project(page, "app")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "claude-sonnet-5-6-low")]


def test_model_command_before_the_text(w, ui):
    page = ui()
    bar = composer(page)
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    page.keyboard.type("/model opus 5.6 high fix the footer")
    page.keyboard.press("Enter")
    expect(bar.get_by_label("Lead model")).to_have_text("Claude Opus 5.6 High")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("fix the footer")


def test_model_command_without_a_match_stays_text(w, ui):
    page = ui()
    bar = composer(page)
    page.keyboard.type("Add a /model command")
    expect(bar.get_by_role("status")).to_contain_text("No model matches")
    expect(page.get_by_role("listbox", name=re.compile("Lead model|Models"))).to_have_count(0)
    project(page, "app")
    page.keyboard.press("Enter")
    expect(heading(page, "Add a /model command")).to_be_visible()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "m-lead")]


def test_a_model_name_in_the_text_is_offered(w, ui):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    lead = bar.get_by_label("Lead model")
    rows = page.get_by_role("listbox", name=re.compile("Lead model|Models")).get_by_role("option")
    project(page, "app")
    page.keyboard.type("Fix the footer using opus")
    expect(rows).to_have_count(5)
    expect(page.get_by_role("option", selected=True)).to_have_count(0)  # Enter starts the task
    page.keyboard.press("Tab")
    expect(lead).to_have_text("Claude Opus 5.6 Low")
    expect(text).to_have_value("Fix the footer")
    # The standard one puts the words back.
    bar_model(bar, "fake lead")
    expect(text).to_have_value("Fix the footer using opus")
    expect(rows).to_have_count(5)
    page.keyboard.press("Escape")
    expect(rows).to_have_count(0)
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer using opus")).to_be_visible()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "m-lead")]


@pytest.mark.parametrize(
    "said, left, model",
    [
        ("Fix the footer, opus 5.6 max.", "Fix the footer.", "Claude Opus 5.6 Max"),
        ("Fix it. Use opus five point six extra high", "Fix it.", "Claude Opus 5.6 Extra High"),
        ("Opus 5.6 low: fix the footer", "fix the footer", "Claude Opus 5.6 Low"),
        ("Slash model opus 5.6 high, fix it", "fix it", "Claude Opus 5.6 High"),
        ("Fix the footer, auto model", "Fix the footer", "Auto"),
        ("Fix it, use auto model", "Fix it", "Auto"),
        # Not one whole name, or part of the work
        ("Fix the footer, opus", None, None),
        ("Fix the footer, auto", None, None),
        ("Auto: fix the save", None, None),
        ("Turn on auto save, use auto", None, None),
        ("Upgrade the app to opus 5.6 max", None, None),
        ("Compare them, opus 5.6 max, sonnet 5.6 max", None, None),
    ],
)
def test_a_whole_model_name_sets_the_lead(w, ui, said, left, model):
    page = ui()
    bar = composer(page)
    lead = bar.get_by_label("Lead model")
    expect(lead).to_have_text("Fake lead")
    dictate(page, said)
    expect(bar.get_by_label("Search or describe a task")).to_have_value(left or said)
    expect(lead).to_have_text(model or "Fake lead")


@pytest.mark.parametrize("typed", ["auto", "Fix the auto save", "Fix it on auto", "/model autp"])
def test_auto_is_never_offered_by_accident(w, ui, typed):
    page = ui()
    bar = composer(page)
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    page.keyboard.type(typed)
    expect(bar.get_by_label("Search or describe a task")).to_have_value(typed)
    expect(page.get_by_role("option", name=re.compile("^Auto"))).to_have_count(0)


def test_auto_with_the_command(w, ui):
    page = ui()
    bar = composer(page)
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    page.keyboard.type("Fix it /model auto")
    page.keyboard.press("Enter")
    expect(bar.get_by_label("Lead model")).to_have_text("Auto")


def test_a_named_model_follows_the_projects_agent(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    lead, effort = bar.get_by_label("Lead model"), bar.get_by_label("Lead effort")
    expect(lead).to_have_text("Fake lead")
    dictate(page, "In app, fix it, opus 5.6 max")  # the model is read with the project's list
    expect(text).to_have_value("fix it")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    expect(effort).to_have_text("Max")
    project(page, "website")  # on Cursor, so the name is read again
    expect(text).to_have_value("fix it, opus 5.6 max")
    expect(lead).to_have_text("Fake lead")
    page.keyboard.press("Enter")
    expect(lead).to_have_text("Claude Opus 5.6 Max")
    expect(text).to_have_value("fix it")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("cursor", "claude-opus-5-6-max")]


def pick_agent(page, where, name):
    where.get_by_label("Agent for this task").click()
    page.get_by_role("option", name=name).click()
    expect(where.get_by_label("Agent for this task").get_by_title(name)).to_be_visible()


def pick_bar_agent(bar, name):
    bar_agent(bar).click()
    bar.get_by_role("option", name=name).click()
    expect(bar_agent(bar).get_by_title(name)).to_be_visible()


def test_switch_the_agent_of_a_new_task(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    project(page, "website")
    page.keyboard.type("Fix it")
    pick_bar_agent(bar, "Claude Code")
    focused(page, text)
    expect(bar.get_by_label("Lead model")).to_have_text("Claude Opus 5.6")  # Claude's standard
    expect(bar.get_by_label("Lead effort")).to_have_text("Low")
    bar.get_by_label("Lead model").click()
    expect(page.get_by_role("option")).to_have_count(4)  # only Claude's
    page.keyboard.press("Escape")
    text.press("End")
    page.keyboard.type(" /model sonnet")
    expect(
        page.get_by_role("listbox", name=re.compile("Lead model|Models")).get_by_role("option")
    ).to_have_count(2)
    page.keyboard.press("Enter")
    expect(bar.get_by_label("Lead model")).to_have_text("Claude Sonnet 5.6")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("claude-code", "claude-sonnet-5-6@low")]
    expect(bar_agent(composer(page)).get_by_title("Cursor")).to_be_visible()


def test_agent_commands(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    agent, lead = bar_agent(bar), bar.get_by_label("Lead model")
    expect(lead).to_have_text("Fake lead")
    page.keyboard.type("/claude Fix it /cur")  # in one go
    expect(agent.get_by_title("Claude Code")).to_be_visible()
    expect(lead).to_have_text("Claude Opus 5.6")
    page.keyboard.press("Enter")
    expect(agent.get_by_title("Cursor")).to_be_visible()
    expect(lead).to_have_text("Fake lead")
    page.keyboard.type("/claude")
    page.keyboard.press("Enter")
    page.keyboard.type("/model sonnet")
    page.keyboard.press("Enter")
    project(page, "website")
    expect(text).to_have_value("Fix it")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    assert w.runner.agents == [("claude-code", "claude-sonnet-5-6@low")]


def test_a_dictated_agent_decides_which_models_there_are(w, ui):
    use_claude(w)
    page = ui()
    bar = composer(page)
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    dictate(page, "Slash claude fix the cursor, opus 5.6 max")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("fix the cursor")
    expect(bar_agent(bar).get_by_title("Claude Code")).to_be_visible()
    expect(bar.get_by_label("Lead effort")).to_have_text("Max")


def test_codex_models_by_name(w, ui):
    codex = {r: "gpt-6.2-astra@low" for r in config.ROLES}
    config.save_models(w.ops.cfg.home, "app", "codex", codex)
    w.ops.cfg.reload()
    page = ui()
    bar = composer(page)
    expect(bar.get_by_label("Lead model")).to_have_text("Fake lead")
    dictate(page, "Slash codex fix the cursor, GPT 6.2 Sol ultra")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("fix the cursor")
    expect(bar_agent(bar).get_by_title("Codex")).to_be_visible()
    expect(bar.get_by_label("Lead model")).to_have_text("GPT-6.2-Sol")
    expect(bar.get_by_label("Lead effort")).to_have_text("Ultra")


def test_the_command_of_an_agent_without_models_opens_its_settings(w, ui):
    without_cursor(w)
    page = ui()
    bar = composer(page)
    page.keyboard.type("/c")
    rows = page.get_by_role("listbox", name="Task options").get_by_role("option")
    expect(rows).to_contain_text(["/complex", "/claude", "/codex", "/cursor"])
    expect(rows).to_have_count(5)
    bar.get_by_label("Search or describe a task").fill("Fix it ")
    page.keyboard.type("/cursor")
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(models_tab(dialog, "Cursor")).to_have_attribute("aria-selected", "true")
    dialog.get_by_role("button", name="Close").click()
    is_open(bar)
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Fix it ")
    bar.get_by_label("Search or describe a task").fill("")
    dictate(page, "Slash cursor fix it")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Slash cursor fix it")


def test_switch_the_agent_of_a_saved_task(w, ui):
    use_claude(w)
    t = w.task("Fix it", "Fix it", "website", start=False)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    pick_agent(page, main, "Claude Code")
    page.reload()
    expect(main.get_by_label("Agent for this task").get_by_title("Claude Code")).to_be_visible()
    button(page, "Start").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    expect(main.get_by_label("Agent for this task")).to_have_count(0)
    assert w.runner.agents == [("claude-code", "claude-opus-5-6@low")]


def test_a_saved_task_opens_the_settings_of_an_agent_without_models(w, ui):
    without_cursor(w)
    t = w.task("Fix it", "Fix it", "website", start=False)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    agent = main.get_by_label("Agent for this task")
    choose(page, agent, "Cursor")
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(models_tab(dialog, "Cursor")).to_have_attribute("aria-selected", "true")
    for role in ("Lead", "Cheap", "Strong", "Review"):
        search_model(page, dialog, role, "fake lead")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()
    expect(agent.get_by_title("Claude Code")).to_be_visible()  # only the settings changed
    choose(page, agent, "Cursor")
    expect(agent.get_by_title("Cursor")).to_be_visible()


def test_an_agent_needs_standard_models_before_a_task_can_use_it(w, ui):
    without_cursor(w)
    page = ui()
    bar = composer(page)
    bar_agent(bar).click()
    cursor = page.get_by_role("option", name="Cursor")
    expect(cursor).to_contain_text("Set up its models")
    cursor.click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(models_tab(dialog, "Cursor")).to_have_attribute("aria-selected", "true")
    expect(dialog.get_by_label("Agent", exact=True)).to_have_count(0)
    for role in ("Lead", "Cheap", "Strong", "Review"):
        search_model(page, dialog, role, "fake lead")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()
    is_open(bar)  # back where you were
    pick_bar_agent(bar, "Cursor")
    assert w.ops.cfg.now.agents["cursor"]["lead"] == "m-lead"


def test_change_the_lead_of_a_saved_task(w, ui):
    t = w.task(start=False)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    # The bar has a picker too, but only while it is open.
    lead = main.get_by_label("Lead model")
    expect(lead).to_have_text("Fake lead")
    search_model(page, main, "Lead", "opus high")
    expect(lead).to_have_text("Claude Opus 5.6 High")
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    page.reload()
    expect(lead).to_have_text("Claude Opus 5.6 High")
    button(page, "Start").click()
    expect(page.get_by_text("Started", exact=True)).to_be_visible()
    expect(lead).to_have_count(0)
    assert w.runner.agents == [("cursor", "claude-opus-5-6-high")]


def dictate(page, text):
    """Like a dictation app: all of the text at once, where the cursor is."""
    page.keyboard.insert_text(text)


@pytest.mark.parametrize(
    "said, left, project, options",
    [
        ("In app, fix the footer.", "fix the footer.", "app", []),
        ("Fix the footer in app.", "Fix the footer.", "app", []),
        ("Fix the footer. For web site.", "Fix the footer.", "website", []),
        ("app: fix the footer", "fix the footer", "app", []),
        ("At app fix the footer", "fix the footer", "app", []),
        ("In the website project, fix it", "fix it", "website", []),
        ("In the project website, fix it", "fix it", "website", []),
        ("In project app fix the footer", "fix the footer", "app", []),
        ("Fix the footer in the project app.", "Fix the footer.", "app", []),
        ("Create a task in app, fix the footer", "fix the footer", "app", []),
        ("Create a project in app. Fix the footer", "Fix the footer", "app", []),
        ("Create a new task in the web site project: fix it", "fix it", "website", []),
        ("create task for project app fix it, make it simple", "fix it", "app", ["Simple"]),
        ("Fix the footer, make it simple, in app", "Fix the footer", "app", ["Simple"]),
        ("In app, fix it. Make it complex. Then ship.", "fix it. Then ship.", "app", ["Complex"]),
        ("Redo the footer with a mockup in app", "Redo the footer", "app", ["Mockup first"]),
        (
            "Slash mockup fix it and save it for later",
            "fix it",
            None,
            ["Mockup first", "Save for later"],
        ),
        ("Fix it\nMake it simple\nThen ship", "Fix it\nThen ship", None, ["Simple"]),
        # Ordinary sentences
        ("A simple fix for the footer", None, None, []),
        ("Make it simple to use", None, None, []),
        ("Fix the login in the app", None, None, []),
        ("Fix it in app settings today", None, None, []),
        ("Look at apple in application", None, None, []),
        ("Create a task in the list when I click", None, None, []),
        ("Let agents create a task in app by themselves", None, None, []),
        ("Fix the login in the project", None, None, []),
    ],
)
def test_dictated_words_become_tags(w, ui, said, left, project, options):
    page = ui()
    bar = composer(page)
    dictate(page, said)
    expect(bar.get_by_label("Search or describe a task")).to_have_value(left or said)
    tagged(bar, *([project] if project else []), *options)


def test_a_dictated_project_needs_one_more_enter(w, ui):
    page = ui()
    bar = composer(page)
    dictate(page, "In app, fix the footer")
    page.keyboard.press("Enter")  # by the dictation app
    expect(button(bar, "Remove app")).to_be_visible()
    expect(bar.get_by_role("status")).to_have_count(0)
    assert not w.store.tasks()
    page.keyboard.press("Enter")
    expect(heading(page, "fix the footer")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["project"]) == ("fix the footer", "app")


def test_typed_words_become_tags_once_they_are_complete(w, ui):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    page.keyboard.type("Fix the footer in app")
    expect(text).to_have_value("Fix the footer in app")  # it may become "in apple"
    page.keyboard.press("Enter")
    expect(text).to_have_value("Fix the footer")
    expect(button(bar, "Remove app")).to_be_visible()
    assert not w.store.tasks()
    page.keyboard.type(" now")  # the cursor stayed at the end
    expect(text).to_have_value("Fix the footer now")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer now")).to_be_visible()


def test_a_removed_tag_puts_its_words_back(w, ui):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    dictate(page, "In app, fix the footer with a mockup.")
    expect(text).to_have_value("fix the footer.")
    button(bar, "Remove Mockup first").click()
    expect(text).to_have_value("fix the footer with a mockup.")
    button(bar, "Remove app").click()
    expect(text).to_have_value("In app, fix the footer with a mockup.")
    text.press("End")
    dictate(page, " Thanks a lot.")  # and they stay text
    expect(text).to_have_value("In app, fix the footer with a mockup. Thanks a lot.")
    tagged(bar)


def test_a_removed_project_puts_its_opening_back(w, ui):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    dictate(page, "Create a task in app")
    expect(text).to_have_value("")
    button(bar, "Remove app").click()
    expect(text).to_have_value("Create a task in app")
    text.press("End")
    dictate(page, ". ")  # "in app" is now at the end, and stays text too
    expect(text).to_have_value("Create a task in app. ")
    tagged(bar)


@pytest.mark.parametrize(
    "said",
    [
        "In web side",
        "Create a task in web side",
        "In the project web side",
        "Create a project in project web side",
    ],
)
def test_a_misheard_project_is_only_suggested(w, ui, said):
    page = ui()
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    dictate(page, f"{said}, fix the footer")
    expect(button(bar, "Remove website")).to_have_count(0)
    expect(bar.get_by_role("button", name="Use project website")).to_be_visible()
    page.keyboard.press("Tab")
    expect(button(bar, "Remove website")).to_be_visible()
    expect(text).to_have_value("fix the footer")
    focused(page, text)
    page.keyboard.press("Enter")  # you chose it, so once is enough
    expect(heading(page, "fix the footer")).to_be_visible()


def test_nothing_starts_without_a_project(w, ui):
    w.task()
    page = ui(f"#task/{1}")
    bar = composer(page)
    text = bar.get_by_label("Search or describe a task")
    projects = bar.get_by_role("listbox", name="Projects")
    for typed in ("logn", "login\nmore"):
        text.fill(typed)
        expect(button(bar, "Choose project")).to_be_enabled()
        page.keyboard.press("Enter")
        expect(projects).to_be_visible()
        page.keyboard.press("Escape")
        expect(projects).to_have_count(0)
        expect(text).to_have_value(typed)
    assert len(w.store.tasks()) == 1
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")  # picks the first project
    tagged(bar, "app")
    assert len(w.store.tasks()) == 1
    page.keyboard.press("Enter")
    expect(heading(page, "login")).to_be_visible()


def test_a_project_narrows_the_search_and_a_row_starts_a_task(w, ui):
    w.task("Login page", "Login page")
    w.task("Login help", "Login help", "website")
    page = ui()
    bar = composer(page)
    hits = page.get_by_role("listbox", name="Matching tasks").get_by_role("option")
    page.keyboard.type("login")
    expect(hits).to_have_count(3)  # and the row for a new task
    page.keyboard.type(" @app")
    page.keyboard.press("Enter")
    expect(hits).to_have_text([re.compile("^Login page"), "Start new task in app"])
    expect(button(bar, "Search")).to_be_visible()
    page.keyboard.press("Enter")
    expect(heading(page, "Login page")).to_be_visible()
    assert len(w.store.tasks()) == 2
    bar = composer(page)
    tagged(bar)  # done searching
    page.keyboard.type("@app")
    page.keyboard.press("Enter")
    page.keyboard.type("login")
    page.keyboard.press("ArrowUp")
    expect(hits.last).to_have_attribute("aria-selected", "true")
    expect(button(bar, "Start task")).to_be_visible()
    page.keyboard.press("Enter")
    expect(heading(page, "login")).to_be_visible()
    assert [t["project"] for t in w.store.tasks()] == ["app", "website", "app"]


def test_backspace_at_the_start_removes_the_project(w, ui):
    page = ui()
    bar = composer(page)
    page.keyboard.type("@app")
    page.keyboard.press("Enter")
    page.keyboard.type("x")
    tag = button(bar, "Remove app")
    page.keyboard.press("Backspace")
    expect(tag).to_be_visible()
    page.keyboard.press("Backspace")
    expect(tag).to_have_count(0)
    page.keyboard.type("@web")
    page.keyboard.press("Enter")
    button(bar, "Remove website").click()
    expect(button(bar, "Remove website")).to_have_count(0)
    focused(page, bar.get_by_label("Search or describe a task"))


def test_tag_menu_stays_out_of_the_way(w, ui):
    page = ui()
    bar = composer(page)
    menu = bar.get_by_role("listbox", name=re.compile("Projects|Options"))
    page.keyboard.type("Move /api/tasks to @types/node and me@app")
    expect(menu).to_have_count(0)
    page.keyboard.type(" @")
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")  # only the menu closes
    expect(menu).to_have_count(0)
    expect(bar).to_be_visible()
    for _ in range(len("pp @")):
        page.keyboard.press("ArrowLeft")
    expect(menu).to_have_count(0)


def test_bar_keeps_its_draft_and_project(w, ui):
    t = w.task("Old", "Old", "website")
    page = ui()
    bar = composer(page)
    page.keyboard.type("@app")
    page.keyboard.press("Enter")
    page.keyboard.type("half a thought")
    heading(page, "Nothing needs you!").click()  # anywhere else
    is_closed(bar)
    page.goto(f"{w.url}/#task/{t}")
    expect(heading(page, "Old")).to_be_visible()
    text = bar.get_by_label("Search or describe a task")
    expect(text).to_have_value("half a thought")
    expect(button(bar, "Remove app")).to_be_visible()
    text.focus()
    page.keyboard.type("!")
    expect(text).to_have_value("half a thought!")
    text.fill("")
    page.keyboard.press("Escape")
    expect(button(bar, "Remove app")).to_have_count(0)  # nothing left to keep


def test_a_refused_request_keeps_what_you_typed(w, ui, monkeypatch):
    def refuse(*a, **kw):
        raise web.CabanaError("The disk is full.")

    monkeypatch.setattr(web.Store, "new_task", refuse)
    page = ui()
    bar = composer(page)
    bar.get_by_label("Search or describe a task").fill("Fix the footer")
    project(page, "app")
    button(bar, "Start task").click()
    expect(page.get_by_text("The disk is full.")).to_be_visible()
    focused(page, bar.get_by_label("Search or describe a task"))
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Fix the footer")
    page.keyboard.press("Escape")
    is_closed(bar)


def test_bar_ignores_updates_and_shortcuts(w, ui):
    q = w.ask(w.task())
    page = ui()
    option(page, "Postgres").click()
    bar = composer(page)
    page.keyboard.type("j b / k")
    w.ask(w.task("Two", "Two"), "Two question?")
    expect(page).to_have_title("(2) Cabana")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("j b / k")
    page.keyboard.press("Meta+k")
    is_closed(bar)
    page.keyboard.press("a")  # keys act on the page again
    expect(option(page, "SQLite")).to_be_checked()
    opened(page, "Which store?")
    assert w.store.item(q)["state"] == "open"


def test_tags_stay_above_the_text_and_the_button_at_its_end(w, ui):
    page = ui()
    bar = composer(page)
    project(page, "app")
    text = bar.get_by_label("Search or describe a task")
    page.keyboard.type("Fix it")
    tag, line = button(bar, "Remove app").bounding_box(), text.bounding_box()
    assert tag["y"] + tag["height"] <= line["y"]
    start = button(bar, "Start task").bounding_box()
    assert abs(start["y"] + start["height"] / 2 - line["y"] - line["height"] / 2) < 2
    page.keyboard.insert_text(" and check every page" * 20)
    long, start = text.locator("..").bounding_box(), button(bar, "Start task").bounding_box()
    assert long["height"] > 2 * start["height"]
    assert abs(start["y"] + start["height"] - long["y"] - long["height"]) < 2


def test_bar_pushes_the_page_down_and_closes_when_you_tab_out(w, ui):
    w.ask(w.task())
    page = ui()
    page.set_viewport_size({"width": 1280, "height": 1200})  # the whole page fits
    top = heading(page, "Queue").bounding_box()["y"]
    bar = composer(page)
    project(page, "app")
    page.keyboard.type("Fix it")
    page.wait_for_timeout(200)
    assert bar.bounding_box()["height"] > 100
    assert heading(page, "Queue").bounding_box()["y"] > top + 40
    bar.get_by_label("Lead model").focus()
    page.keyboard.press("Tab")
    is_closed(bar)
    page.wait_for_timeout(200)
    assert bar.bounding_box()["height"] < 60
    assert abs(heading(page, "Queue").bounding_box()["y"] - top) < 1


def test_bar_pushes_a_scrolled_page_down_too(w, ui):
    for n in range(8):
        w.ask(w.task(f"Task {n}", f"Task {n}"), f"Question {n}?")
    page = ui()
    page.get_by_role("main").evaluate("e => e.scrollTo(0, 300)")
    last = card(page, "Question 7?")
    top = last.bounding_box()["y"]
    page.keyboard.press("Meta+k")
    page.wait_for_timeout(300)
    assert last.bounding_box()["y"] > top + 60
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    assert abs(last.bounding_box()["y"] - top) < 1


def test_escape_closes_the_project_menu_before_the_bar(w, ui):
    w.task()
    page = ui()
    bar = composer(page)
    button(bar, "Project").click()
    choice = page.get_by_role("option", name="website")
    expect(choice).to_be_visible()
    page.keyboard.press("Escape")
    expect(choice).to_have_count(0)
    is_open(bar)
    focused(page, page.get_by_label("Search or describe a task"))
    page.keyboard.press("Escape")
    is_closed(bar)


def skip(hint):
    """To the moment the next hint takes over."""
    hint.evaluate(
        """async e => {
          const [a] = e.getAnimations()
          await a.ready
          a.currentTime = Math.ceil((a.currentTime + 20) / 6000) * 6000 - 10
        }"""
    )


def test_hints_take_turns_and_leave_when_you_type(w, ui):
    page = ui()
    first = page.get_by_text("Search tasks, or type @ to start a new one")
    expect(first).to_be_visible()
    skip(first)
    second = page.get_by_text("Type @ and a project to search only there")
    expect(second).to_be_visible()
    composer(page)
    page.keyboard.type("x")
    expect(second).to_have_count(0)


def test_hints_for_a_task_start_at_another_line_each_time(w, ui):
    page = ui()
    for line in (
        "Describe the task, then press Enter to start it",
        "Type /mockup to see a design before it builds",
    ):
        bar = composer(page)
        project(page, "app")
        expect(page.get_by_text(line)).to_be_visible()
        page.keyboard.press("Escape")
        is_closed(bar)


def test_hints_stay_on_the_first_line_without_motion(w, ui, page):
    page.emulate_media(reduced_motion="reduce")
    ui()
    for _ in range(2):
        bar = composer(page)
        project(page, "app")
        expect(page.get_by_text("Describe the task, then press Enter to start it")).to_be_visible()
        page.keyboard.press("Escape")
        is_closed(bar)


@pytest.mark.parametrize("cursor", [True, False])
def test_the_agent_hint_names_only_agents_with_models(w, ui, cursor):
    if not cursor:
        without_cursor(w)
    page = ui()
    composer(page)
    project(page, "app")
    seen = []
    hint = page.locator("form .animate-hint")
    for _ in range(15):
        seen.append(hint.inner_text())
        skip(hint)
        expect(hint).not_to_have_text(seen[-1])
    expect(hint).to_have_text(seen[0])
    names = "/claude or /codex or /cursor" if cursor else "/claude or /codex"
    assert f"Type {names} to switch agents" in seen


def test_links_in_the_text_are_styled(w, ui):
    page = ui()
    bar = composer(page)
    links = bar.locator("[data-links] span")
    page.keyboard.type("See https://a.example/x. Then (http://b.example/y)")
    expect(links).to_have_text(["https://a.example/x", "http://b.example/y"])
    expect(links.first).to_have_css("color", "rgb(122, 178, 240)")
    text = bar.get_by_label("Search or describe a task")
    expect(text).to_have_accessible_description("Saves 2 links with the task")
    page.keyboard.type(" and https://c.example/" + "long/" * 120)
    # The colored copy has to lie exactly under the text, also once it scrolls.
    same = """t => {
      const copy = t.parentElement.querySelector('[data-links]'), box = t.parentElement
      const a = copy.getBoundingClientRect(), b = t.getBoundingClientRect()
      return [a.top - b.top, a.width - b.width, copy.scrollHeight - t.scrollHeight,
              box.scrollHeight - box.clientHeight - Math.round(box.scrollTop)]
    }"""
    assert [abs(x) <= 3 for x in text.evaluate(same)] == [True] * 4
    text.fill("No link")
    expect(links).to_have_count(0)
    expect(text).to_have_css("color", "rgb(239, 239, 239)")


# search


def test_search_finds_and_opens_tasks(w, ui):
    w.ask(w.task())
    w.task("Fix the footer", "Footer", "website")
    old = w.task("Rotate app keys", "Old keys", start=False)
    w.ops.done(old)
    page = ui()
    expect(option(page, "SQLite")).to_be_visible()
    page.keyboard.press("Meta+k")
    focused(page, page.get_by_label("Search or describe a task"))
    recent = page.get_by_role("listbox", name="Running & recent tasks").get_by_role("option")
    expect(recent).to_have_count(3)
    expect(recent.first).to_contain_text("Footer")  # it is running
    hits = page.get_by_role("listbox", name="Matching tasks").get_by_role("option")
    page.keyboard.type("app")
    expect(hits).to_have_count(4)  # and the rows for Completed and a new task
    expect(hits.nth(0)).to_contain_text("Login")
    expect(hits.nth(0)).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowDown")
    expect(hits.nth(1)).to_have_attribute("aria-selected", "true")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    expect(hits.nth(0)).to_have_attribute("aria-selected", "true")
    page.keyboard.type(" ROTATE")
    expect(hits).to_have_count(2)
    page.keyboard.press("Enter")
    expect(heading(page, "Old keys")).to_be_visible()
    expect(page.get_by_label("Search or describe a task")).to_have_value("")
    assert len(w.store.tasks(include_done=True)) == 3  # it opened one, and started none
    page.keyboard.press("Meta+k")
    page.keyboard.type("footer")
    hits.first.click()
    expect(heading(page, "Footer")).to_be_visible()


def test_only_a_plain_line_searches(w, ui):
    w.task()
    page = ui()
    bar = composer(page)
    hits = page.get_by_role("listbox", name="Matching tasks")
    page.keyboard.type("login")
    expect(hits).to_be_visible()
    page.keyboard.type(" /mockup")
    page.keyboard.press("Enter")
    expect(hits).to_have_count(0)
    button(bar, "Remove Mockup first").click()
    expect(hits).to_be_visible()
    bar.get_by_label("Search or describe a task").fill("login\nlogin")
    expect(hits).to_have_count(0)


def test_keys_act_on_the_page_search_opened(w, ui):
    q = w.ask(w.task())
    page = ui("#links")
    page.keyboard.press("Meta+k")
    page.keyboard.type("login")
    page.keyboard.press("Enter")
    expect(option(page, "Postgres")).to_be_visible()
    page.keyboard.press("b")
    page.keyboard.press("Enter")
    expect(page.get_by_text("Answer saved")).to_be_visible()
    assert w.store.item(q)["answer"] == "b. Postgres: About b"


def test_closing_search_returns_to_what_you_were_typing(w, ui):
    w.ask(w.task())
    page = ui()
    page.keyboard.press("/")
    page.keyboard.type("half")
    page.keyboard.press("Meta+k")
    page.keyboard.type("login")
    page.keyboard.press("Escape")
    focused(page, page.get_by_label("Your message"))
    page.keyboard.type(" done")
    expect(page.get_by_label("Your message")).to_have_value("half done")


def linked(w):
    """A login task with a pull request and a note, and a task about a project page."""
    w.store.add_link(w.task(), PR, "PR")
    w.store.add_link(1, "https://example.com/spec", "Auth spec")
    w.task("Fix the project page", "Project page")


def test_the_bar_finds_links(w, ui):
    linked(w)
    page = ui()
    page.context.route("https://example.com/**", lambda r: r.fulfill(body="the site"))
    bar = composer(page)
    rows = bar.get_by_role("option")
    # Only a link matches.
    page.keyboard.type("spec")
    expect(bar.get_by_role("listbox", name="Links · 1")).to_be_visible()
    expect(rows).to_have_text([re.compile("^Auth specapp / Login· now"), re.compile("New task")])
    with page.expect_popup() as opened:
        button(bar, "Open link").click()
    expect(opened.value).to_have_url("https://example.com/spec")
    is_closed(bar)
    expect(page.get_by_label("Search or describe a task")).to_have_value("")
    # A task comes before its links.
    composer(page)
    page.keyboard.type("login")
    expect(bar.get_by_role("listbox", name="Matching tasks · 1")).to_be_visible()
    expect(bar.get_by_text("Links · 2")).to_be_visible()
    expect(rows).to_have_count(4)
    expect(rows.first).to_have_attribute("aria-selected", "true")
    expect(button(bar, "Search")).to_be_visible()
    page.keyboard.press("ArrowDown")
    with page.expect_popup() as opened:
        page.keyboard.press("Enter")
    expect(opened.value).to_have_url("https://example.com/spec")  # the newest
    assert len(w.store.tasks(include_done=True)) == 2  # none of this started one


def test_pr_puts_pull_requests_first(w, ui):
    linked(w)
    page = ui()
    bar = composer(page)
    rows = bar.get_by_role("option")
    page.keyboard.type("pr")
    expect(bar.get_by_role("listbox", name="Pull requests · 1")).to_be_visible()
    expect(rows).to_have_text(
        [re.compile("^Loginapp #7"), re.compile("^Project page"), re.compile("New task")]
    )
    expect(rows.first.get_by_role("img", name="GitHub")).to_be_visible()
    page.keyboard.type("oject")
    expect(rows).to_have_text([re.compile("^Project page"), re.compile("New task")])
    # Before you type, the bar lists tasks only.
    bar.get_by_label("Search or describe a task").fill("")
    expect(bar.get_by_text("app #7")).to_have_count(0)


def test_links_follow_the_project_and_leave_for_a_new_task(w, ui):
    linked(w)
    bar = composer(ui())
    text = bar.get_by_label("Search or describe a task")
    text.fill("fix the auth spec")
    expect(bar.get_by_role("option")).to_have_count(0)
    text.fill("auth spec")
    expect(bar.get_by_role("option")).to_have_count(2)
    text.fill("auth spec\nmore")
    expect(bar.get_by_role("option")).to_have_count(0)
    text.fill("")
    project(bar.page, "website")
    text.fill("auth spec")
    expect(bar.get_by_role("option")).to_have_count(0)


def test_copy_a_link_from_the_bar(w, ui):
    linked(w)
    page = ui()
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    copied = lambda: page.evaluate("navigator.clipboard.readText()")
    bar = composer(page)
    page.keyboard.type("spec")
    row = bar.get_by_role("option").first
    expect(button(row, "Copy link")).to_have_css("opacity", "1")  # it is highlighted
    page.keyboard.press("Meta+c")
    expect(button(row, "Copied")).to_be_visible()
    assert copied() == "https://example.com/spec"
    expect(row).to_contain_text("app / Login· now")  # its details stay
    page.keyboard.press("Meta+a")
    page.keyboard.press("Meta+c")
    page.wait_for_timeout(100)
    assert copied() == "spec"  # the selected text, as usual
    page.keyboard.press("End")
    page.keyboard.press("Meta+a")
    page.keyboard.type("pr")
    row.hover()
    button(row, "Copy link").click()
    expect(button(row, "Copied")).to_be_visible()
    assert copied() == PR
    assert len(page.context.pages) == 1  # nothing opened
    focused(page, bar.get_by_label("Search or describe a task"))


# completed tasks in the search


def done_search(page, command="/done"):
    bar = composer(page)
    page.keyboard.type(command)
    page.keyboard.press("Enter")
    tagged(bar, "Completed")
    expect(page.get_by_label("Search or describe a task")).to_have_value("")
    return bar


@pytest.mark.parametrize("command", ["/done", "/completed"])
def test_done_lists_every_completed_task(w, ui, command):
    w.task("Fix the footer", "Footer")
    for n in range(12):
        w.completed(f"Finished {n:02}", days=n + 1)
    w.store.add_link(1, "https://example.com/finished")
    page = ui()
    bar = composer(page)
    page.keyboard.type(command)
    rows = bar.get_by_role("option")
    expect(rows).to_have_text([re.compile("^/done")])
    page.keyboard.press("Enter")
    tagged(bar, "Completed")
    expect(rows).to_have_count(12)
    expect(bar.get_by_text("Completed tasks · 12")).to_be_visible()
    for gone in ("Options", "Project", "Lead model"):
        expect(bar.get_by_role("button", name=gone)).to_have_count(0)
    page.keyboard.type("finished")
    expect(rows).to_have_count(12)  # no link and no row for a new task
    for _ in range(10):
        page.keyboard.press("ArrowDown")
    expect(rows.nth(10)).to_have_attribute("aria-selected", "true")
    expect(rows.nth(10)).to_be_in_viewport(ratio=0.95)
    expect(rows.nth(10)).to_contain_text("Finished 10")
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("#task/12$"))
    tagged(bar)


def test_done_narrows_by_project_and_push_request(w, ui):
    w.completed("Site", "website", push="Move the menu", brief="Adds a **ladder** icon.", days=1)
    w.completed("App", push="Tidy up", brief="Another ladder.", days=2)
    w.completed("Plain", days=3)
    page = ui()
    bar = done_search(page)
    rows = bar.get_by_role("option")
    expect(rows).to_have_count(3)
    page.keyboard.type("ladder")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Site")
    page.keyboard.type(" @web")
    page.keyboard.press("Enter")
    tagged(bar, "Completed", "website")
    expect(rows).to_have_count(1)
    page.keyboard.press("Meta+A")
    page.keyboard.type("move menu")
    expect(rows).to_have_count(1)
    page.keyboard.press("Meta+A")
    page.keyboard.press("Backspace")
    page.keyboard.press("Backspace")
    tagged(bar, "Completed")
    expect(rows).to_have_count(3)
    page.keyboard.press("Backspace")
    tagged(bar)
    is_open(bar)


def test_done_never_starts_a_task(w, ui):
    w.completed("Add login")
    page = ui()
    bar = composer(page)
    page.keyboard.type("/simple")
    page.keyboard.press("Enter")
    page.keyboard.type("/save")
    page.keyboard.press("Enter")
    project(page, "app")
    tagged(bar, "app", "Simple", "Save for later")
    page.keyboard.type("/done nothing like this")  # in one go
    tagged(bar, "Completed", "app")
    expect(bar.get_by_text("No completed task matches. Try another word.")).to_be_visible()
    expect(button(bar, "Search")).to_be_disabled()
    page.keyboard.press("Enter")
    page.keyboard.type(", save it in website https://example.com/x /mockup")
    page.keyboard.press("Enter")
    page.keyboard.press("Shift+Enter")
    page.keyboard.type("opus 5.6 low")
    page.keyboard.press("Enter")
    tagged(bar, "Completed", "app")
    expect(bar.get_by_role("option")).to_have_count(0)
    button(bar, "Remove Completed").click()
    tagged(bar, "app")
    assert len(w.store.tasks(include_done=True)) == 1


def test_done_drops_dictated_options(w, ui):
    w.completed("Payments")
    page = ui()
    bar = composer(page)
    dictate(page, "payments, save it for later")
    tagged(bar, "Save for later")
    page.keyboard.type(" /done")
    page.keyboard.press("Enter")
    tagged(bar, "Completed")
    expect(bar.get_by_role("option")).to_have_count(1)


def test_only_done_loads_what_was_shipped(w, ui):
    w.completed("Add login")
    page = ui()
    asked = []
    page.on("request", lambda r: asked.append(r.url) if "/api/completed" in r.url else None)
    bar = composer(page)
    page.keyboard.type("login")
    expect(bar.get_by_role("option")).to_have_count(2)
    assert not asked
    page.keyboard.press("Meta+A")
    with page.expect_request("**/api/completed"):
        page.keyboard.type("/done ")


@pytest.mark.parametrize("word", ["done", "completed"])
def test_the_plain_word_stays_search_text(w, ui, word):
    w.completed("Add login")
    w.task(f"Show the {word} label", "Label")
    page = ui()
    bar = composer(page)
    page.keyboard.type(word)
    page.keyboard.press("Space")
    tagged(bar)
    expect(bar.get_by_role("option")).to_have_count(2)  # the open task, and a new one
    page.keyboard.press("Enter")
    expect(page).to_have_url(re.compile("#task/2$"))


# links page


def test_links_page(w, ui):
    q = w.ask(w.task())
    w.store.add_link(1, "https://example.com/spec", "Auth spec")
    w.store.add_link(w.task("Keys", "Keys", start=False), "https://example.com/keys")
    page = ui("#links")
    main = page.get_by_role("main")
    expect(main.get_by_role("listitem").filter(has_text="example.com")).to_have_count(2)
    expect(main.get_by_role("searchbox")).to_have_count(0)  # the bar searches links
    main.get_by_role("link", name="View task T1, Login").click()
    expect(heading(page, "Which store?")).to_be_visible()  # its open question comes first
    assert w.store.item(q)["state"] == "open"


def test_a_pull_request_leads_with_its_task(w, ui):
    w.store.add_link(w.task(), PR, "PR")
    page = ui("#links")
    row = page.get_by_role("main").get_by_role("listitem")
    expect(row).to_have_text("Loginapp #7· T1now")
    expect(row.get_by_role("link", name="Login", exact=True)).to_have_attribute("href", PR)
    expect(row.get_by_role("img", name="GitHub")).to_be_visible()
    # The whole row opens the link, except the task's number.
    page.context.route(PR, lambda r: r.fulfill(body="the pull request"))
    with page.expect_popup() as opened:
        row.get_by_text("app #7").click(force=True)
    expect(opened.value).to_have_url(PR)
    row.get_by_role("link", name="View task T1").click()
    expect(page).to_have_url(re.compile("#task/1$"))


def test_a_pull_request_shows_its_host(w, ui):
    t = w.task()
    w.store.add_link(t, "https://git.example.com/a/b/-/merge_requests/12", "PR")
    w.store.add_link(t, "https://other.example.com/a/b/changes/3", "PR")
    page = ui("#links")
    rows = page.get_by_role("main").get_by_role("listitem")
    lab, other = rows.filter(has_text="app !12"), rows.filter(has_text="changes/3")
    expect(lab.get_by_role("img", name="GitLab")).to_be_visible()
    expect(other.get_by_role("img", name="PR")).to_be_visible()
    page.goto(f"{w.url}/#task/{t}")  # links are mixed here, and show their address
    expect(page.get_by_role("main").get_by_role("img", name="PR")).to_have_count(2)


def test_copy_a_link(w, ui):
    w.store.add_link(w.task(), PR, "PR")
    page = ui("#links")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    row = page.get_by_role("main").get_by_role("listitem")
    copy, time = button(row, "Copy link"), row.get_by_text("now")
    expect(copy).to_have_css("opacity", "0")
    row.hover()
    expect(copy).to_have_css("opacity", "1")
    expect(time).to_have_css("opacity", "0")
    copy.click()
    expect(button(row, "Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == PR
    assert len(page.context.pages) == 1  # the row's link did not open
    expect(copy).to_be_visible()  # ready again
    page.mouse.move(0, 0)
    expect(time).to_have_css("opacity", "1")
    row.get_by_role("link", name="Login", exact=True).focus()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    focused(page, copy)
    expect(copy).to_have_css("opacity", "1")


def test_copy_a_link_on_the_task_page(w, ui):
    t = w.task()
    w.store.add_link(t, PR, "PR")
    w.store.add_link(t, "https://www.example.com/spec", "Spec")
    page = ui(f"#task/{t}")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    link = page.get_by_role("link", name=re.compile("Spec"))
    copy = button(page, "Copy link").last
    expect(copy).to_have_css("opacity", "0")
    link.hover()
    expect(copy).to_have_css("opacity", "1")
    copy.click()
    expect(button(page, "Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == "https://www.example.com/spec"
    assert len(page.context.pages) == 1  # the row's link did not open
    expect(button(page, "Copied")).to_have_count(0)  # ready again
    page.mouse.move(0, 0)
    link.focus()
    page.keyboard.press("Tab")
    focused(page, copy)
    expect(copy).to_have_css("opacity", "1")


def test_tabs_on_the_links_page(w, ui):
    t = w.task()
    w.store.add_link(t, PR, "PR")
    w.store.add_link(t, "https://example.com/spec", "Auth spec")
    w.store.add_link(t, "https://example.com/keys")
    page = ui("#links")
    main = page.get_by_role("main")
    prs, context = (
        main.get_by_role("tab", name="Pull requests"),
        main.get_by_role("tab", name="Context"),
    )
    links = main.get_by_role("tabpanel").get_by_role("listitem")
    expect(main.get_by_role("tab")).to_have_text(["Pull requests 1", "Context 2"])
    expect(prs).to_have_attribute("aria-selected", "true")
    expect(links).to_have_text(re.compile("Loginapp #7"))
    context.click()
    expect(links).to_have_text([re.compile("example.com/keysapp / Login"), re.compile("Auth spec")])
    page.reload()
    expect(context).to_have_attribute("aria-selected", "true")


def test_a_link_shows_the_icon_of_its_site(w, page):
    # A real site, and no `ui`: with any route set, Playwright drops requests for favicon.ico.
    asked = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append((self.path, self.headers["Referer"]))
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.end_headers()
            self.wfile.write(b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"/>')

        def log_message(self, *_):
            pass

    site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    t = w.task()
    w.store.add_link(t, f"http://127.0.0.1:{site.server_port}/a/b?c=1", "With")
    w.store.add_link(t, "http://127.0.0.1:1/a", "Without")  # nothing answers there
    w.store.add_link(t, "https://github.com/a/b", "Repo")
    w.store.add_link(t, PR, "PR")
    try:
        page.goto(f"{w.url}/#links")
        main = page.get_by_role("main")
        main.get_by_role("tab", name="Context").click()

        def row(name):
            link = page.get_by_role("link", name=name, exact=True)
            return main.get_by_role("listitem").filter(has=link)

        img = row("With").locator("img")
        expect(img).to_have_js_property("naturalWidth", 16)
        assert asked == [("/favicon.ico", None)]
        expect(row("Without").locator("> svg")).to_be_visible()
        expect(row("Repo").locator("> svg")).to_be_visible()
        expect(main.locator("img")).to_have_count(1)
    finally:
        page.goto("about:blank")  # ends the stream, so the server can stop
        site.shutdown()
        site.server_close()


def test_no_links_yet(w, ui):
    page = ui("#links")
    expect(page.get_by_text("No links yet. Add one on a task page.")).to_be_visible()
    expect(page.locator('[data-sketch="links"]')).to_be_visible()
    w.store.add_link(w.task(), "https://example.com/design", "Design")
    expect(page.locator('[data-sketch="links"]')).to_have_count(0)


def test_empty_sidebar_drawings(w, ui):
    page = ui("#links")
    drawer = dock(page)
    for tab in ("Active", "Waiting", "Backlog"):
        button(drawer, tab).click()
        expect(drawer.locator(f'[data-sidebar-sketch="{tab.lower()}"]')).to_be_visible()
    page.mouse.move(800, 400)
    expect(drawer.locator("[data-sidebar-sketch]")).to_be_hidden()


# outages


def test_disconnected_and_back(w, ui):
    w.ask(w.task())
    page = ui()
    option(page, "Postgres").click()
    w.stop()
    page.wait_for_timeout(5000)  # a restart takes less, and is not worth a banner
    expect(page.get_by_text("Disconnected.")).to_have_count(0)
    expect(page.get_by_text("Disconnected.")).to_be_visible(timeout=15000)
    alert, bar = page.get_by_role("alert"), page.get_by_role("form", name="Search or start a task")
    assert alert.bounding_box()["y"] < bar.bounding_box()["y"]
    button(page, "Go with Postgres").click()
    expect(page.get_by_text("cabana serve is not running. Nothing was saved.")).to_be_visible()
    expect(option(page, "Postgres")).to_be_checked()
    w.serve()
    expect(page.get_by_text("Disconnected.")).to_have_count(0, timeout=8000)
    button(page, "Go with Postgres").click()
    expect(heading(page, "Nothing needs you!")).to_be_visible()


def restarted(w, monkeypatch, version="new"):
    """The server comes back with another build of the page."""
    w.stop()
    monkeypatch.setattr(web, "version", lambda: version)
    w.serve()


def mark(page):
    """Gone after a reload."""
    page.evaluate("window.kept = true")
    return lambda: page.evaluate("window.kept") is True


def reloaded(page):
    for _ in range(100):
        try:
            if page.evaluate("window.kept") is None:
                return
        except Error:  # it is being reloaded right now
            pass
        page.wait_for_timeout(100)
    raise AssertionError("not reloaded")


def test_a_new_version_reloads_the_page(w, ui, monkeypatch):
    t = w.task()
    page = ui(f"#task/{t}")
    kept = mark(page)
    restarted(w, monkeypatch, web.version())
    w.task("Other", "Other")
    expect(side(page).get_by_text("Other")).to_have_count(1, timeout=8000)  # it is back
    assert kept()  # the same version
    restarted(w, monkeypatch)
    reloaded(page)
    expect(heading(page, "Login")).to_be_visible()


def test_a_new_version_waits_for_what_you_typed(w, ui, monkeypatch):
    w.ask(w.task())
    page = ui()
    box = page.get_by_label("Your message")
    box.fill("half an answer")
    kept = mark(page)
    restarted(w, monkeypatch)
    w.task("Other", "Other")  # more news does not matter
    expect(side(page).get_by_text("Other")).to_have_count(1, timeout=8000)  # from the new one
    assert kept()
    expect(box).to_have_value("half an answer")
    box.fill("")
    page.wait_for_timeout(200)
    assert kept()  # clearing it is a keystroke, so only the next news reloads
    w.task("Third", "Third")
    reloaded(page)


@pytest.mark.parametrize("where", ["pick", "note", "bar"])
def test_a_new_version_waits_for_a_pick_or_note(w, ui, monkeypatch, where):
    t = w.task()
    w.ask(t)
    page = ui(f"#task/{w.task('Quiet', 'Quiet')}" if where == "note" else "")
    if where == "pick":
        option(page, "Postgres").click()
    elif where == "note":
        page.get_by_label("Message the agent").fill("a note")
    else:
        page.get_by_label("Search or describe a task").fill("an idea")
    kept = mark(page)
    restarted(w, monkeypatch)
    w.task("Other", "Other")
    expect(side(page).get_by_text("Other")).to_have_count(1, timeout=8000)  # from the new one
    assert kept()
    if where == "pick":  # answering is what it waited for
        button(page, "Go with Postgres").click()
        # The page may hear of it from the stream first, and then waits for more news.
        expect(heading(page, "Nothing needs you!")).to_be_visible()
        page.wait_for_timeout(300)
        w.task("Third", "Third")
        reloaded(page)
        assert w.store.item(1)["answer"].startswith("b. Postgres")


def test_a_note_to_a_task_that_finished_does_not_hold_up_a_new_version(w, ui, monkeypatch):
    t = w.task("Quiet", "Quiet")
    page = ui(f"#task/{t}")
    page.get_by_label("Message the agent").fill("a note")
    mark(page)
    w.ops.done(t, force=True)
    expect(page.get_by_label("Message the agent")).to_have_count(0)
    restarted(w, monkeypatch)
    reloaded(page)


def test_an_update_that_failed_says_what_to_do(w, ui):
    page = ui()
    update.save(w.ops.cfg.home, "Uncommitted changes. Fix that, then run `git pull`.")
    expect(page.get_by_text("Cabana is not up to date.")).to_be_visible()
    expect(page.get_by_text("Uncommitted changes. Fix that, then run `git pull`.")).to_be_visible()
    (w.ops.cfg.home / "update.error").unlink()
    expect(page.get_by_text("Cabana is not up to date.")).to_have_count(0)


def test_a_restart_during_an_update_is_not_an_outage(w, ui):
    page = ui()
    with config.lock(w.ops.cfg.home, "update"):
        page.wait_for_timeout(300)  # the page hears about it from the stream
        w.stop()
        expect(page.get_by_text("Updating Cabana.")).to_be_visible()
        expect(page.get_by_text("Disconnected.")).to_have_count(0)
    w.serve()
    expect(page.get_by_text("Updating Cabana.")).to_have_count(0, timeout=8000)


def test_runner_unreachable(w, ui):
    w.task()
    w.sup.tick()
    page = ui()
    w.runner.down = True
    with pytest.raises(Exception, match="the runner is down"):
        w.sup.tick()
    expect(page.get_by_text("Agents unreachable.")).to_be_visible()
    expect(page.get_by_text(re.compile("Last reached now ago.*the runner is down"))).to_be_visible()
    w.runner.down = False
    w.sup.tick()
    expect(page.get_by_text("Agents unreachable.")).to_have_count(0)


# notification links


def test_notification_link_opens_its_card(w, ui):
    _, _, third = three(w)
    page = ui(f"#item/{third}")
    opened(page, "Three question?")
    shut(page, "One question?")
    assert page.url.endswith("#queue")


def test_notification_link_to_a_closed_item(w, ui):
    first, *_ = three(w)
    w.ops.answer(first, "a")
    page = ui(f"#item/{first}")
    expect(page.get_by_text(f"Q{first} is no longer open")).to_be_visible()
    opened(page, "Two question?")


def test_notification_click_moves_the_dock_app_without_a_reload(w, ui, page):
    first, _, third = three(w)
    assert not notify.page_shows(third, w.port)  # nothing is open
    ui()
    assert not notify.page_shows(third, w.port)  # a tab does not count
    page.add_init_script(
        "const real = window.matchMedia.bind(window);"
        "window.matchMedia = (q) => q.includes('standalone') ? { matches: true } : real(q);"
    )
    page.reload()
    opened(page, "One question?")
    page.evaluate("window.sameLoad = true")
    box = page.locator(f"#item{first}").get_by_role("textbox").first
    box.fill("Half an answer")
    assert notify.page_shows(third, w.port)
    opened(page, "Three question?")
    assert notify.page_shows(first, w.port)
    opened(page, "One question?")
    expect(box).to_have_value("Half an answer")
    assert page.evaluate("window.sameLoad")


# safety. The `ui` fixture also fails any test where the content policy blocked something.


def test_agent_text_is_escaped(w, ui):
    bad = "<img src=x onerror=alert(1)><b>bold</b>"
    t = w.task(bad, "<i>name</i>")
    w.store.event(t, "decided", bad)
    brief = f"{bad} [link](https://example.com/x)"
    q = w.ask(t, bad, labels=(bad, "<u>b</u>"), brief=brief, risks=[bad])
    w.ops.followup(q, bad)
    w.store.add_link(t, "https://example.com/<b>", bad)
    page = ui()
    main = page.get_by_role("main")
    expect(main.locator("img, i, u")).to_have_count(0)
    expect(main.get_by_text(bad).first).to_be_visible()
    with page.context.expect_page() as popup:
        main.get_by_role("link", name="link", exact=True).click()
    popup.value.close()
    page.goto(f"{w.url}/#task/{t}")
    expect(main.get_by_text("app / <i>name</i>")).to_be_visible()
    expect(page.locator("main img, main i, main u, aside i")).to_have_count(0)


def test_a_mockup_cannot_reach_the_page(w, ui):
    script = (
        "<body>Habit<script>let r = 'blocked';"
        "try { parent.document.title = 'owned'; r = 'reached' } catch {}"
        "parent.postMessage({cabanaWidth: '9e9', cabanaHeight: 'x', cabana: 1}, '*');"
        "parent.postMessage({cabanaWidth: 99999, cabanaHeight: 99999}, '*');"
        "document.body.dataset.r = r</script>"
    )
    w.ask(w.task(), visuals=(script, BAR))
    page = ui()
    frame = page.frame_locator("iframe[title=SQLite]")
    expect(frame.locator("body")).to_have_attribute("data-r", "blocked")
    page.wait_for_timeout(100)
    assert page.get_by_title("SQLite", exact=True).bounding_box()["height"] <= 330
    expect(page).to_have_title("(1) Cabana")


# layout


@pytest.mark.parametrize("tasks", [0, 1, 40])
def test_sidebar_and_page_fill_the_window(w, ui, tasks):
    for n in range(tasks):
        w.task(f"Task {n}", f"Task {n}", start=False)
    page = ui()
    expect(heading(page, "Nothing needs you!" if tasks else "No tasks yet…")).to_be_visible()
    for part in (side(page), page.get_by_role("main")):
        box = part.bounding_box()
        assert (box["y"], box["height"]) == (0, page.viewport_size["height"])


@pytest.mark.parametrize("logo", [".robot", "[aria-label=Cabana]"])
def test_the_logo_opens_the_queue(w, ui, logo):
    w.ask(w.task())
    page = ui("#links")
    side(page).hover()
    side(page).locator(logo).click()
    expect(page).to_have_url(re.compile("#queue$"))
    expect(side(page).get_by_role("link", name="Queue")).to_have_attribute("aria-current", "page")


def test_the_sidebar_opens_under_the_pointer_or_focus(w, ui):
    w.ask(w.task())
    page = ui()
    main = page.get_by_role("main")
    expect(side(page)).to_have_css("width", "60px")
    name = side(page).get_by_role("img", name="Cabana")
    visor = side(page).locator(".fill-robot-light")
    expect(name).to_have_css("opacity", "0")
    expect(visor).to_be_in_viewport()
    tasks = side(page).locator("[data-tasks]")
    expect(tasks).to_have_css("opacity", "0")  # closed, it shows no task icons
    before = main.bounding_box()
    dock(page).get_by_role("link", name=re.compile("Login")).click()
    expect(name).to_have_css("opacity", "1")
    expect(tasks).to_have_css("opacity", "1")
    expect(heading(page, "Which store?")).to_be_visible()
    assert main.bounding_box() == before  # it opens over the page
    main.hover()
    expect(side(page)).to_have_css("width", "60px")  # the link you clicked does not hold it open
    page.keyboard.press("Tab")
    side(page).get_by_role("link", name="Links").focus()
    expect(side(page)).to_have_css("width", "300px")


def test_the_sidebar_stays_open_without_a_mouse(w, ui, browser):
    context = browser.new_context(
        viewport={"width": 1100, "height": 800}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    page.goto(w.url)
    expect(side(page)).to_have_css("width", "300px")
    context.close()


def test_the_queue_and_links_have_dots(w, ui):
    task = w.task()
    for dotted in ("", "#links"):
        main = ui(dotted).get_by_role("main")
        expect(main).to_have_css("background-image", re.compile("radial-gradient"))
    expect(ui(f"#task/{task}").get_by_role("main")).to_have_css("background-image", "none")


# narrow window


def test_queue_sidebar_and_scoreboard_count_alike(w, ui):
    w.ask(w.task("Question", "Question"))
    w.failed(w.task("Failed", "Failed"))
    w.ops.done_step(w.task("Finished", "Finished"), "Found it.")
    late = w.task("Reminder", "Reminder", start=False)
    w.store.add_item(late, "reminder", "Reminder: call them", "Vendor reply")
    both = w.task("Both", "Both")
    w.ask(both)
    w.store.add_item(both, "reminder", "Reminder: check it", "A key")  # its second card
    w.ops.close(w.task("Blocked", "Blocked", start=False), "blocked", "a key")
    page = ui()
    expect(page).to_have_title("(5) Cabana")
    expect(side(page).get_by_role("link", name=re.compile("^Queue"))).to_contain_text("5")
    summary = side(page).get_by_role("img", name=re.compile("^All projects"))
    expect(summary).to_have_accessible_name(
        "All projects, 5 need you, 1 stopped, blocked or retrying"
    )
    board = page.get_by_role("list", name="Unfinished tasks").get_by_role("listitem")
    counts = ["1 stopped or blocked", "5 need you", "0 working", "0 idle or waiting"]
    expect(board).to_have_text(counts)
    failed = dock(page).get_by_role("link", name="Failed")
    expect(failed.locator("svg")).to_have_class(re.compile("text-need"))
    expect(failed.get_by_text("Pipeline failed")).to_have_class("text-status-bad")


def test_the_scoreboard_counts_unfinished_tasks(w, ui):
    w.stopped(w.task("One", "One"))
    w.ops.close(w.task("Two", "Two", start=False), "blocked", "a key")
    w.ask(w.task("Three", "Three"))
    w.working(w.task("Four", "Four"))
    w.ops.done(w.task("Five", "Five", start=False))
    page = ui()
    board = page.get_by_role("list", name="Unfinished tasks")
    counts = ["1 stopped or blocked", "2 need you", "1 working", "0 idle or waiting"]
    expect(board.get_by_role("listitem")).to_have_text(counts)
    w.task("Six", "Six", start=False)
    expect(board.get_by_role("listitem").last).to_have_text("1 idle or waiting")
    page.goto(f"{w.url}/#links")
    expect(board).to_have_count(0)


def scoreboard(page):
    """The board, a function that finds a count, and the word that drops down."""
    board = page.get_by_role("list", name="Unfinished tasks")
    return board, lambda label: board.get_by_role("button", name=label), board.locator("> li").last


def test_scoreboard_dims_unused_digits(w, ui):
    w.working(w.task("Working", "Working"))
    for i in range(10):
        w.task(f"Idle {i}", "Idle", start=False)
    _, count, _ = scoreboard(ui())

    def check(label, left, right):
        digits = count(label).locator("[data-digit] path")
        expect(digits.first).to_have_css("opacity", left)
        expect(digits.last).to_have_css("opacity", right)

    check("0 need you", "0.13", "0.3")
    check("1 working", "0.13", "1")
    check("10 idle or waiting", "1", "1")
    count("0 need you").hover()
    check("0 need you", "0.13", "1")
    count("1 working").hover()
    check("1 working", "0.13", "1")
    check("0 need you", "0.13", "0.3")
    expect(count("0 need you").locator("[data-digit]").last).to_have_css("opacity", "0.55")


def test_a_count_drops_down_its_word(w, ui):
    w.stopped(w.task("One", "One"))
    page = ui()
    board, count, word = scoreboard(page)
    expect(word).to_be_hidden()
    colors = []
    for label in ("stopped or blocked", "need you", "working", "idle or waiting"):
        count(label).hover()
        expect(word).to_be_visible()
        color = count(label).evaluate("el => getComputedStyle(el).color")
        expect(word.locator("> div")).to_have_css("color", color)
        colors.append(color)
    assert len(set(colors)) == 4
    box = board.bounding_box()
    assert word.bounding_box()["width"] == box["width"]
    page.mouse.move(box["x"] + 30, box["y"] + box["height"] + 3)
    expect(word).to_be_visible()
    word.hover()
    expect(word).to_be_visible()
    page.mouse.move(400, 600)
    expect(word).to_be_hidden()


def test_a_count_drops_down_its_word_by_keyboard(w, ui):
    page = ui()
    _, count, word = scoreboard(page)
    page.get_by_label("Search or describe a task").focus()
    page.keyboard.press("Escape")
    count("stopped or blocked").focus()
    page.keyboard.press("Tab")
    focused(page, count("need you"))
    expect(word).to_be_visible()
    page.keyboard.press("Escape")
    expect(word).to_be_hidden()
    page.keyboard.press("Enter")
    expect(word).to_be_visible()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Shift+Tab")
    expect(word).to_be_hidden()


@pytest.mark.parametrize("width", [320, 374, 375, 390])
def test_a_count_drops_down_its_word_by_touch(w, browser, width):
    context = browser.new_context(
        viewport={"width": width, "height": 800}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    page.goto(w.url)
    board, count, word = scoreboard(page)
    count("working").tap()
    expect(word).to_be_visible()
    count("need you").tap()
    expect(word).to_be_visible()
    # On a phone it is between the menu button and the counts.
    shown = word.locator("> div")
    expect(shown).to_have_css("translate", "none")
    box, menu, counts = (x.bounding_box() for x in (shown, button(page, "Menu"), board))
    assert menu["x"] + menu["width"] <= box["x"]
    assert box["x"] + box["width"] <= counts["x"]
    assert counts["y"] <= box["y"]
    assert box["y"] + box["height"] <= counts["y"] + counts["height"]
    count("need you").tap()
    expect(word).to_be_hidden()
    count("need you").tap()
    expect(word).to_be_visible()
    page.touchscreen.tap(180, 700)
    expect(word).to_be_hidden()
    context.close()


@pytest.mark.parametrize("width", [620, 700, 850, 1000, 1100, 1193, 1194, 1440])
def test_the_scoreboard_is_right_of_the_bar(w, ui, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    ui()
    bar = page.get_by_role("form", name="Search or start a task").bounding_box()
    board = page.get_by_role("list", name="Unfinished tasks").bounding_box()
    assert bar["x"] + bar["width"] + 10 <= board["x"]
    assert board["x"] + board["width"] == width - 24
    assert board["y"] + board["height"] / 2 == bar["y"] + bar["height"] / 2
    assert board["height"] == 34
    assert bar["height"] == 58


@pytest.mark.parametrize("width", [320, 375, 619])
def test_the_scoreboard_is_above_the_bar_on_a_phone(w, ui, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    ui()
    bar = page.get_by_role("form", name="Search or start a task").bounding_box()
    board = page.get_by_role("list", name="Unfinished tasks").bounding_box()
    menu = button(page, "Menu").bounding_box()
    assert board["y"] + board["height"] + 8 == bar["y"]
    assert board["x"] + board["width"] == width - 12
    assert menu["x"] == bar["x"] == 12
    assert menu["y"] + menu["height"] / 2 == board["y"] + board["height"] / 2
    assert bar["width"] == width - 24
    assert board["height"] == 34
    assert bar["height"] == 58


@pytest.mark.parametrize("width", [320, 390])
@pytest.mark.parametrize("grows", [True, False], ids=["css", "older browser"])
def test_long_text_stays_in_view_on_a_phone(w, browser, width, grows):
    context = browser.new_context(
        viewport={"width": width, "height": 700}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    if not grows:
        page.add_init_script("CSS.supports = () => false")
    page.goto(w.url)
    if not grows:
        page.add_style_tag(content="textarea { field-sizing: fixed !important }")
    bar = page.get_by_role("form", name="Search or start a task")
    box = page.get_by_label("Search or describe a task")
    box.tap()
    box.press_sequentially("Fix the footer on the settings page so that it stays in place")
    button(bar, "Choose project").wait_for()
    text, form = box.bounding_box(), bar.bounding_box()
    assert box.evaluate("t => t.scrollHeight <= t.clientHeight && t.scrollTop === 0")
    assert text["height"] > 40  # several lines
    assert text["width"] >= form["width"] - 70  # all but the icon
    assert button(bar, "Choose project").bounding_box()["y"] >= text["y"] + text["height"]
    # A very long text scrolls, and its end stays in view.
    box.press_sequentially(" and keeps its links" * 12)
    assert box.evaluate(
        "({ parentElement: v }) => v.scrollHeight > v.clientHeight"
        " && v.scrollTop + v.clientHeight >= v.scrollHeight - 4"
    )
    box.fill("")
    assert box.bounding_box()["height"] < 40
    context.close()


def test_other_boxes_grow_the_same_without_the_css(w, browser):
    """The message box of a card and the editor of a brief."""
    w.ask(w.task())
    t = w.store.new_task("Fix the footer", "app")
    long = "Fix the footer so that it stays in place. " * 6

    def heights(grows):
        context = browser.new_context(
            viewport={"width": 390, "height": 700}, has_touch=True, is_mobile=True
        )
        page = context.new_page()
        if not grows:
            page.add_init_script("CSS.supports = () => false")
        found = []
        for path, label in (("", "Your message"), (f"#task/{t}", "Task description")):
            page.goto("about:blank")
            page.goto(f"{w.url}/{path}")
            if not grows:
                page.add_style_tag(content="textarea { field-sizing: fixed !important }")
            if path:
                button(page, "Edit").click()
            box = page.get_by_label(label)
            for text in ("a", long, long * 2, long * 20, "a"):
                box.fill(text)
                found.append(round(box.bounding_box()["height"]))
        context.close()
        return found

    usual = heights(True)
    assert usual[0] < usual[1] < usual[3]  # the message box
    assert usual[5] < usual[7] < usual[8]  # the editor, which starts higher
    assert heights(False) == usual


def test_theme_switch_keeps_drafts_and_persists_across_pages(w, ui, page):
    task = w.task()
    w.ask(task)
    page.emulate_media(color_scheme="light")
    ui()
    body = page.locator("body")
    expect(body).to_have_css("background-color", "rgb(25, 25, 25)")
    expect(body).to_have_css("color", "rgb(239, 239, 239)")
    expect(side(page)).to_have_css("background-color", "rgb(32, 32, 32)")
    page.get_by_label("Your message").fill("Keep this draft")
    look(page, "Medium")
    expect(page.get_by_label("Your message")).to_have_value("Keep this draft")
    expect(body).to_have_css("background-color", "rgb(23, 23, 23)")
    expect(body).to_have_css("color", "rgb(229, 229, 229)")
    ui(f"#task/{task}")
    expect(body).to_have_css("background-color", "rgb(23, 23, 23)")
    look(page, "Claude")
    ui()
    expect(body).to_have_css("background-color", "rgb(25, 25, 25)")


def pose(page, name, **options):
    expect(side(page).locator(".robot")).to_have_attribute("data-pose", name, **options)


def poses(page):
    """Every pose from now on, also one that lasts less than a check."""
    page.evaluate("""() => {
        window.poses = []
        const robot = document.querySelector('#side .robot')
        new MutationObserver(() => window.poses.push(robot.dataset.pose))
            .observe(robot, { attributeFilter: ['data-pose'] })
    }""")
    return lambda: page.evaluate("window.poses")


def test_the_idle_robot_fades_in_the_closed_sidebar_and_blinks_in_the_open_one(w, ui):
    page = ui()
    visor = side(page).locator(".fill-robot-light")
    pose(page, "idle")
    expect(visor).to_have_css("animation-name", "robot-fade")
    dock(page)
    expect(visor).to_have_css("animation-name", "blink")


def test_the_medium_robot_lights_its_antenna_only_during_the_flash(w, ui):
    w.task()
    w.sup.tick()
    page = ui()
    look(page, "Medium")
    pose(page, "thinking")
    antenna = side(page).locator(".antenna")
    glow = side(page).locator(".visor").evaluate("el => getComputedStyle(el).filter")
    antenna.evaluate("""el => {
        const flash = el.getAnimations()[0]
        flash.pause()
        flash.currentTime = 1100
    }""")
    expect(antenna).to_have_css("fill", "rgb(145, 245, 249)")
    expect(antenna).to_have_css("filter", glow)
    antenna.evaluate("el => el.getAnimations()[0].currentTime = 0")
    expect(antenna).to_have_css("fill", re.compile(r"url\("))
    expect(antenna).not_to_have_css("filter", glow)


def test_the_robot_shows_what_happens(w, ui):
    t = w.task()
    w.sup.tick()
    page = ui()
    pose(page, "thinking")
    w.ask(t)
    pose(page, "attention")  # also while the agent works
    seen = poses(page)
    button(page, "Go with SQLite").click()
    expect(page.get_by_text("Answer saved")).to_be_visible()
    page.wait_for_timeout(600)
    assert "acknowledging" in seen()
    assert seen()[-1] not in ("acknowledging", "attention")
    w.runner.down = True
    with pytest.raises(Exception, match="the runner is down"):
        w.sup.tick()
    pose(page, "error")


def test_the_robot_shows_an_outage_and_wakes_up(w, ui):
    page = ui()
    seen = poses(page)
    w.stop()
    pose(page, "offline")
    w.serve()
    pose(page, "idle", timeout=8000)
    assert seen() == ["offline", "waking", "idle"]
    with config.lock(w.ops.cfg.home, "update"):
        page.wait_for_timeout(300)
        w.stop()
        pose(page, "progress-bar")
    w.serve()
    pose(page, "idle", timeout=8000)


def test_the_robot_celebrates_a_merge_but_not_a_task_without_one(w, ui):
    w.ready(w.task())
    quiet = w.task("Quiet", "Quiet")
    page = ui()
    seen = poses(page)
    w.ops.done(quiet, force=True)
    expect(side(page).get_by_text("Quiet")).to_have_count(0)
    assert "success" not in seen()
    button(page, "Merge").click()
    expect(page.get_by_text("Merged, watching the pipeline")).to_be_visible()
    page.wait_for_timeout(1100)
    assert seen().count("success") == 1
    assert seen()[-1] != "success"


@pytest.mark.parametrize(
    ("theme", "body", "light", "cream"),
    [
        ("Claude", "rgb(219, 110, 83)", "rgb(255, 210, 138)", "rgb(255, 233, 196)"),
        ("Medium", "rgb(103, 133, 167)", "rgb(145, 245, 249)", "rgb(215, 250, 249)"),
    ],
)
def test_the_robot_follows_the_theme(w, ui, page, theme, body, light, cream):
    w.task()
    ui()
    look(page, theme)
    expect(side(page).locator(".robot .figure")).to_have_css("fill", re.compile(r"url\(.*#.+\)"))
    expect(side(page).locator(".robot stop").nth(1)).to_have_css("stop-color", body)
    expect(side(page).locator(".fill-robot-light")).to_have_css("fill", light)
    expect(side(page).locator(".visor")).to_have_css("filter", re.compile(r"drop-shadow\("))
    expect(page.locator("[data-sketch]")).to_be_visible()
    name = side(page).get_by_role("img", name="Cabana")
    expect(name.locator(".fill-robot-cream")).to_have_css("fill", cream)


@pytest.mark.parametrize("theme", ["Claude", "Medium"])
def test_scoreboard_counters_have_a_drawn_outline(ui, page, theme):
    ui()
    look(page, theme)
    board, _, _ = scoreboard(page)
    counters = board.get_by_role("button")
    expect(counters).to_have_count(4)
    expect(board).to_have_css("column-gap", "6px")
    fill = side(page).evaluate("el => getComputedStyle(el).backgroundColor")
    for counter in counters.all():
        outline = counter.locator("path").first
        expect(outline).to_have_css("fill", fill)
        expect(counter).to_have_css("width", "40px")
        expect(counter.locator("[data-digit]").first).to_have_css("height", "25.5px")
        counter.hover()
        color = counter.evaluate("el => getComputedStyle(el).color")
        expect(outline).to_have_css("stroke", color)


def test_menu_in_a_narrow_window(w, ui, page):
    page.set_viewport_size({"width": 500, "height": 800})
    w.task()
    ui()
    new = side(page).get_by_role("link", name="Links")
    expect(new).to_be_hidden()
    button(page, "Menu").click()
    expect(new).to_be_visible()
    page.mouse.click(480, 700)
    expect(new).to_be_hidden()
    button(page, "Menu").click()
    side(page).get_by_role("link", name=re.compile("Login")).click()
    expect(heading(page, "Login")).to_be_visible()
    expect(new).to_be_hidden()
    button(page, "Menu").click()
    new.click()
    expect(heading(page, "Links")).to_be_visible()
    expect(new).to_be_hidden()


def test_escape_closes_the_menu(w, ui, page):
    page.set_viewport_size({"width": 500, "height": 800})
    w.ask(w.task())
    ui()
    menu = button(page, "Menu")
    menu.click()
    expect(menu).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(menu).to_have_attribute("aria-expanded", "false")
    focused(page, menu)


def test_wide_window_has_no_menu_button(w, ui):
    w.task()
    page = ui()
    expect(side(page)).to_be_visible()
    expect(button(page, "Menu")).to_be_hidden()
    assert w.runner.sessions["s1"] is SessionStatus.IDLE


# agents and models


def models_dialog(page):
    side(page).hover()  # opens it in a wide window
    side(page).get_by_role("button", name="Settings").click()
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(heading(dialog, "Models")).to_be_visible()
    return dialog


def models_tab(dialog, name):
    return dialog.get_by_role("tab", name=re.compile(f"^{name}"))


def look(page, *names):
    """Picks these under Appearance, and closes the settings."""
    dialog = models_dialog(page)
    button(dialog, "Appearance").click()
    for name in names:
        button(dialog, name).click()
        expect(button(dialog, name)).to_have_attribute("aria-pressed", "true")
    button(dialog, "Close").click()
    expect(dialog).to_be_hidden()


def choose(page, trigger, label):
    trigger.click()
    page.get_by_role("option", name=re.compile(rf"^{re.escape(label)}")).first.click()


def search_model(page, dialog, role, words):
    """Search, and take the first match with Enter."""
    dialog.get_by_label(f"{role} model").click()
    box = page.get_by_role("combobox", name="Search models")
    box.fill(words)
    expect(page.get_by_role("option").first).to_be_visible()
    page.keyboard.press("Enter")
    expect(box).to_have_count(0)  # it fades out


def test_change_a_model_for_all_projects(w, ui):
    page = ui()
    dialog = models_dialog(page)
    save = dialog.get_by_role("button", name="Save")
    expect(save).to_be_disabled()
    lead = dialog.get_by_label("Lead model")
    expect(lead).to_have_text("Fake lead")
    lead.click()
    box = page.get_by_role("combobox", name="Search models")
    box.fill("5.6 opus")  # any order, in the name or the ID
    expect(page.get_by_role("option")).to_have_count(5)
    box.fill("opus 5-6 xhigh")
    expect(page.get_by_role("option")).to_have_count(1)
    box.fill("nothing like it")
    expect(page.get_by_text("No model matches")).to_be_visible()
    page.keyboard.press("Escape")  # closes only the list
    expect(box).to_be_hidden()
    expect(lead).to_have_text("Fake lead")
    search_model(page, dialog, "Lead", "opus low")
    expect(lead).to_have_text("Claude Opus 5.6 Low")
    expect(save).to_have_css("background-color", "rgb(255, 255, 255)")
    save.click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    expect(dialog).to_be_visible()
    expect(save).to_be_disabled()
    text = (w.ops.cfg.home / "config.toml").read_text()
    assert 'lead = "claude-opus-5-6-low"' in text and "# kept by every save" in text
    assert w.ops.cfg.model("website", "lead") == "claude-opus-5-6-low"


def test_each_agent_keeps_its_models_whatever_the_default(w, ui):
    page = ui()
    dialog = models_dialog(page)
    tab = functools.partial(models_tab, dialog)
    lead, default = dialog.get_by_label("Lead model"), dialog.get_by_label("Default agent")
    expect(tab("Cursor")).to_have_text("CursorDefault")
    expect(lead).to_have_text("Fake lead")
    tab("Claude Code").click()
    expect(lead).to_have_text("Claude Opus 5.6")
    expect(dialog.get_by_text("for example with /claude")).to_be_visible()
    choose(page, dialog.get_by_label("Lead effort"), "Max")
    choose(page, default, "Codex")
    expect(tab("Codex")).to_have_text("CodexDefault")
    expect(tab("Claude Code")).to_have_attribute("aria-selected", "true")
    button(dialog, "Save").click()  # both changes at once
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    expect(button(dialog, "Save")).to_be_disabled()
    tab("Cursor").click()
    expect(lead).to_have_text("Fake lead")
    now = w.ops.cfg.now
    assert (now.harness, now.models) == ("codex", config.STANDARD["codex"])
    assert now.models_on("claude-code")["lead"] == "claude-opus-5-6@max"
    assert now.models_on("cursor")["lead"] == "m-lead"


def test_a_default_agent_without_models_asks_for_them(w, ui):
    without_cursor(w)
    page = ui()
    dialog = models_dialog(page)
    choose(page, dialog.get_by_label("Default agent"), "Cursor")
    expect(models_tab(dialog, "Cursor")).to_have_attribute("aria-selected", "true")
    expect(dialog.get_by_text("Pick all four models of Cursor to save")).to_be_visible()
    expect(button(dialog, "Save")).to_be_disabled()
    for role in ("Lead", "Cheap", "Strong", "Review"):
        search_model(page, dialog, role, "opus low")
    button(dialog, "Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    assert w.ops.cfg.harness == "cursor"


def test_unsaved_models_survive_another_section(w, ui):
    page = ui()
    dialog = models_dialog(page)
    search_model(page, dialog, "Lead", "opus low")
    button(dialog, "Appearance").click()
    expect(button(dialog, "Save")).to_have_count(0)
    button(dialog, "Models").click()
    expect(dialog.get_by_label("Lead model")).to_have_text("Claude Opus 5.6 Low")
    expect(button(dialog, "Save")).to_be_enabled()


def test_the_guide_opens_from_a_command_and_the_settings(w, ui):
    page = ui()
    composer(page)
    page.keyboard.type("/guide")
    page.keyboard.press("Enter")
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(heading(dialog, "Guide")).to_be_visible()
    expect(dialog.get_by_text("/complex")).to_be_visible()
    for command in ("/automerge", "/ask"):
        expect(dialog.get_by_text(command, exact=True)).to_be_visible()
    keyboard = dialog.get_by_role("region", name="Keyboard")
    expect(keyboard.get_by_text("Move around the page, then Enter")).to_be_visible()
    # About two screens of the dialog.
    panel = dialog.get_by_role("region", name="Guide").locator("> div")
    assert panel.evaluate("e => e.scrollHeight / e.clientHeight") <= 2.4
    dialog.get_by_role("region", name="Agents and models").get_by_role("button").click()
    expect(heading(dialog, "Models")).to_be_visible()
    button(dialog, "Close").click()
    dialog = models_dialog(page)
    button(dialog, "Guide").click()
    expect(heading(dialog, "Guide")).to_be_visible()


def test_search_projects_in_models(w, ui):
    page = ui()
    dialog = models_dialog(page)
    scope = dialog.get_by_label("Settings for")
    search = page.get_by_role("combobox", name="Search projects")
    scope.click()
    focused(page, search)
    search.fill("nothing like it")
    expect(page.get_by_text("No matching projects")).to_be_visible()
    search.fill("SITE web")
    expect(page.get_by_role("option")).to_have_count(1)
    page.keyboard.press("Enter")
    expect(search).to_be_hidden()
    expect(scope).to_have_text("website")
    scope.click()
    expect(search).to_have_value("")
    search.fill("claude")
    expect(page.get_by_role("option")).to_have_count(0)  # only projects
    page.keyboard.press("Escape")
    expect(search).to_be_hidden()
    expect(scope).to_have_text("website")


def test_a_project_gets_its_own_agent_and_goes_back(w, ui):
    page = ui()
    dialog = models_dialog(page)
    scope = dialog.get_by_label("Settings for")
    save = dialog.get_by_role("button", name="Save")
    choose(page, scope, "app")
    expect(dialog.get_by_role("radio", name="Same as all projects")).to_be_checked()
    expect(dialog.get_by_text("Fake lead")).to_be_visible()
    expect(dialog.get_by_label("Lead model")).to_have_count(0)  # nothing to edit yet
    dialog.get_by_role("radio", name="Own agent and models").click()
    choose(page, dialog.get_by_label("Agent", exact=True), "Claude Code")
    expect(dialog.get_by_label("Lead model")).to_have_text("Claude Opus 5.6")
    expect(dialog.get_by_label("Lead effort")).to_have_text("Low")  # what cabana ships
    for role in ("Lead", "Cheap", "Strong", "Review"):
        search_model(page, dialog, role, "opus" if role != "Cheap" else "haiku")
    expect(dialog.get_by_label("Cheap effort")).to_have_count(0)  # it takes none
    expect(dialog.get_by_label("Lead effort")).to_have_text("Low")
    choose(page, dialog.get_by_label("Lead effort"), "High")
    choose(page, scope, "website")  # unsaved changes wait
    expect(dialog.get_by_role("radio", name="Same as all projects")).to_be_checked()
    choose(page, scope, "app")
    save.click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    app = w.ops.cfg.project("app")
    assert app.harness == "claude-code"
    assert app.models == {
        "lead": "claude-opus-5-6@high",
        "cheap": "claude-haiku-4-5",
        "strong": "claude-opus-5-6@medium",
        "review": "claude-opus-5-6@medium",
    }
    w.task()
    assert w.runner.agents == [("claude-code", "claude-opus-5-6@high")]

    scope.click()
    focused(page, page.get_by_role("combobox", name="Search projects"))
    own = page.get_by_role("option", name=re.compile("Own settings, Claude Code"))
    expect(own).to_have_attribute("aria-selected", "true")
    page.keyboard.press("Escape")
    dialog.get_by_role("radio", name="Same as all projects").click()
    expect(dialog.get_by_text("Fake lead")).to_be_visible()
    with page.expect_response("**/api/settings/project*"):  # it is disabled while it saves too
        save.click()
    expect(save).to_be_disabled()
    assert w.ops.cfg.project("app").harness == "cursor"
    text = (w.ops.cfg.home / "config.toml").read_text()
    assert "claude" not in text.split("[agents.claude-code]")[0]  # kept only for tasks on it


def test_a_model_that_is_not_listed_stays(w, ui):
    path = w.ops.cfg.home / "config.toml"
    path.write_text(path.read_text().replace('"m-lead"', '"retired-model"'))
    page = ui()
    dialog = models_dialog(page)
    expect(dialog.get_by_label("Cheap model")).to_have_text("Fake cheap")
    expect(dialog.get_by_label("Lead model")).to_have_text("retired-model")
    search_model(page, dialog, "Cheap", "grok high")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    assert w.ops.cfg.models["lead"] == "retired-model"
    assert w.ops.cfg.models["cheap"] == "grok-4.7-high"


def test_no_model_list_keeps_what_is_saved(w, ui):
    w.runner.down = True
    page = ui()
    dialog = models_dialog(page)
    expect(dialog.get_by_text("Could not list Cursor’s models: the runner is down")).to_be_visible()
    expect(dialog.get_by_label("Lead model")).to_have_text("m-lead")
    w.runner.down = False
    dialog.get_by_role("button", name="Try again").click()
    expect(dialog.get_by_label("Lead model")).to_have_text("Fake lead")
    expect(dialog.get_by_text("Could not list")).to_have_count(0)


def test_own_settings_start_from_the_latest_global_ones(w, ui):
    page = ui()
    dialog = models_dialog(page)
    scope = dialog.get_by_label("Settings for")
    choose(page, scope, "app")
    dialog.get_by_role("radio", name="Own agent and models").click()
    dialog.get_by_role("radio", name="Same as all projects").click()
    choose(page, scope, "All projects")
    search_model(page, dialog, "Lead", "opus low")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    choose(page, scope, "app")
    dialog.get_by_role("radio", name="Own agent and models").click()
    expect(dialog.get_by_label("Lead model")).to_have_text("Claude Opus 5.6 Low")


def test_a_broken_config_file_says_so(w, ui):
    (w.ops.cfg.home / "config.toml").write_text("[runner")
    page = ui()
    dialog = models_dialog(page)
    panel = dialog.get_by_role("region", name="Models", exact=True)
    expect(panel.get_by_text("config.toml")).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()


def test_a_refused_save_keeps_your_changes(w, ui):
    page = ui()
    dialog = models_dialog(page)
    search_model(page, dialog, "Lead", "opus max")
    (w.ops.cfg.home / "config.toml").write_text("[runner")
    dialog.get_by_role("button", name="Save").click()
    expect(page.get_by_text(re.compile(r"config\.toml: "))).to_be_visible()
    expect(dialog.get_by_label("Lead model")).to_have_text("Claude Opus 5.6 Max")
    expect(dialog.get_by_role("button", name="Save")).to_be_enabled()


def test_models_in_a_narrow_window(w, ui, page):
    page.set_viewport_size({"width": 400, "height": 700})
    ui()
    button(page, "Menu").click()
    dialog = models_dialog(page)
    expect(side(page)).to_be_hidden()
    search_model(page, dialog, "Lead", "opus low")
    expect(dialog.get_by_label("Lead model")).to_have_text("Claude Opus 5.6 Low")
    dialog.get_by_role("button", name="Close").click()
    expect(dialog).to_be_hidden()
    focused(page, button(page, "Menu"))


# adding a project


def add_dialog(page):
    button(dock(page), "Add project").click()
    dialog = page.get_by_role("dialog", name="Add project", exact=True)
    expect(dialog).to_be_visible()
    return dialog


def pick_repository(page, dialog, words, choice=None):
    """Search and take a match: the first with Enter, or the one that has this text."""
    dialog.get_by_label("Repository", exact=True).click()
    box = page.get_by_role("combobox", name="Search repositories")
    box.fill(words)
    expect(page.get_by_role("option").first).to_be_visible()
    if choice:
        page.get_by_role("option", name=re.compile(re.escape(choice))).click()
    else:
        page.keyboard.press("Enter")
    expect(box).to_have_count(0)


def test_add_a_nearby_repository(w, ui):
    path = w.beside("budget-app", "https://me:SECRET@github.com/me/budget-app.git", "master")
    w.beside("notes")
    page = ui()
    dialog = add_dialog(page)
    expect(button(dialog, "Add project")).to_be_disabled()
    dialog.get_by_label("Repository", exact=True).click()
    # Not the project's own repository. The last one shows the local copy of the first.
    expect(page.get_by_role("option")).to_have_text(
        [re.compile("^budget-app"), re.compile("^notes"), "Show local copies"]
    )
    box = page.get_by_role("combobox", name="Search repositories")
    focused(page, box)
    page.keyboard.press("Escape")
    expect(box).to_have_count(0)  # it fades out
    pick_repository(page, dialog, "budget")
    expect(button(dialog, "Add project")).to_have_css("background-color", "rgb(255, 255, 255)")
    expect(dialog.get_by_label("Name")).to_have_value("budget-app")
    expect(dialog.get_by_label("Base branch")).to_have_value("master")
    expect(dialog.get_by_text("GitHub on github.com")).to_be_visible()
    expect(dialog).not_to_contain_text("SECRET")
    button(dialog, "More options").click()
    dialog.get_by_label("Tests").fill("npm run lint && npm test")
    dialog.get_by_label("Name").fill("budget")
    button(dialog, "Add project").click()
    expect(page.get_by_text("Added budget")).to_be_visible()
    expect(dialog).to_be_hidden()
    p = w.ops.cfg.projects["budget"]
    assert (p.path, p.base, p.forge_host) == (path.resolve(), "master", "github.com")
    assert (p.test, p.lint, p.setup) == (["npm run lint && npm test"], [], [])
    composer(page)
    project(page, "budget")  # it takes tasks without a restart


def test_a_remote_hides_its_local_copies(w, ui, monkeypatch):
    def remote(name):
        return {"forge": "github", "host": "github.com", "name": name}

    away = {
        "repositories": [remote("me/budget"), remote("me/recipes")],
        "accounts": [{"forge": "github", "host": "github.com"}],
        "problems": [],
    }
    monkeypatch.setattr(onboard, "repositories", lambda cfg: away)
    w.beside("a-budget-copy", "git@github.com:me/budget.git")
    path = w.beside("budget", "https://github.com/Me/Budget.git")
    w.beside("notes")
    page = ui()
    dialog = add_dialog(page)
    dialog.get_by_label("Repository", exact=True).click()
    options = page.get_by_role("option")
    expect(options).to_have_count(4)  # budget, notes, recipes and the last one
    expect(options.filter(has_text="github.com")).to_have_count(2)
    box = page.get_by_role("combobox", name="Search repositories")
    box.fill("copy")  # only in the name of the folder
    expect(options).to_have_count(1)
    expect(options).to_contain_text("a-budget-copy")
    box.fill("budget")
    expect(options).to_have_count(2)
    page.keyboard.press("ArrowDown")
    last = options.last
    expect(last).to_have_text("Show local copies")
    expect(last).to_have_attribute("data-highlighted", "")
    page.keyboard.press("Enter")
    expect(options).to_have_count(4)
    expect(last).to_have_text("Hide local copies")
    expect(last).to_have_attribute("data-highlighted", "")  # Enter again takes it back
    focused(page, box)
    page.keyboard.press("Enter")
    expect(options).to_have_count(2)
    last.click()
    expect(options).to_have_count(4)
    last.click()
    expect(options).to_have_count(2)
    options.first.click()  # takes the copy named like the repository, and clones nothing
    expect(dialog.get_by_text("GitHub on github.com")).to_be_visible()
    button(dialog, "Add project").click()
    expect(page.get_by_text("Added budget")).to_be_visible()
    assert w.ops.cfg.projects["budget"].path == path.resolve()


def test_add_a_project_from_the_bar(w, ui):
    w.beside("budget-app")
    page = ui()
    bar = composer(page)
    text = page.get_by_label("Search or describe a task")
    dialog = page.get_by_role("dialog", name="Add project", exact=True)
    page.keyboard.type("Fix the footer @")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(dialog).to_be_visible()
    page.keyboard.press("Escape")  # changes nothing
    expect(dialog).to_be_hidden()
    focused(page, text)
    is_open(bar)
    expect(text).to_have_value("Fix the footer ")
    tagged(bar)
    bar.get_by_role("button", name=re.compile("^Project")).click()
    bar.get_by_role("option", name="Add project").click()
    pick_repository(page, dialog, "budget")
    button(dialog, "Add project").click()
    expect(dialog).to_be_hidden()
    focused(page, text)
    tagged(bar, "budget-app")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["project"]) == ("Fix the footer", "budget-app")


def test_an_unknown_name_after_at_does_not_offer_to_add_a_project(w, ui):
    page = ui()
    bar = composer(page)
    page.keyboard.type("@add")
    expect(bar.get_by_role("option")).to_have_text(["Add project"])
    page.keyboard.type("ress")
    expect(bar.get_by_role("listbox", name="Projects")).to_have_count(0)


@pytest.mark.parametrize(
    "open_dialog, field, search",
    [
        (models_dialog, "Lead model", "Search models"),
        (add_dialog, "Repository", "Search repositories"),
    ],
)
def test_a_click_outside_closes_a_sidebar_dialog(w, ui, open_dialog, field, search):
    page = ui()
    dialog = open_dialog(page)
    dialog.get_by_label(field, exact=True).click()
    box = page.get_by_role("combobox", name=search)
    focused(page, box)
    dialog.get_by_role("heading").first.click()  # closes only the list
    expect(box).to_have_count(0)
    expect(dialog).to_be_visible()
    page.mouse.click(5, 5)
    expect(dialog).to_be_hidden()


def test_add_by_a_typed_path(w, ui, tmp_path):
    far = tmp_path / "far" / "away"
    far.mkdir(parents=True)
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, str(far))
    expect(dialog.get_by_role("alert")).to_contain_text("is not a Git repository")
    expect(button(dialog, "Add project")).to_be_disabled()
    sh("git", "clone", str(w.repo), ".", cwd=far)
    sh("git", "remote", "set-url", "origin", "git@github.com:me/away.git", cwd=far)
    pick_repository(page, dialog, str(far), "Use this path")
    expect(dialog.get_by_label("Name")).to_have_value("away")
    expect(dialog.get_by_role("alert")).to_have_count(0)
    pick_repository(page, dialog, str(w.repo))
    expect(dialog.get_by_role("alert")).to_contain_text("Already added as app")


def test_an_unclear_host_needs_your_choice(w, ui):
    w.beside("team-site", "https://git.example.com/team/site.git")
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, "team")
    expect(dialog.get_by_text("Cannot tell if git.example.com is GitHub or GitLab")).to_be_visible()
    expect(dialog.get_by_role("radio", checked=True)).to_have_count(0)
    expect(button(dialog, "Add project")).to_be_disabled()
    dialog.get_by_role("radio", name="GitLab").click()
    dialog.get_by_label("Host").fill("")
    expect(button(dialog, "Add project")).to_be_disabled()
    dialog.get_by_label("Host").fill("gitlab.example.com")
    button(dialog, "Add project").click()
    expect(dialog).to_be_hidden()
    p = w.ops.cfg.projects["team-site"]
    assert (p.forge, p.forge_host) == ("gitlab", "gitlab.example.com")


def test_add_without_a_remote_or_with_one_it_cannot_use(w, ui):
    w.beside("folder", "/srv/git/x.git")
    w.beside("scratch")
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, "folder")
    expect(dialog.get_by_text("origin is not on a server")).to_be_visible()
    expect(button(dialog, "Add project")).to_be_disabled()
    pick_repository(page, dialog, "scratch")
    expect(dialog.get_by_text("Approving merges into main on this computer")).to_be_visible()
    button(dialog, "Add project").click()
    expect(dialog).to_be_hidden()
    assert w.ops.cfg.projects["scratch"].base == "main"


def test_a_refused_project_keeps_what_you_typed(w, ui):
    w.beside("scratch")
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, "scratch")
    dialog.get_by_label("Name").fill("app")
    button(dialog, "Add project").click()
    expect(page.get_by_text("Project 'app' already exists")).to_be_visible()
    expect(dialog.get_by_label("Name")).to_have_value("app")
    dialog.get_by_label("Name").fill("other")
    dialog.get_by_label("Name").press("Enter")
    expect(dialog).to_be_hidden()
    assert "other" in w.ops.cfg.projects


def test_a_slow_check_does_not_replace_a_newer_pick(w, ui, monkeypatch):
    w.beside("first")
    w.beside("second")
    check, go_on = web.projects.check, threading.Event()

    def slow(cfg, path):
        if path.endswith("first"):
            go_on.wait(5)
        return check(cfg, path)

    monkeypatch.setattr(web.projects, "check", slow)
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, "first")
    pick_repository(page, dialog, "second")
    expect(dialog.get_by_label("Name")).to_have_value("second")
    with page.expect_response("**/api/projects/check"):
        go_on.set()
    expect(dialog.get_by_label("Name")).to_have_value("second")


def test_enter_takes_the_path_you_typed(w, ui):
    w.beside(f"{w.repo.name}-site")
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, str(w.repo))
    expect(dialog.get_by_role("alert")).to_contain_text("Already added as app")
    pick_repository(page, dialog, str(w.folder / f"{w.repo.name}-site"))
    expect(dialog.get_by_label("Name")).to_have_value(f"{w.repo.name}-site")


def test_an_agent_asks_to_add_a_repository(w, ui):
    path = w.beside("api", "https://github.com/me/api.git")
    t = w.task()
    q = {"path": str(path), "why": "The API must return the streak.", "summary": "Half done."}
    w.ops.request_project(
        t, json.dumps(q | {"setup": ["npm ci"], "test": ["npm test"], "lint": []})
    )
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("Add api to cabana?")).to_be_visible()
    expect(main.get_by_text("Remote: GitHub on github.com")).to_be_visible()
    expect(main.get_by_text("npm ci")).to_be_visible()
    expect(button(page, "Show me a mockup")).to_have_count(0)
    button(page, "Go with Add project").click()
    expect(page.get_by_text("Answer saved")).to_be_visible()
    assert w.ops.cfg.project("api").test == ["npm test"]


def test_a_slow_add_does_not_close_another_dialog(w, ui, monkeypatch):
    w.beside("scratch")
    add, go_on = web.projects.add, threading.Event()

    def slow(*a, **kw):
        go_on.wait(5)
        return add(*a, **kw)

    monkeypatch.setattr(web.projects, "add", slow)
    page = ui()
    dialog = add_dialog(page)
    pick_repository(page, dialog, "scratch")
    button(dialog, "Add project").click()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    models = models_dialog(page)
    go_on.set()
    expect(page.get_by_text("Added scratch")).to_be_visible()
    page.wait_for_timeout(300)
    expect(models).to_be_visible()


def test_add_project_in_a_narrow_window(w, ui, page):
    w.beside("scratch")
    page.set_viewport_size({"width": 400, "height": 700})
    ui()
    button(page, "Menu").click()
    dialog = add_dialog(page)
    expect(side(page)).to_be_hidden()
    pick_repository(page, dialog, "scratch")
    button(dialog, "More options").click()
    expect(dialog.get_by_label("Lint")).to_be_visible()
    button(dialog, "Add project").click()
    expect(dialog).to_be_hidden()
    focused(page, button(page, "Menu"))


# a new computer


@pytest.fixture
def fresh(tmp_path, monkeypatch, page):
    """The page on a computer with nothing set up, and the folder of its fake tools."""
    folder = tmp_path / "computer"
    for key, value in new_computer(folder).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr(robot, "app", lambda: tmp_path / "cabana.app")
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world", projects=False)
    world.use_fakes(lambda *a: monkeypatch.setattr(*a))
    monkeypatch.setattr(web, "STREAM_SECONDS", 0.03)
    world.serve()
    page.set_default_timeout(8000)
    page.goto(world.url)
    yield page, world, folder
    page.goto("about:blank")
    world.stop()
    world.store.db.close()


def test_setup_menu_keeps_keyboard_focus_in_a_narrow_window(fresh):
    page, _, _ = fresh
    page.set_viewport_size({"width": 800, "height": 700})
    menu = button(page, "Menu")
    menu.focus()
    press(page, "Enter")
    queue = side(page).get_by_role("link", name="Queue")
    focused(page, queue)
    press(page, "Shift+Tab")
    focused(page, button(side(page), "Settings"))
    press(page, "Tab")
    focused(page, queue)
    press(page, "Tab")
    focused(page, side(page).get_by_role("link", name="Completed"))
    press(page, "Escape")
    focused(page, menu)


def test_setup_shortcuts_focus_the_step(fresh):
    page, _, _ = fresh
    button(page, "Connect an agent").press("Enter")
    focused(page, button(page, "Install: Cursor"))
    button(page, "Save your name and email").press("Enter")
    focused(page, page.get_by_label("Name", exact=True))
    press(page, "Tab")
    focused(page, page.get_by_label("Email", exact=True))


def test_set_up_a_new_computer_to_the_first_task(fresh):
    page, w, folder = fresh
    choose = button(page, "Choose a repository")
    expect(heading(page, "Set up Cabana")).to_be_visible()
    expect(choose).to_be_disabled()
    button(page, "Install: Claude Code").click()
    row = page.get_by_role("group", name="Claude Code")
    expect(row.get_by_role("link", name="Open the page again")).to_have_attribute(
        "href", "https://claude.example/login"
    )
    button(page, "Connect: GitHub").click()
    expect(page.get_by_text("AB12-CD34")).to_be_visible()
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    button(page, "Copy code").click()
    expect(button(page, "Copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == "AB12-CD34"
    (folder / "go").touch()
    expect(row.get_by_text("In use")).to_be_visible()
    expect(page.get_by_label("Name", exact=True)).to_have_value("Sam Lee")
    expect(choose).to_be_disabled()
    todo = page.get_by_role("list", name="Still to do")
    expect(todo.get_by_role("listitem")).to_have_text(["Save your name and email"])
    button(page, "Save").click()
    expect(todo).to_have_count(0)
    expect(choose).to_have_css("background-color", "rgb(255, 255, 255)")
    choose.click()
    dialog = page.get_by_role("dialog", name="Add project", exact=True)
    pick_repository(page, dialog, "recipes", "recipes")
    expect(dialog.get_by_text("GitHub on github.com")).to_be_visible(timeout=8000)
    button(dialog, "Add project").click()
    guide = page.get_by_role("dialog", name="Settings", exact=True)
    expect(heading(guide, "Guide")).to_be_visible()
    page.keyboard.press("Escape")
    expect(guide).to_be_hidden()
    text = page.get_by_label("Search or describe a task")
    focused(page, text)
    page.keyboard.type("Scale a recipe")
    page.keyboard.press("Enter")
    expect(heading(page, "Scale a recipe")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["project"], w.ops.cfg.now.harness) == ("recipes", "claude-code")
    assert (folder / "me/Repos/recipes/.git").is_dir()
    # The guide opens only after the first project.
    w.beside("scratch")
    page.goto(f"{w.url}#setup")
    button(page, "Add another repository").click()
    pick_repository(page, dialog, str(w.folder / "scratch"))
    button(dialog, "Add project").click()
    focused(page, text)
    expect(guide).to_have_count(0)


def test_setup_installs_the_app(fresh):
    page, w, folder = fresh
    row = page.get_by_role("group", name="Cabana in its own window")
    expect(row.get_by_text("Install page as app")).to_be_visible()  # until Chrome offers it
    page.evaluate("""() => {
        const offer = new Event('beforeinstallprompt', { cancelable: true });
        offer.prompt = async () => { window.asked = true; };
        offer.userChoice = Promise.resolve({ outcome: 'accepted' });
        dispatchEvent(offer);
    }""")
    button(page, "Install: Cabana").click()
    page.wait_for_function("window.asked")
    expect(button(page, "Install: Cabana")).to_have_count(0)
    page.evaluate("dispatchEvent(new Event('appinstalled'))")
    expect(row.get_by_text("Installed", exact=True)).to_be_visible()
    # Safari has no such window, so it shows the steps until its app is there.
    page.add_init_script(
        "Object.defineProperty(navigator, 'vendor', { get: () => 'Apple Computer, Inc.' })"
    )
    page.reload()
    expect(row.get_by_text("Add to Dock")).to_be_visible()
    contents = folder / "me/Applications/Cabana.app/Contents"
    contents.mkdir(parents=True)
    info = {"CFBundleIdentifier": "com.apple.Safari.WebApp.1", "Manifest": {"start_url": w.url}}
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    page.reload()
    expect(row.get_by_text("Installed", exact=True)).to_be_visible()


def test_setup_logins_can_fail_or_be_cancelled(fresh):
    page, _, _ = fresh
    button(page, "Install: Codex").click()
    expect(page.get_by_role("alert")).to_have_text("The account has no plan", timeout=8000)
    button(page, "Install: Cursor").click()
    row = page.get_by_role("group", name="Cursor")
    expect(row.get_by_role("link")).to_be_visible(timeout=8000)
    button(row, "Cancel").click()
    expect(button(page, "Log in: Cursor")).to_be_visible(timeout=8000)
    button(page, "Connect: GitLab").click()
    button(page, "Cancel: GitLab").click()
    expect(page.get_by_label("GitLab server")).to_have_count(0)
    button(page, "Connect: GitLab").click()
    page.get_by_label("GitLab server").fill("git.example.com")
    page.get_by_label("Access token").fill("good")
    button(page, "Connect").last.click()
    expect(page.get_by_role("group", name="GitLab").get_by_text("git.example.com")).to_be_visible(
        timeout=8000
    )


def test_a_second_gitlab_server(fresh):
    page, _, _ = fresh
    row = page.get_by_role("group", name="GitLab", exact=True)
    button(page, "Connect: GitLab").click()
    for host, servers in (
        ("git.example.com", "git.example.com"),
        ("code.example.com", "code.example.com, git.example.com"),
    ):
        page.get_by_label("GitLab server").fill(host)
        page.get_by_label("Access token").fill("good")
        button(row, "Connect").click()
        expect(row.get_by_text(servers, exact=True)).to_be_visible(timeout=8000)
        expect(page.get_by_label("GitLab server")).to_have_count(0)
        button(page, "Add server: GitLab").click()
        expect(page.get_by_label("GitLab server")).to_have_value("")
    button(page, "Cancel: GitLab").click()
    expect(row.get_by_text(servers, exact=True)).to_be_visible()


def test_settings_show_the_logins_of_this_computer(fresh):
    page, _, folder = fresh
    (folder / "go").touch()
    button(page, "Install: Claude Code").click()
    button(page, "Connect: GitHub").click()
    row = page.get_by_role("group", name="GitHub")
    expect(row.get_by_text("Connected", exact=True)).to_be_visible()
    expect(page.get_by_text("In use", exact=True)).to_be_visible()
    button(side(page), "Settings").press("Enter")
    dialog = page.get_by_role("dialog", name="Settings", exact=True)
    expect(dialog.get_by_role("note", name="Version")).to_have_text(update.name(update.commit()))
    button(dialog, "Connections").click()
    panel = dialog.get_by_role("region", name="Connections")
    for name, status in (
        ("Claude Code", "Logged in"),
        ("Codex", "Not installed"),
        ("GitHub", "Logged in"),
        ("GitLab", "Not logged in"),
    ):
        row = panel.get_by_role("group", name=name, exact=True)
        expect(row.get_by_text(status, exact=True)).to_be_visible()
    expect(panel.get_by_text("Cloud agents")).to_have_count(0)
    press(page, "Escape")
    page.goto(f"{page.url.partition('#')[0]}#completed")
    button(side(page), "Settings").press("Enter")
    button(dialog, "Connections").click()
    button(panel, "setup page").click()
    expect(dialog).to_have_count(0)
    expect(heading(page, "Set up Cabana")).to_be_visible()


def test_setup_opens_again_from_the_bar(fresh, w, page):
    page.goto(w.url)
    page.get_by_label("Search or describe a task").click()
    page.keyboard.type("/setup")
    page.keyboard.press("Enter")
    expect(heading(page, "Set up Cabana")).to_be_visible()
    expect(button(page, "Add another repository")).to_be_visible(timeout=8000)


# in the cloud


def cloud_lead(bar, model, effort):
    expect(bar.get_by_text("Cloud lead", exact=True)).to_be_visible()
    expect(bar.get_by_label("Lead model", exact=True)).to_have_text(model)
    expect(bar.get_by_label("Lead effort", exact=True)).to_have_text(effort)


def test_a_task_in_the_cloud(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    page.keyboard.type("/cloud")
    page.keyboard.press("Enter")
    tagged(bar, "Cloud")
    cloud_lead(bar, "Grok 4.7", "Medium")
    page.keyboard.type("Fix the footer @app")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_text("Working in the cloud")).to_be_visible()
    menu = task_menu(page)
    expect(menu.get_by_role("menuitem", name="Open in Cursor")).to_have_attribute(
        "href", "https://cursor.com/agents/bc-1"
    )
    press(page, "Escape")
    expect(main.get_by_title("Runs on Cursor’s servers")).to_have_text("Cloud")
    [t] = w.store.tasks()
    assert t["cloud"] and not w.runner.started
    w.sup.cloud_errors = {t["id"]: "Cursor could not be reached."}
    expect(main.get_by_text("Offline, checking again")).to_be_visible()
    w.sup.cloud_errors = {}
    w.store.rename(t["id"], "Footer")
    w.stopped(t["id"])
    page.goto(w.url)
    expect(page.get_by_role("link", name="Open in Cursor")).to_be_visible()
    w.ops.done(t["id"], force=True)
    w.task()
    page.goto(f"{w.url}/#task/{t['id']}")
    mark = page.get_by_title("Runs on Cursor’s servers")
    expect(mark).to_be_visible()  # also once it is over
    page.goto(f"{w.url}/#task/{t['id'] + 1}")
    expect(heading(page, "Login")).to_be_visible()
    expect(mark).to_have_count(0)


def test_the_bar_shows_the_cloud_model_of_the_workflow(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    for word in ("/cloud", "/quick"):
        page.keyboard.type(word)
        page.keyboard.press("Enter")
    tagged(bar, "Quick", "Cloud")
    cloud_lead(bar, "Grok 4.7", "Low")
    bar.get_by_label("Lead effort", exact=True).click()
    bar.get_by_role("option", name="High").click()
    tagged(bar, "Cloud")  # another model ends the quick workflow
    cloud_lead(bar, "Grok 4.7", "High")


def test_pick_the_cloud_lead_of_one_task(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    for word in ("/cloud", "/save"):
        page.keyboard.type(word)
        page.keyboard.press("Enter")
    bar.get_by_label("Lead model", exact=True).click()
    bar.get_by_role("option", name="Composer 3").click()
    expect(bar.get_by_label("Lead model", exact=True)).to_have_text("Composer 3")
    tagged(bar, "Cloud", "Save for later")
    page.keyboard.type("Fix the footer @app")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    [t] = w.store.tasks()
    assert (t["cloud"], t["lead"], t["lead_agent"]) == (1, "composer-3", "cursor")
    main = page.get_by_role("main")
    expect(main.get_by_label("Agent for this task")).to_have_count(0)
    main.get_by_label("Lead model").click()
    page.get_by_role("option", name="Grok 4.7").click()
    effort = main.get_by_label("Lead effort")
    expect(effort).to_have_text("Medium")  # Composer has none to keep
    effort.click()
    expect(page.get_by_role("option")).to_have_text(["Low", "Medium", "High"])  # no "Default"
    page.keyboard.press("Escape")
    choose(page, effort, "High")
    button(main, "Start").click()
    expect(main.get_by_text("Working in the cloud")).to_be_visible()
    assert w.store.session(t["id"])["model"] == "grok-4.7@high"


def test_a_cloud_model_in_plain_words(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    page.keyboard.type("/cloud")
    page.keyboard.press("Enter")
    cloud_lead(bar, "Grok 4.7", "Medium")
    page.keyboard.insert_text("Fix the footer, grok 4.7 high, ")
    cloud_lead(bar, "Grok 4.7", "High")
    button(bar, "Remove Cloud").click()  # the name goes back into the text
    expect(bar.get_by_label("Search or describe a task")).to_have_value(re.compile("grok 4.7 high"))


def test_the_cloud_and_a_picked_agent_exclude_each_other(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    for word, tag in (("/codex", None), ("/cloud", "Cloud"), ("/codex", None)):
        page.keyboard.type(word)
        page.keyboard.press("Enter")
        tagged(bar, *([tag] if tag else []))
    expect(bar.get_by_label("Agent: Codex")).to_be_visible()


@pytest.mark.parametrize(
    "said", ["Fix the footer, slash cloud", "Fix the footer. Run it in the cloud."]
)
def test_the_cloud_in_plain_words(w, ui, said):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    page.keyboard.insert_text(said)
    tagged(bar, "Cloud")


def cannot_run(w, project, problem="Not on github.com"):
    w.cloud.connect("good-key")
    w.sup.cloud_checks = {project: {"problem": problem, "warnings": []}}


def test_the_project_menu_says_what_cannot_run_in_the_cloud(w, ui):
    cannot_run(w, "app")
    page = ui()
    bar = composer(page)
    page.keyboard.type("/cloud")
    page.keyboard.press("Enter")
    page.keyboard.type("Fix the footer @")
    row = bar.get_by_role("option", name="app Not on github.com")
    expect(row).to_be_disabled()
    row.click(force=True)
    tagged(bar, "Cloud")
    page.keyboard.type("app")
    expect(button(bar, "Select")).to_be_disabled()
    page.keyboard.press("Enter")
    tagged(bar, "Cloud")
    for _ in "app":
        page.keyboard.press("Backspace")
    page.keyboard.press("Enter")  # the first one that can
    tagged(bar, "website", "Cloud")
    expect(button(bar, "Start task")).to_be_enabled()


def test_the_cloud_is_off_for_a_project_that_cannot_run_there(w, ui):
    cannot_run(w, "app")
    page = ui()
    bar = composer(page)
    page.keyboard.type("@app")
    page.keyboard.press("Enter")
    page.keyboard.type("/cloud")
    expect(bar.get_by_role("option", name="/cloud Not on github.com")).to_be_disabled()
    page.keyboard.press("Enter")
    page.keyboard.press("Space")
    tagged(bar, "app")


def test_a_dictated_project_that_cannot_run_in_the_cloud(w, ui):
    cannot_run(w, "app")
    page = ui()
    bar = composer(page)
    page.keyboard.insert_text("Fix the footer in the app project. Run it in the cloud.")
    tagged(bar, "app", "Cloud")
    said = bar.get_by_text("app cannot run in the cloud: Not on github.com.")
    expect(said).to_be_visible()
    expect(button(bar, "Start task")).to_be_disabled()
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    assert not w.store.tasks()
    button(bar, "Remove Cloud").click()
    expect(said).to_have_count(0)
    expect(button(bar, "Start task")).to_be_enabled()


def test_a_warning_does_not_stop_a_task_in_the_cloud(w, ui):
    w.cloud.connect("good-key")
    text, url = "Cursor may not have access to me/app.", "https://example.com/allow"
    warning = {"text": text, "url": url}
    w.sup.cloud_checks = {"app": {"problem": None, "warnings": [warning]}}
    page = ui()
    bar = composer(page)
    for word in ("/cloud", "@app"):
        page.keyboard.type(word)
        page.keyboard.press("Enter")
    expect(bar.get_by_text(text)).to_be_visible()
    expect(bar.get_by_role("link", name="Allow access")).to_have_attribute("href", url)
    page.keyboard.type("Fix the footer")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    [t] = w.store.tasks()
    assert t["cloud"]


def three_tags(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    for word in ("/quick", "/cloud", "@app"):
        page.keyboard.type(word)
        page.keyboard.press("Enter")
    tagged(bar, "app", "Quick", "Cloud")
    return page, bar


def test_the_cursor_moves_among_the_tags(w, ui):
    page, bar = three_tags(w, ui)
    box = bar.get_by_label("Search or describe a task")
    cursor = bar.locator("[data-cursor]")
    page.keyboard.type("Hi")
    press(page, "ArrowLeft", "ArrowLeft")
    expect(cursor).to_have_count(0)  # at the start of the text
    press(page, "ArrowLeft", "ArrowLeft")
    expect(bar.get_by_text("Cursor between app and Quick")).to_have_count(1)
    press(page, "Backspace")
    tagged(bar, "Quick", "Cloud")
    expect(bar.get_by_text("Cursor before Quick")).to_have_count(1)
    press(page, "Backspace", "ArrowLeft")  # nothing is there
    tagged(bar, "Quick", "Cloud")
    press(page, "Delete")
    tagged(bar, "Cloud")
    expect(cursor).to_have_count(1)
    press(page, "ArrowRight")
    expect(cursor).to_have_count(0)
    press(page, "ArrowLeft")
    page.keyboard.type("Oh ")  # goes to the text
    expect(cursor).to_have_count(0)
    expect(box).to_have_value("Oh Hi")
    tagged(bar, "Cloud")
    press(page, "ArrowLeft", "ArrowLeft", "ArrowLeft", "Backspace")
    tagged(bar)


def test_the_cursor_stays_among_the_tags_when_words_come_back(w, ui):
    w.cloud.connect("good-key")
    page = ui()
    bar = composer(page)
    page.keyboard.insert_text("Fix the footer in the app project. Run it in the cloud.")
    tagged(bar, "app", "Cloud")
    page.keyboard.press("Home")
    press(page, "ArrowLeft", "Backspace")
    tagged(bar, "Cloud")
    box = bar.get_by_label("Search or describe a task")
    expect(box).to_have_value(re.compile("app project"))
    expect(bar.locator("[data-cursor]")).to_have_count(1)
    press(page, "ArrowRight")
    page.keyboard.type("Now ")
    expect(box).to_have_value(re.compile("^Now Fix the footer"))
    tagged(bar, "Cloud")


def test_a_click_leaves_the_tags(w, ui):
    page, bar = three_tags(w, ui)
    press(page, "ArrowLeft")
    cursor = bar.locator("[data-cursor]")
    expect(cursor).to_have_count(1)
    bar.get_by_label("Search or describe a task").click()
    expect(cursor).to_have_count(0)
    press(page, "Backspace")  # as before, the last one
    tagged(bar, "app", "Quick")


def test_the_cloud_needs_a_key_first(w, ui):
    page = ui()
    composer(page)
    page.keyboard.type("/cloud")
    page.keyboard.press("Enter")
    expect(heading(page, "Set up Cabana")).to_be_visible()


def test_connecting_the_cloud(w, ui):
    page = ui("#setup")
    row = page.get_by_role("group", name="Cloud agents")
    # The page first asks the real tools of this computer, which are slow while it is busy.
    button(row, "Connect: Cloud agents").click(timeout=onboard.CHECK_SECONDS * 1000)
    row.get_by_label("API key").fill("bad-key")
    button(row, "Connect").click()
    expect(row.get_by_role("alert")).to_contain_text("does not accept")
    row.get_by_label("API key").fill("good-key")
    button(row, "Connect").click()
    expect(row.get_by_text("Key added")).to_be_visible()
    assert w.cloud.saved == "good-key" and "good-key" not in page.content()
    button(row, "Cloud key actions").click()
    page.get_by_role("menuitem", name="Replace key").click()
    expect(row.get_by_label("API key")).to_be_focused()
    row.get_by_label("API key").fill("good-key-2")
    button(row, "Connect").click()
    expect(row.get_by_text("Key added")).to_be_visible()
    assert w.cloud.saved == "good-key-2"
    button(row, "Cloud key actions").click()
    page.get_by_role("menuitem", name="Remove key").click()
    confirm = page.get_by_role("dialog", name="Remove API key?")
    expect(button(confirm, "Cancel")).to_be_focused()
    assert w.cloud.saved == "good-key-2"
    button(confirm, "Remove key").click()
    expect(button(row, "Connect: Cloud agents")).to_be_visible()
    assert w.cloud.saved is None


@pytest.mark.parametrize("key", [None, "good-key"])
def test_the_cloud_settings_link_to_the_beta_of_cabana_cloud(w, ui, key):
    w.cloud.saved = key
    page = ui()
    dialog = models_dialog(page)
    link = dialog.get_by_role("link", name="Get early access")
    expect(link).to_have_count(0)  # only under Cloud
    models_tab(dialog, "Cloud").click()
    expect(button(dialog, "Cloud key actions" if key else "Connect: Cloud agents")).to_be_visible()
    expect(link).to_have_attribute("href", "https://cloud.cabana.work/?from=app")
    expect(link).to_have_attribute("target", "_blank")


def test_the_cloud_in_the_settings(w, ui):
    page = ui()
    dialog = models_dialog(page)
    models_tab(dialog, "Cloud").click()
    panel = dialog.get_by_role("region", name="Models", exact=True)
    expect(panel.get_by_text("Add a key to change the models")).to_be_visible()
    expect(panel.get_by_role("link", name="Integrations")).to_be_visible()
    expect(panel.get_by_label("Lead model")).to_have_count(0)
    button(panel, "Connect: Cloud agents").click()
    panel.get_by_label("API key").fill("good-key")
    button(panel, "Connect").click()
    expect(panel.get_by_text("Key added")).to_be_visible()
    actions = button(panel, "Cloud key actions")
    expect(actions).to_be_visible()
    assert w.cloud.saved == "good-key" and "good-key" not in page.content()
    expect(panel.get_by_label("Lead model")).to_have_text("Grok 4.7")
    expect(button(panel, "Save")).to_be_disabled()
    choose(page, panel.get_by_label("Lead effort"), "High")
    search_model(page, panel, "Quick", "composer")
    button(panel, "Save").click()
    expect(page.get_by_text("Saved", exact=True)).to_be_visible()
    expect(button(panel, "Save")).to_be_disabled()
    want = config.CLOUD | {"lead": "grok-4.7@high", "quick": "composer-3"}
    assert w.ops.cfg.now.cloud == want
    actions.click()
    page.get_by_role("menuitem", name="Remove key").click()
    confirm = page.get_by_role("dialog", name="Remove API key?")
    expect(confirm).to_contain_text("generate a new key")
    expect(button(confirm, "Cancel")).to_be_focused()
    button(confirm, "Cancel").click()
    expect(actions).to_be_focused()
    assert w.cloud.saved == "good-key"
    actions.click()
    page.get_by_role("menuitem", name="Remove key").click()
    button(confirm, "Remove key").click()
    expect(button(panel, "Connect: Cloud agents")).to_be_visible()
    expect(panel.get_by_text("composer-3")).to_be_visible()
    assert w.cloud.saved is None


def test_a_push_names_its_repository_and_says_if_more_follows(w, ui):
    t = w.task()
    q = w.request_push(t, repo="app", more=True)
    page = ui()
    main = page.get_by_role("main")
    expect(main.get_by_text("Repository: app", exact=True)).to_be_visible()
    expect(main.get_by_text("More follows after this", exact=True)).to_be_visible()
    w.store.set(
        "item",
        q,
        payload=json.dumps(json.loads(w.store.item(q)["payload"]) | {"repo": None, "more": False}),
    )
    expect(main.get_by_text("Repository:")).to_have_count(0)
    expect(main.get_by_text("More follows after this")).to_have_count(0)


@pytest.mark.parametrize(
    ("command", "label", "says", "value"),
    [("automerge", "Automerge", "Automerge", 1), ("ask", "Ask first", "Asks before every push", 0)],
)
def test_whether_one_task_asks_before_a_push(w, ui, command, label, says, value):
    page = ui()
    bar = composer(page)
    page.keyboard.type(f"/{command}")
    page.keyboard.press("Enter")
    tagged(bar, label)
    page.keyboard.type("Fix the footer @app")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(heading(page, "Fix the footer")).to_be_visible()
    expect(page.get_by_title("Your choice for this task")).to_have_text(says)
    [t] = w.store.tasks()
    assert t["automerge"] == value


@pytest.mark.parametrize(("said", "label"), [("auto merge", "Automerge"), ("ask", "Ask first")])
def test_automerge_in_plain_words(w, ui, said, label):
    page = ui()
    bar = composer(page)
    page.keyboard.insert_text(f"Fix the footer, slash {said}.")
    page.keyboard.press("Enter")
    tagged(bar, label)
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Fix the footer.")


def test_automerge_in_the_settings(w, ui):
    page = ui()
    dialog = models_dialog(page)
    button(dialog, "Workflows").click()
    shared = dialog.get_by_role("group", name="Routine pushes", exact=True)
    own = dialog.get_by_role("group", name="Routine pushes in app", exact=True)
    expect(button(shared, "Ask me")).to_have_attribute("aria-pressed", "true")
    expect(own).to_have_count(0)  # it does as all do
    button(shared, "Automerge").click()
    expect(button(shared, "Automerge")).to_have_attribute("aria-pressed", "true")
    expect(dialog.get_by_text("a revert, and a message the agent has not read")).to_be_visible()
    dialog.get_by_role("combobox", name="Different in one project").click()
    search = page.get_by_label("Search projects").last
    search.fill("WEB")
    expect(page.get_by_role("option")).to_have_text(["website"])
    search.fill("nothing")
    expect(page.get_by_text("No matching projects")).to_be_visible()
    search.fill("app")
    page.get_by_role("option", name="app", exact=True).click()
    expect(button(own, "Ask me")).to_have_attribute("aria-pressed", "true")
    now = w.ops.cfg.now
    assert (now.automerge, now.automerge_for("app")) == (True, False)


def test_your_own_automerge_rules_show(w, ui):
    (w.ops.cfg.home / "automerge.md").write_text("---\nvisual: merge\n---\nAsk about billing.")
    t = w.task(automerge=True)
    w.request_push(t, ruling={"says": "ask", "why": "It mentions billing."})
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text("Reason for review")).to_be_visible()
    expect(main.get_by_text("It mentions billing.")).to_be_visible()
    expect(button(main, "Merge into main")).to_be_visible()
    dialog = models_dialog(page)
    button(dialog, "Workflows").click()
    button(dialog.get_by_role("group", name="Routine pushes"), "Automerge").click()
    expect(dialog.get_by_text("Your own rules can change that.")).to_be_visible()
    expect(dialog.get_by_text("a picture or mockup")).to_have_count(0)


def test_a_push_approved_by_itself_says_so(w, ui):
    t = w.task()
    w.request_push(t, automatic=True)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text("Pushing", exact=True).first).to_be_visible()
    expect(button(main, "Merge into main")).to_have_count(0)
    w.ops.approve_routine()
    main.get_by_role("button", name="Decisions 1").click()
    expect(main.get_by_text("Approved automatically").first).to_be_visible()


def test_a_wide_table_scrolls_and_opens_larger(w, ui):
    said = "Worktrees, schedules and approval by phone"
    head = (
        "| Platform | Stars | Similar | Selling point | Missing | Unique |\n" + "| --- " * 6 + "|\n"
    )
    wide = head + f"| Orchestrator | 16,401 | {said} | {said} | {said} | {said} |\n" * 40
    t = w.task("Compare the platforms. " * 20, "Platform comparison")
    w.ops.done_step(t, f"{wide}\n\n| A | B |\n| --- | --- |\n| one | two |")
    page = ui(f"#task/{t}")
    main = page.locator("section[id^=item]")  # the summary below it says the same
    expect(heading(page, "Platform comparison")).to_be_visible()
    expect(main.get_by_role("button", name="Open larger")).to_have_count(1)  # not the small one
    table = main.locator(".md .table-box > div").first
    assert table.evaluate("e => e.scrollWidth > e.clientWidth")
    one_line = "e => e.getBoundingClientRect().height < 40"
    assert table.get_by_role("columnheader", name="Platform").evaluate(one_line)
    main.get_by_role("button", name="Open larger").click()
    dialog = page.get_by_role("dialog")
    assert dialog.bounding_box()["width"] > table.bounding_box()["width"]
    dialog.get_by_text("Orchestrator").last.scroll_into_view_if_needed()
    expect(dialog.get_by_role("columnheader", name="Platform")).to_be_in_viewport()
    button(dialog, "Close").click()
    expect(dialog).to_have_count(0)


def test_a_finished_card_from_before_shows_the_short_name(w, ui):
    t = w.task("All that I typed", "Short name")
    w.store.add_item(t, "finished", "Finished: All that I typed", "Done.")
    expect(heading(ui(f"#task/{t}"), "Short name")).to_be_visible()
