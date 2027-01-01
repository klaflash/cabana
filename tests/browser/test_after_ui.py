"""A task that starts by itself after another one, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, ui, w  # noqa: F401

from cabana import after, cloud


def test_wait_for_another_task(w, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cloud, "fetch", lambda *args: None)  # the fake project has no server
    first = w.task("Add login", "Login")
    done = w.completed("Old work")
    t = w.task("Add logout", "Logout", start=False)
    page = ui(f"#task/{t}")
    menu = page.get_by_role("combobox", name="Start after")
    expect(menu).to_have_text("Start after")
    menu.click()
    expect(page.get_by_role("option")).to_have_count(2)
    expect(page.get_by_role("option", name=f"T{done}")).to_have_count(0)
    page.get_by_role("option", name="Login").click()
    expect(menu).to_have_text(f"After T{first}")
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
