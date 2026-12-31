"""Undo and Change decision, in a real browser."""

import pytest
from playwright.sync_api import expect
from test_ui import button, card, opened, option, ui, w  # noqa: F401

from cabana import prompts


def toast(page):
    """The message on screen, without one that is leaving."""
    return page.locator("[data-sonner-toast][data-removed=false]")


def passed(w, answer="a", title="Which store?"):  # noqa: F811
    """A task whose agent has asked something else since you answered the first question."""
    t = w.task()
    q = w.ask(t, title)
    w.ops.answer(q, answer)
    w.ask(t, "Which cache?", ("Memory", "Disk"))
    return t, q


def decision(page, title):
    """Opens the decisions of a task that is not over, and one card in them."""
    page.get_by_role("button", name="Decisions").click()
    button_of = page.get_by_role("button", name=title)
    button_of.click()
    return button_of


def choices(page):
    """The options of the answer you are changing, not those of the card that waits."""
    return page.get_by_role("radiogroup").filter(has_text="Postgres")


def undo(page):
    """The page's own buttons, not the one in the toast."""
    return page.get_by_role("main").get_by_role("button", name="Undo", exact=True)


def test_undo_in_the_toast_opens_the_card_again(w, ui):  # noqa: F811
    t = w.task()
    q = w.ask(t)
    w.ask(w.task("Other", "Other"), "Another question?")
    page = ui()
    button(page, "Go with SQLite").first.click()
    expect(card(page, "Which store?")).to_have_count(0)
    expect(toast(page)).to_contain_text("Answer saved")
    toast(page).get_by_role("button", name="Undo").click()
    expect(toast(page).get_by_text("The card is open again")).to_be_visible()
    opened(page, "Which store?")
    assert w.store.item(q)["state"] == "open"


@pytest.mark.parametrize("leaves", ["pressed", "expired"])
def test_a_message_stays_when_the_one_before_it_is_leaving(w, ui, page, leaves):  # noqa: F811
    w.ask(w.task())
    w.ask(w.task("Other", "Other"), "Another question?")
    page.clock.install()
    page = ui()
    button(page, "Go with SQLite").first.click()
    expect(toast(page)).to_contain_text("Answer saved")
    page.clock.pause_at(page.evaluate("Date.now() / 1000 + 1"))
    if leaves == "pressed":
        toast(page).get_by_role("button", name="Undo").click()
        opened(page, "Which store?")
        text = "The card is open again"
    else:
        for _ in range(200):  # it shows for 8 seconds, then takes 0.2 to leave
            if not toast(page).count():
                break
            page.clock.run_for(50)
        expect(page.locator("[data-sonner-toast][data-removed=true]")).to_have_count(1)
        button(page, "Go with SQLite").click()
        expect(card(page, "Another question?")).to_have_count(0)
        text = "Answer saved"
    page.clock.run_for(50)
    expect(toast(page).get_by_text(text)).to_be_visible()
    page.clock.run_for(400)
    expect(page.locator("[data-sonner-toast]")).to_have_count(1)
    expect(toast(page).get_by_text(text)).to_be_visible()


def test_requested_changes_and_an_approval_can_be_undone_too(w, ui):  # noqa: F811
    t = w.task()
    push = w.request_push(t)
    page = ui()
    page.get_by_label("Your message").fill("Add tests")
    button(page, "Request changes").click()
    expect(toast(page)).to_contain_text("Changes requested")
    toast(page).get_by_role("button", name="Undo").click()
    opened(page, "feat: add login")
    assert w.store.item(push)["state"] == "open"

    page.get_by_label("Your message").fill("")
    button(page, "Approve and merge").click()
    expect(toast(page)).to_contain_text("Pushed, merges when checks pass")
    expect(toast(page).get_by_role("button", name="Undo")).to_be_visible()


def test_undo_from_the_task_page(w, ui):  # noqa: F811
    t = w.task()
    q = w.ask(t)
    w.ops.answer(q, "a")
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    expect(main.get_by_text("SQLite", exact=True)).to_be_visible()
    undo(page).click()
    expect(option(page, "SQLite")).to_be_visible()
    expect(undo(page)).to_have_count(0)
    assert w.store.item(q)["state"] == "open"

    button(page, "Go with SQLite").click()
    expect(undo(page)).to_be_visible()
    w.ask(t, "Which cache?", ("Memory", "Disk"))
    expect(option(page, "Memory")).to_be_visible()
    expect(undo(page)).to_have_count(0)


def test_undo_from_the_decisions_of_a_task(w, ui):  # noqa: F811
    t = w.task()
    q = w.ask(t)
    w.ops.answer(q, "a")
    page = ui(f"#task/{t}")
    decision(page, "Which store?")
    expect(undo(page)).to_have_count(2)  # also above the message box
    expect(button(page, "Change decision")).to_have_count(0)
    undo(page).last.click()
    expect(button(page, "Go with SQLite")).to_be_visible()


def test_change_decision_with_the_mouse_and_the_keys(w, ui):  # noqa: F811
    t, q = passed(w)
    page = ui(f"#task/{t}")
    expect(undo(page)).to_have_count(0)
    decision(page, "Which store?")
    button(page, "Change decision").click()
    past = choices(page)
    first, second = (past.get_by_role("radio", name=x) for x in ("SQLite", "Postgres"))
    expect(first).to_be_focused()
    expect(first).to_have_attribute("aria-checked", "true")
    expect(first).to_contain_text("Your choice until now")
    expect(first).not_to_contain_text("Recommended")
    expect(button(page, "Change to SQLite")).to_be_disabled()

    second.click()
    expect(second).to_have_attribute("aria-checked", "true")
    expect(button(page, "Change to Postgres")).to_be_enabled()
    button(page, "Keep it").click()
    expect(button(page, "Change decision")).to_be_focused()
    expect(button(page, "Keep it")).to_have_count(0)
    expect(page.get_by_text("Your choice until now")).to_have_count(0)

    button(page, "Change decision").click()
    page.keyboard.press("ArrowDown")
    expect(second).to_be_focused()
    page.keyboard.press("Enter")  # picks, and goes to the button
    expect(button(page, "Change to Postgres")).to_be_focused()
    button(page, "Keep it").click()

    button(page, "Change decision").click()
    page.keyboard.press("Enter")  # nothing to send yet
    page.keyboard.press("b")
    expect(second).to_have_attribute("aria-checked", "true")
    expect(second).to_be_focused()
    # The card that waits above has the same letters, and keeps its own pick.
    expect(page.get_by_role("radio", name="Disk")).to_have_attribute("aria-checked", "false")
    assert len(w.store.answered(t)) == 1

    page.keyboard.press("Enter")
    expect(toast(page)).to_contain_text("Decision changed")
    new = w.store.answered(t)[-1]["id"]
    expect(page.get_by_text(f"Changed in Q{new}")).to_be_visible()
    expect(page.get_by_text(f"Changes Q{q}")).to_be_visible()
    expect(button(page, "Keep it")).to_have_count(0)
    expect(button(page, "Change decision")).to_have_count(0)
    assert w.store.item(new)["answer"].startswith("b. Postgres")


def test_your_own_answer_can_be_changed_to_an_option(w, ui):  # noqa: F811
    t, q = passed(w, "Use plain files")
    page = ui(f"#task/{t}")
    decision(page, "Which store?")
    button(page, "Change decision").click()
    past = choices(page)
    expect(past.get_by_text("Your choice until now")).to_have_count(0)
    expect(past.get_by_role("radio", checked=True)).to_have_count(0)
    expect(button(page, "Change")).to_be_disabled()
    past.get_by_role("radio", name="Postgres").click()
    button(page, "Change to Postgres").click()
    expect(page.get_by_text(f"Changes Q{q}")).to_be_visible()


def test_a_question_on_an_answered_card_can_still_be_taken_back(w, ui):  # noqa: F811
    t = w.task()
    q = w.ask(t)
    w.ops.followup(q, "Why not files?")
    w.ops.answer(q, "a")
    page = ui(f"#task/{t}")
    decision(page, "Which store?")
    button(page, "Unsend").click()
    box = page.get_by_label("Message the agent")
    expect(box).to_have_value("Why not files?")
    expect(box).to_be_focused()


def test_a_stopped_merge_says_so_and_asks_what_to_change(w, ui):  # noqa: F811
    w.request_push(w.task(), undone=True)
    page = ui()
    expect(page.get_by_text("Merge stopped")).to_be_visible()
    box = page.get_by_label("Your message")
    expect(box).to_have_attribute("placeholder", "What should change?")
    expect(button(page, "Approve and merge")).to_be_visible()


def test_a_refused_undo_shows_why(w, ui):  # noqa: F811
    t = w.task()
    w.ask(t)
    page = ui()
    button(page, "Go with SQLite").click()
    expect(toast(page)).to_contain_text("Answer saved")
    w.ask(t, "Which cache?")  # the agent moved on before you pressed it
    toast(page).get_by_role("button", name="Undo").click()
    expect(toast(page).get_by_text("The agent has moved on. Use Change decision.")).to_be_visible()


@pytest.mark.parametrize("width", [620, 360])
def test_the_row_and_the_buttons_fit_a_narrow_window(w, ui, page, width):  # noqa: F811
    page.set_viewport_size({"width": width, "height": 800})
    title = "Where should the sessions of signed-in people be stored?"
    label = "A signed cookie with nothing kept"
    t = w.task()
    q = w.ask(t, title, (label, "Postgres"))
    w.ops.answer(q, "a")
    page = ui(f"#task/{t}")

    def fits(*shown):
        for locator in shown:
            expect(locator).to_be_visible()
            at = locator.bounding_box()
            assert at["x"] >= 0 and at["x"] + at["width"] <= width
        assert page.evaluate("main.scrollWidth <= main.clientWidth")

    fits(undo(page))
    w.ask(t, "Which cache?", ("Memory", "Disk"))
    expect(undo(page)).to_have_count(0)
    decision(page, title)
    button(page, "Change decision").click()
    choices(page).get_by_role("radio", name="Postgres").click()
    fits(button(page, "Keep it"), button(page, "Change to Postgres"))


def test_a_note_below_an_option_keeps_both(w, ui):  # noqa: F811
    t = w.task()
    q = w.ask(t, "Which store?")
    w.ops.answer(q, prompts.option_text(w.store.item(q), "a") + "\n\nOnly for now")
    w.ask(t, "Which cache?", ("Memory", "Disk"))
    page = ui(f"#task/{t}")
    decision(page, "Which store?")
    main = page.get_by_role("main")
    expect(main.get_by_text("SQLite: Only for now")).to_be_visible()
    expect(main.get_by_text("Only for now", exact=True)).to_be_visible()
    button(page, "Change decision").click()
    expect(main.get_by_text("Your choice until now")).to_be_visible()
