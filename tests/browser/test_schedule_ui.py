"""A task that starts by itself at a set time, in a real browser."""

from datetime import datetime, timedelta

from playwright.sync_api import expect
from test_ui import button, composer, dictate, tagged, ui, w  # noqa: F401

from cabana import after, schedule


def tomorrow(hour):
    at = datetime.now() + timedelta(days=1)
    return at.replace(hour=hour, minute=0, second=0, microsecond=0).astimezone()


def starts(w, t):  # noqa: F811
    row = w.store.task(t)
    return row["starts_at"] and datetime.fromisoformat(row["starts_at"]), row["repeats"]


def test_set_it_in_the_bar(w, ui):  # noqa: F811
    page = ui()
    bar = composer(page)
    page.keyboard.type("Add logout @app /at tomorrow 2pm")
    rows = page.get_by_role("listbox", name="Start at").get_by_role("option")
    expect(rows).to_have_count(1)
    page.keyboard.press("Enter")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Add logout @app")
    page.keyboard.type(" ")
    page.keyboard.press("Enter")
    button(bar, f"Start {schedule.time_text(tomorrow(14).isoformat())}").last.click()
    expect(
        page.get_by_role("main")
        .get_by_text(f"Starts {schedule.time_text(tomorrow(14).isoformat())}")
        .first
    ).to_be_visible()
    [t] = w.store.tasks()
    assert (t["title"], t["project"]) == ("Add logout", "app")
    assert starts(w, t["id"]) == (tomorrow(14), None) and not w.runner.started


def test_pick_a_time_from_the_list(w, ui):  # noqa: F811
    page = ui()
    bar = composer(page)
    page.keyboard.type("Add logout /at")
    page.keyboard.press("Enter")
    rows = page.get_by_role("listbox", name="Start at").get_by_role("option")
    rows.filter(has_text="every weekday").click()
    expect(bar.get_by_text("every weekday")).to_be_visible()
    page.keyboard.type(" /save")  # one or the other
    page.keyboard.press("Enter")
    tagged(bar, "Save for later")


def test_a_time_it_cannot_read_never_starts_it(w, ui):  # noqa: F811
    page = ui()
    bar = composer(page)
    page.keyboard.type("/at some point, add logout")
    page.keyboard.press("Enter")
    expect(bar.get_by_role("status")).to_contain_text("Write a time")
    assert not w.store.tasks()


def test_say_it(w, ui):  # noqa: F811
    page = ui()
    bar = composer(page)
    dictate(page, "In app, add logout. Start it tomorrow at 9 a.m.")
    tagged(bar, "app", f"Start {schedule.time_text(tomorrow(9).isoformat())}")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("add logout.")


def test_change_and_end_it_on_the_page(w, ui):  # noqa: F811
    t = w.task("Add logout", "Logout", start=False)
    page = ui(f"#task/{t}")
    menu = page.get_by_role("combobox", name="Schedule")
    menu.click()
    expect(page.get_by_text("Start after", exact=True)).to_have_count(0)
    page.get_by_role("option", name="Start at a set time").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_role("radio", name="Do not start by itself")).to_have_count(0)
    dialog.get_by_role("radio", name="Every day").click()
    button(dialog, "Save").click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_role("main").get_by_text("every day")).to_be_visible()
    expect(button(page, "Start now")).to_be_visible()
    assert starts(w, t) == (tomorrow(9), "daily 09:00")
    menu.click()
    page.get_by_role("option", name="Change time").click()
    dialog.get_by_role("radio", name="Do not start by itself").click()
    button(dialog, "Save").click()
    expect(menu).to_have_text("Schedule")
    assert starts(w, t) == (None, None)


def test_switch_and_clear_the_schedule(w, ui):  # noqa: F811
    first = w.task("Add login", "Login")
    t = w.task("Add logout", "Logout", start=False)
    with w.store.tx():
        after.choose(w.ops, t, first)
    page = ui(f"#task/{t}")
    menu = page.get_by_role("combobox", name="Schedule")
    menu.click()
    page.get_by_role("option", name="Start at a set time").click()
    dialog = page.get_by_role("dialog")
    button(dialog, "Cancel").click()
    expect(menu).to_have_text(f"Starts after T{first}")
    menu.click()
    page.get_by_role("option", name="Start at a set time").click()
    button(dialog, "Save").click()
    expect(menu).to_contain_text("9:00 AM")
    assert w.store.task(t)["starts_after"] is None
    menu.click()
    page.get_by_role("option", name="Login").click()
    expect(menu).to_have_text(f"Starts after T{first}")
    assert starts(w, t) == (None, None)
    menu.click()
    page.get_by_role("option", name="No schedule").click()
    expect(menu).to_have_text("Schedule")
    assert w.store.task(t)["starts_after"] is None
    assert not w.store.session(t)


def test_a_missed_one_waits_in_the_queue(w, ui, monkeypatch):  # noqa: F811
    t = w.task("Add logout", "Logout", start=False)
    with w.store.tx():
        schedule.choose(w.ops, t, tomorrow(9).isoformat())
    monkeypatch.setattr(schedule, "clock", lambda: tomorrow(12))
    after.start_ready(w.ops, w.sup.starting)
    page = ui("#queue")
    card = page.get_by_text("It missed its start. Start it now?")
    expect(card).to_be_visible()
    assert not w.runner.started
    button(page, "Start").click()
    expect(card).to_have_count(0)
    assert w.store.session(t)
