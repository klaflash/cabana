"""The Phone settings, and the page as your phone shows it through Tailscale."""

import json
import re

import pytest
from playwright.sync_api import expect
from server import World

from cabana import phone as phones
from cabana.web import app as web

ME = "me@example.com"
SIZE = {"width": 390, "height": 760}


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.use_fakes(lambda *a: monkeypatch.setattr(*a))
    monkeypatch.setattr(web, "STREAM_SECONDS", 0.03)
    # Chrome resolves every name under localhost to this computer.
    monkeypatch.setattr(phones, "SCHEME", "http")
    world.host = f"mac.localhost:{world.port}"
    served = {}
    here = f"http://127.0.0.1:{world.port}"

    def asked(*args):
        if args == ("status",):
            me = {"DNSName": "mac.localhost.", "UserID": 1}
            return {"BackendState": "Running", "Self": me, "User": {"1": {"LoginName": ME}}}
        return served

    def serve(self, *args):
        if "off" in args:
            served.clear()
        elif world.allow:
            return world.allow
        else:
            web_of = {world.host: {"Handlers": {"/": {"Proxy": here}}}}
            served.update({"TCP": {str(world.port): {}}, "Web": web_of})

    world.allow, world.opened = None, []
    monkeypatch.setattr(phones.notify, "attempt", world.opened.append)
    monkeypatch.setattr(phones, "program", lambda: "tailscale")
    monkeypatch.setattr(phones, "asked", asked)
    monkeypatch.setattr(phones.Phone, "_serve", serve)
    world.secure = False
    monkeypatch.setattr(phones.Phone, "_secure", lambda self, host, seconds: world.secure)
    world.serve()
    yield world
    if world.sock:
        world.stop()
    world.store.db.close()


@pytest.fixture
def phone(w, browser):
    """The page on a phone. It was turned on before."""
    access = {"host": w.host, "login": ME}
    w.stop()
    (w.ops.cfg.home / "phone.json").write_text(json.dumps(access))
    w.sock = None
    w.serve()
    context = browser.new_context(
        viewport=SIZE,
        has_touch=True,
        is_mobile=True,
        extra_http_headers={"Tailscale-User-Login": ME},
    )
    page = context.new_page()
    page.set_default_timeout(4000)
    yield page
    context.close()


def fits(page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= SIZE["width"]


def test_turn_it_on_and_off(w, page):
    page.goto(w.url)
    page.get_by_role("button", name="Settings").press("Enter")  # in a narrow window it slides out
    settings = page.get_by_role("dialog")
    settings.get_by_role("button", name="Phone").click()
    w.allow = "https://login.tailscale.com/f/serve?node=x"
    settings.get_by_role("button", name="Turn on").click()
    page_link = settings.get_by_role("link", name="Open the page again")
    expect(page_link).to_have_attribute("href", w.allow)
    expect(settings.get_by_role("button", name="Waiting for Tailscale")).to_be_disabled()
    assert w.opened == [["open", w.allow]]
    w.allow = None  # you allowed it, and it goes on by itself
    expect(settings.get_by_text("The address has no certificate yet")).to_be_visible(timeout=8000)
    expect(settings.get_by_role("img", name="QR code of the address")).to_have_count(0)
    w.secure = True
    settings.get_by_role("button", name="Try again").click()
    expect(settings.get_by_role("img", name="QR code of the address")).to_be_visible()
    expect(settings.get_by_text(f"http://{w.host}")).to_be_visible()
    expect(settings.get_by_text(f"Only {ME} can open it.")).to_be_visible()
    settings.get_by_role("button", name="Turn off").click()
    expect(settings.get_by_role("button", name="Turn on")).to_be_visible()


def test_answer_and_approve(w, phone):
    t = w.task("Pick a color", "Color")
    w.ask(t, "Which color?")
    phone.goto(f"http://{w.host}")
    expect(phone.get_by_text("Which color?").first).to_be_visible()
    fits(phone)
    phone.get_by_role("radio").first.click()
    phone.get_by_role("button", name=re.compile("^Go with")).first.click()
    expect(phone.get_by_text("Which color?")).to_have_count(0)
    w.request_push(w.task("Add login", "Login"))
    phone.get_by_role("button", name=re.compile("^Approve")).first.click()
    expect(phone.get_by_role("button", name=re.compile("^Approve"))).to_have_count(0)


def test_what_needs_the_computer_is_hidden(w, phone):
    t = w.task("Pick a color", "Color")
    w.ask(t, "Which color?")
    phone.goto(f"http://{w.host}")
    phone.get_by_label("Menu").click()
    expect(phone.get_by_role("button", name="Add project")).to_have_count(0)
    phone.get_by_role("button", name="Settings").click()
    settings = phone.get_by_role("dialog")
    expect(settings.get_by_role("button", name="Appearance")).to_be_visible()
    for name in ("Connections", "Phone"):
        expect(settings.get_by_role("button", name=name)).to_have_count(0)
    settings.get_by_role("button", name="Close").click()
    phone.get_by_label("Search or describe a task").click()
    phone.get_by_role("button", name="Options").click()
    expect(phone.get_by_role("option", name="/save")).to_be_visible()
    for name in ("/setup", "/cloud"):
        expect(phone.get_by_role("option", name=name)).to_have_count(0)
    phone.goto(f"http://{w.host}/#setup")
    expect(phone.get_by_text("Which color?").first).to_be_visible()


def test_add_a_photo(w, phone, tmp_path):
    photo = tmp_path / "photo.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\n")
    phone.goto(f"http://{w.host}")
    phone.get_by_label("Search or describe a task").click()
    with phone.expect_file_chooser() as chosen:
        phone.get_by_role("button", name="Add files").click()
    chosen.value.set_files(photo)
    expect(phone.get_by_text("photo.png").first).to_be_visible()


def test_turned_off_while_it_is_open(w, phone):
    w.ask(w.task("Pick a color", "Color"), "Which color?")
    phone.goto(f"http://{w.host}")
    expect(phone.get_by_text("Which color?").first).to_be_visible()
    off = f"{w.url}/api/phone/off"
    assert phone.request.post(off, headers={"Origin": w.url}).ok
    expect(phone.get_by_text("Your computer cannot be reached.")).to_be_visible(timeout=15000)
