"""Several questions on one card: one at a time, and one button that sends all answers."""

import re

import pytest
from playwright.sync_api import expect
from test_ui import button, card, heading, opened, option, press, ui, w  # noqa: F401

from cabana import questions

TITLES = ("Is it kept?", "Is it shared?", "Is it shown?")


@pytest.fixture
def asked(w):  # noqa: F811
    task = w.task()
    return w.ask_several(task, *({"title": t} for t in TITLES)), task


def at(page, n):
    """The card shows question number `n`, and only that."""
    expect(page.get_by_text(f"{n} of 3", exact=True)).to_be_visible()
    for k, title in enumerate(TITLES, 1):
        expect(heading(page, title)).to_have_count(int(k == n))


def test_one_question_at_a_time_and_one_submit(w, ui, asked):  # noqa: F811
    q, _ = asked
    page = ui()
    opened(page, "How should sessions work?")
    at(page, 1)
    expect(page.get_by_role("radio")).to_have_count(2)
    expect(option(page, "Yes")).not_to_be_checked()  # you answer each yourself
    submit = button(page, "Submit 3 answers")
    expect(submit).to_be_disabled()
    expect(button(page, "Previous question")).to_have_attribute("aria-disabled", "true")
    button(page, "Use the recommended answer").click()
    at(page, 2)
    option(page, "No").click()
    at(page, 2)  # you may add a note
    page.get_by_label("Your message").fill("only the owner")
    button(page, "Next question").click()
    at(page, 3)
    expect(page.get_by_label("Your message")).to_have_value("")
    expect(submit).to_be_disabled()
    assert w.store.item(q)["state"] == "open" and not w.store.pending()
    page.get_by_label("Your message").fill("Only on the web")
    expect(submit).to_be_enabled()
    button(page, "Previous question").click()
    button(page, "Previous question").click()
    at(page, 1)
    expect(option(page, "Yes")).to_be_checked()
    option(page, "No").click()  # changed your mind
    submit.click()
    expect(page.get_by_text("Answers saved")).to_be_visible()
    [sent] = w.store.pending()
    said = (
        "1. Is it kept?\nb. No: About b\n\n2. Is it shared?\nb. No: About b\n\nonly the owner\n\n"
    )
    assert said + "3. Is it shown?\nOnly on the web" in sent["body"]


def test_recommended_goes_to_what_is_left(w, ui, asked):  # noqa: F811
    page = ui()
    button(page, "Next question").click()
    button(page, "Next question").click()
    button(page, "Use the recommended answer").click()
    at(page, 1)
    button(page, "2 left to answer").click()
    at(page, 2)
    button(page, "Use the recommended answer").click()
    at(page, 1)
    button(page, "Use the recommended answer").click()
    expect(button(page, "Submit 3 answers")).to_be_focused()


@pytest.mark.parametrize("where", ["queue", "task"])
def test_arrow_keys_move_between_questions(w, ui, asked, where):  # noqa: F811
    q, task = asked
    page = ui(f"#task/{task}" if where == "task" else "")
    at(page, 1)
    press(page, "ArrowRight")
    at(page, 2)
    press(page, "ArrowRight")
    at(page, 3)
    press(page, "ArrowLeft")
    at(page, 2)
    option(page, "Yes").focus()
    press(page, "ArrowRight")
    at(page, 3)
    button(page, "Previous question").click()
    at(page, 2)
    press(page, "ArrowLeft")
    at(page, 1)
    press(page, "ArrowRight")  # the button before is at its end now, but the keys still work
    at(page, 2)
    page.get_by_label("Your message").click()
    press(page, "ArrowRight")  # nothing typed
    at(page, 3)
    page.get_by_label("Your message").fill("ab")
    press(page, "ArrowLeft", "ArrowLeft", "ArrowRight")  # these move the cursor
    at(page, 3)
    assert w.store.item(q)["state"] == "open"


def test_only_the_keyboard(w, ui, asked):  # noqa: F811
    q, _ = asked
    page = ui()
    press(page, "b", "Enter")
    at(page, 2)
    press(page, "a", "Enter")
    at(page, 3)
    press(page, "b")
    expect(option(page, "No")).to_be_checked()
    press(page, "Enter")
    expect(button(page, "Submit 3 answers")).to_be_focused()
    assert w.store.item(q)["state"] == "open"
    press(page, "Enter")
    expect(heading(page, "Nothing needs you!")).to_be_visible()
    assert [a["option"] for a in questions.answers(w.store.item(q))] == ["b", "a", "b"]


def test_a_follow_up_stays_with_its_question(w, ui, asked):  # noqa: F811
    q, _ = asked
    page = ui()
    button(page, "Next question").click()
    page.get_by_label("Your message").fill("With whom?")
    button(page, "Ask").click()
    expect(page.get_by_text("With whom?")).to_be_visible()
    w.sup.tick()
    w.ops.reply(q, "With friends.", question=2)
    expect(page.get_by_text("With friends.")).to_be_visible()
    button(page, "Next question").click()
    at(page, 3)
    expect(page.get_by_text("With friends.")).to_have_count(0)


def test_undo_keeps_what_you_answered(w, ui, asked):  # noqa: F811
    page = ui()
    for _ in TITLES:
        button(page, "Use the recommended answer").click()
    button(page, "Submit 3 answers").click()
    page.get_by_role("listitem").get_by_role("button", name="Undo").click()
    opened(page, "How should sessions work?")
    expect(option(page, "Yes")).to_be_checked()
    expect(button(page, "Submit 3 answers")).to_be_enabled()


def test_read_and_change_answers_later(w, ui, asked):  # noqa: F811
    q, task = asked
    w.ops.answer(q, "1a\n2 Only friends\n3a\nbut small")
    w.sup.tick()
    w.ask(task)
    page = ui(f"#task/{task}")
    main = page.get_by_role("main")
    main.get_by_role("button", name="Decisions").click()
    past = main.get_by_role("button", name="How should sessions work?")
    expect(past).to_contain_text("Yes · Only friends · Yes: but small")
    past.click()
    expect(main.get_by_role("listitem").and_(main.locator("[aria-current=true]"))).to_contain_text(
        "Yes"
    )
    button(main, "Change decision").click()
    confirm = button(main, "Change answers")
    expect(confirm).to_be_disabled()
    main.locator("[data-past]").get_by_role("radio", name="b No").click()
    button(main, "Next question").click()
    expect(main.locator("[data-past]").get_by_text("Only friends")).to_be_visible()
    confirm.click()
    expect(page.get_by_text("Decision changed")).to_be_visible()
    new = w.store.answered(task)[-1]
    assert re.search(
        r"kept\?\nb\. No.*Only friends.*a\. Yes: About a\n\nbut small", new["answer"], re.DOTALL
    )


def test_a_phone_shows_all_of_it(w, ui, asked, page):  # noqa: F811
    page.set_viewport_size({"width": 320, "height": 700})
    ui()
    at(page, 1)
    assert page.evaluate("document.querySelector('#main').scrollWidth <= innerWidth")
    expect(card(page, "How should sessions work?")).to_be_visible()
