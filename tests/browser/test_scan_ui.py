"""What the light scan of a saved task found, in a real browser."""

from playwright.sync_api import expect
from test_ui import button, ui, w  # noqa: F401


def test_the_lists_and_the_tag(w, ui):  # noqa: F811
    t = w.task("Add a streak", "Streak", start=False, body="Weeks, not days.")
    quote = {"text": "It counts weeks.", "quote": "Weeks, not days.", "from": "Your text"}
    w.scanned(t, open=["What breaks it?", "Where is it?"], decided=[quote], waits=["The cards"])
    page = ui(f"#task/{t}")
    expect(page.get_by_role("link", name="Streak, not started, 2 questions")).to_be_visible()
    main = page.get_by_role("main")
    expect(main.get_by_role("region", name="Open questions").get_by_role("listitem")).to_have_count(
        2
    )
    expect(main.get_by_role("region", name="Decided")).to_contain_text(
        "“Weeks, not days.” Your text"
    )
    expect(main.get_by_role("region", name="Waits for")).to_contain_text("The cards")
    expect(button(page, "Edit")).to_be_visible()
    button(page, "Answer questions").click()
    expect(button(page, "Answer questions")).to_have_count(0)
    assert w.store.task(t)["settling"] == 1


def test_ready_and_not_scanned(w, ui):  # noqa: F811
    t = w.scanned(w.task("Add a streak", "Streak", start=False))
    other = w.task("Add login", "Login", start=False)
    page = ui(f"#task/{t}")
    expect(page.get_by_role("link", name="Streak, not started, ready")).to_be_visible()
    expect(page.get_by_text("No open questions found.")).to_be_visible()
    expect(button(page, "Answer questions")).to_have_count(0)
    page.goto(f"{w.url}/#task/{other}")
    expect(page.get_by_text("Not scanned yet.")).to_be_visible()
    expect(page.get_by_role("link", name="Login, not started", exact=True)).to_be_visible()


def test_edit_while_its_questions_are_asked(w, ui):  # noqa: F811
    t = w.scanned(w.task("Add a streak", "Streak", start=False), open=["What breaks it?"])
    w.ops.start(t, settle=True)
    w.ask(t, "What breaks a streak?")
    page = ui(f"#task/{t}")
    button(page, "Original brief").click()
    button(page, "Edit").click()
    page.get_by_label("Task description").fill("Add a daily streak")
    button(page, "Save").click()
    expect(page.get_by_text("What breaks a streak?")).to_have_count(0)
    assert w.store.task(t)["title"] == "Add a daily streak"
