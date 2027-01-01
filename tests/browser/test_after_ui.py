"""A task that starts by itself after another one, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, composer, dictate, tagged, ui, w  # noqa: F401

from cabana import after, cloud


def test_wait_for_another_task(w, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cloud, "fetch", lambda *args: None)  # the fake project has no server
    first = w.task("Add login", "Login")
    done = w.completed("Old work")
    t = w.task("Add logout", "Logout", start=False)
    page = ui(f"#task/{t}")
    menu = page.get_by_role("combobox", name="Schedule")
    expect(menu).to_have_text("Schedule")
    menu.click()
    expect(page.get_by_role("option")).to_have_count(3)
    expect(page.get_by_role("option", name=f"T{done}")).to_have_count(0)
    page.get_by_role("option", name="Login").click()
    expect(menu).to_have_text(f"Starts after T{first}")
    expect(page.get_by_role("main").get_by_text(f"Starts after T{first}")).to_be_visible()
    expect(button(page, "Start now")).to_be_visible()
    w.ops.done(first)
    after.start_ready(w.ops, w.sup.starting)
    expect(menu).to_have_count(0)
    expect(button(page, "Start now")).to_have_count(0)
    assert w.store.session(t)


def test_start_it_from_the_queue_after_all(w, ui):  # noqa: F811
    first = w.task("Add login", "Login")
    t = w.task("Add logout", "Logout", start=False)
    with w.store.tx():
        after.choose(w.ops, t, first)
    w.ops.cancel(first)
    after.start_ready(w.ops, w.sup.starting)
    page = ui("#queue")
    expect(page.get_by_text(f"Start this without T{first}?")).to_be_visible()
    expect(page.get_by_role("main").get_by_text("Did not start", exact=True)).to_be_visible()
    button(page, "Start").click()
    expect(page.get_by_text(f"Start this without T{first}?")).to_have_count(0)
    assert w.store.session(t)


def created(w, t):  # noqa: F811
    row = w.store.task(t)
    return row["title"], row["project"], row["starts_after"]


def test_set_it_in_the_bar_in_one_go(w, ui):  # noqa: F811
    first = w.task("Add login", "Login")
    page = ui()
    bar = composer(page)
    page.keyboard.type(f"/after T{first} Add logout @app")
    page.keyboard.press("Enter")
    tagged(bar, f"After T{first}, Login", "app")
    button(bar, f"Start after T{first}").click()
    expect(page.get_by_role("main").get_by_text(f"Starts after T{first}").first).to_be_visible()
    assert created(w, first + 1) == ("Add logout", "app", first)
    assert len(w.runner.started) == 1


def test_find_the_task_by_its_name(w, ui):  # noqa: F811
    w.completed("Login page")
    first = w.task("Add login", "Login", project="website")  # in another project
    w.task("Fix the footer", "Footer", start=False)
    page = ui()
    bar = composer(page)
    page.keyboard.type("Add logout /after")
    page.keyboard.press("Enter")
    rows = page.get_by_role("listbox", name="Start after").get_by_role("option")
    expect(rows).to_have_count(2)  # no finished ones
    page.keyboard.type("log")
    expect(rows).to_have_count(1)
    page.keyboard.press("Enter")
    tagged(bar, f"After T{first}, Login")
    expect(bar.get_by_label("Search or describe a task")).to_have_value("Add logout")
    page.keyboard.type(" /save")  # one or the other
    page.keyboard.press("Enter")
    tagged(bar, "Save for later")


def test_a_wrong_number_never_starts_it(w, ui):  # noqa: F811
    done = w.completed("Login page")
    w.task("Fix the footer", "Footer", start=False)
    page = ui()
    bar = composer(page)
    page.keyboard.type(f"/after T{done} Add logout, in the menu @app")
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    expect(bar.get_by_role("status")).to_contain_text("Pick an unfinished task")
    expect(button(bar, "Start task")).to_be_disabled()
    assert len(w.store.tasks()) == 1 and not w.runner.started


def test_say_it(w, ui):  # noqa: F811
    first = w.task("Add login", "Login")
    page = ui()
    bar = composer(page)
    dictate(page, f"In app, add logout. Start it after T{first}.")
    tagged(bar, "app", f"After T{first}, Login")
