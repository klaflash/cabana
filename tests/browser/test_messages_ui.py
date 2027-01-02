"""Queued messages and Stop, in a real browser."""

import re
import time

import pytest
from playwright.sync_api import expect
from test_ui import button, ui, w  # noqa: F401

from cabana.runner.base import SessionStatus


def busy(w):  # noqa: F811
    t = w.task()
    w.working(t)
    return t


def queue(page, text):
    box = page.get_by_label("Message the agent")
    box.fill(text)
    button(page, "Queue").click()
    expect(box).to_have_value("")


def arrow(page):
    return button(page, "Message actions")


def sent(w):  # noqa: F811
    """What the agent got. The page can change before the message is delivered, so this waits."""
    end = time.monotonic() + 10
    while not w.runner.sent and time.monotonic() < end:
        time.sleep(0.02)
    return [text for _, text in w.runner.sent]


def test_queue_waits_and_its_menu_sends_at_once(w, ui):  # noqa: F811
    t = busy(w)
    page = ui(f"#task/{t}")
    box = page.get_by_label("Message the agent")
    expect(button(page, "Queue")).to_be_disabled()
    expect(arrow(page)).to_be_disabled()
    expect(button(page, "Send")).to_have_count(0)
    queue(page, "Use tabs")
    expect(page.get_by_text("Sends when the agent is free")).to_be_visible()

    box.fill("Use spaces")
    arrow(page).click()
    expect(button(page, "Send immediately")).to_have_count(2)  # also under the first message
    arrow(page).click()
    expect(button(page, "Send immediately")).to_have_count(1)  # the menu closed
    arrow(page).click()
    page.keyboard.press("Escape")
    expect(box).to_be_focused()
    expect(button(page, "Send immediately")).to_have_count(1)
    assert not w.runner.interrupted

    arrow(page).click()
    page.locator("#message-actions").get_by_role("button", name="Send immediately").click()
    expect(box).to_have_value("")
    expect(page.get_by_text("Use tabs")).to_have_count(0)
    assert w.runner.interrupted
    assert "Use tabs" in sent(w)[0] and "Use spaces" in sent(w)[0]


def test_an_idle_agent_gets_a_plain_send(w, ui):  # noqa: F811
    t = w.task()
    w.store.end_turn(t)
    w.runner.sessions["s1"] = SessionStatus.IDLE
    w.sup.tick()
    page = ui(f"#task/{t}")
    expect(button(page, "Send")).to_be_visible()
    expect(button(page, "Queue")).to_have_count(0)
    expect(arrow(page)).to_have_count(0)
    expect(button(page, "Stop")).to_have_count(0)


@pytest.mark.parametrize("width", [1100, 390])
def test_the_menu_is_below_the_button_and_never_cut_off(w, ui, page, width):  # noqa: F811
    page.set_viewport_size({"width": width, "height": 600})
    t = busy(w)
    page = ui(f"#task/{t}")
    box = page.get_by_label("Message the agent")
    box.fill("One\nTwo\nThree")
    # The button sits at the very bottom of the window.
    button(page, "Queue").evaluate("e => e.scrollIntoView({block: 'end'})")
    arrow(page).click()
    menu = page.locator("#message-actions")
    expect(menu).to_be_in_viewport(ratio=1)
    at, main, text = (x.bounding_box() for x in (menu, button(page, "Queue"), box))
    assert at["y"] >= main["y"] + main["height"]
    assert at["y"] >= text["y"] + text["height"]
    assert at["x"] >= 0 and at["x"] + at["width"] <= width


def test_unsend_puts_the_message_after_your_draft(w, ui):  # noqa: F811
    t = busy(w)
    page = ui(f"#task/{t}")
    queue(page, "Use tabs")
    box = page.get_by_label("Message the agent")
    box.fill("And this")
    button(page, "Unsend").click()
    expect(box).to_have_value("And this\n\nUse tabs")
    expect(box).to_be_focused()
    expect(page.get_by_text("Sends when the agent is free")).to_have_count(0)
    assert not w.store.pending(t)


def test_a_too_late_unsend_offers_to_stop_the_agent(w, ui):  # noqa: F811
    t = busy(w)
    w.ops.note(t, "Use tabs")
    w.store.db.execute("UPDATE message SET tried_at = 'x', error = 'the runner is down'")
    page = ui(f"#task/{t}")
    expect(page.get_by_role("main").get_by_text("Not delivered, retrying")).to_have_count(2)
    button(page, "Unsend").click()
    expect(page.get_by_text("It may already have reached the agent.")).to_be_visible()
    page.locator("[data-sonner-toast]").get_by_role("button", name="Stop").click()
    expect(page.get_by_text("Waits for your next message")).to_be_visible()
    button(page, "Unsend").click()
    expect(page.get_by_label("Message the agent")).to_have_value("Use tabs")


def test_stop(w, ui):  # noqa: F811
    t = busy(w)
    w.ops.note(t, "Use tabs")
    page = ui(f"#task/{t}")
    button(page, "Stop").click()
    main = page.get_by_role("main")
    expect(main.get_by_text("Stopped", exact=True).first).to_be_visible()
    expect(main.get_by_text("Waits for your next message")).to_be_visible()
    expect(button(page, "Stop")).to_have_count(0)
    expect(button(page, "Resume chat")).to_be_visible()
    expect(button(page, "Send")).to_be_visible()
    assert w.runner.interrupted == ["s1"] and w.store.session(t)["held_at"]

    button(page, "Send immediately").click()
    expect(main.get_by_text("Waits for your next message")).to_have_count(0)
    assert "Use tabs" in sent(w)[0]


def test_a_follow_up_can_be_taken_back_or_sent_at_once(w, ui):  # noqa: F811
    t = busy(w)
    q = w.ask(t)
    page = ui(f"#task/{t}")
    box = page.get_by_label("Your message")
    box.fill("Why not files?")
    button(page, "Ask").click()
    expect(page.get_by_text("Sends when the agent is free")).to_be_visible()
    # The line under your message says it, so the card does not.
    expect(page.locator(f"#item{q}").get_by_text("Sending", exact=True)).to_have_count(0)
    button(page, "Unsend").click()
    expect(box).to_have_value("Why not files?")
    expect(box).to_be_focused()

    button(page, "Ask").click()
    button(page, "Send immediately").click()
    expect(page.get_by_text("Replying", exact=True)).to_be_visible()
    expect(button(page, "Unsend")).to_have_count(0)
    assert w.runner.interrupted == ["s1"] and "Why not files?" in sent(w)[0]


def test_a_note_under_a_card_goes_back_into_the_cards_box(w, ui):  # noqa: F811
    t = busy(w)
    w.ops.note(t, "Use tabs")
    w.ask(t)
    page = ui(f"#task/{t}")
    expect(page.get_by_text(re.compile("Sends when the agent is free"))).to_be_visible()
    expect(button(page, "Send immediately")).to_have_count(0)
    button(page, "Unsend").click()
    box = page.get_by_label("Your message")
    expect(box).to_have_value("Use tabs")
    expect(box).to_be_focused()
