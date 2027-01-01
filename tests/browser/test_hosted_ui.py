"""The page of a cabana that runs on a server with accounts, where nothing is on your computer."""

import json
import re

import pytest
from playwright.sync_api import expect
from server import World

from cabana.hosted import Site
from cabana.web import app as web

LOCAL = re.compile(
    r"cursor|codex|orchestrator|(this|your) computer|~/\.cabana|cabana serve", re.IGNORECASE
)


@pytest.fixture
def w(tmp_path, monkeypatch):
    world = World(tmp_path)
    world.use_fakes(lambda *a: monkeypatch.setattr(*a))
    monkeypatch.setattr(web, "STREAM_SECONDS", 0.03)
    world.sup.site = Site(world.url)
    world.cloud.agent, world.cloud.label = "claude-code", "Claude"
    world.cloud.saved = "good"
    world.serve()
    yield world
    if world.sock:
        world.stop()
    world.store.db.close()


@pytest.fixture
def ui(w, page):
    page.set_default_timeout(4000)
    page.goto(w.url)
    expect(page.get_by_label("Search or describe a task")).to_be_visible()
    yield page
    page.goto("about:blank")


def nothing_local(page) -> None:
    """Neither in the text nor in what a screen reader or a pointer finds."""
    names = """() => [...document.querySelectorAll('[aria-label], [title]')]
      .map((e) => `${e.ariaLabel ?? ''} ${e.title}`).join('\\n')"""
    for text in (page.locator("body").inner_text(), page.evaluate(names)):
        assert not LOCAL.search(text), LOCAL.search(text)


def test_nothing_is_about_a_computer(w, ui):
    t = w.task("Add login", "Login", cloud=True)
    w.ask(t)
    saved = w.task("Fix the footer", "Footer", start=False, cloud=True)
    nothing_local(ui)
    ui.get_by_label("Search or describe a task").click()
    nothing_local(ui)
    ui.get_by_role("button", name="Options").click()
    expect(ui.get_by_role("option", name="/account")).to_be_visible()
    for local in ("/cloud", "/claude", "/setup"):
        expect(ui.get_by_role("option", name=local)).to_have_count(0)
    nothing_local(ui)
    ui.keyboard.press("Escape")
    ui.keyboard.press("Escape")
    for page in (t, saved):
        ui.goto(f"{w.url}/#task/{page}")
        ui.get_by_label("More task actions").click()
        nothing_local(ui)
        ui.keyboard.press("Escape")
    ui.get_by_role("button", name="Settings").press("Enter")  # in a narrow window it slides out
    settings = ui.get_by_role("dialog")
    expect(settings.get_by_label("Lead model")).to_be_visible()
    expect(settings.get_by_text("Default agent")).to_have_count(0)
    expect(settings.get_by_role("link", name="Get early access")).to_have_count(0)
    expect(settings.get_by_role("button", name="Connections")).to_have_count(0)
    for section in ("Models", "Workflows", "Appearance", "Guide"):
        settings.get_by_role("button", name=section, exact=True).first.click()
        nothing_local(ui)


def test_a_new_task_runs_in_the_cloud(w, ui):
    bar = ui.get_by_label("Search or describe a task")
    bar.fill("@app")
    bar.press("Enter")
    bar.fill("Make the button blue")
    bar.press("Enter")
    expect(ui.get_by_role("heading", name="Make the button blue")).to_be_visible()
    [t] = w.store.tasks()
    assert t["cloud"] and w.store.session(t["id"])


def test_accounts_and_projects_have_their_own_pages(w, ui):
    expect(ui.get_by_role("link", name="Account")).to_have_attribute("href", "/account")
    add = ui.get_by_role("link", name="Add project")
    expect(add).to_have_attribute("href", "/account/projects")


def test_without_a_project_it_offers_the_first(w, page):
    path = w.ops.cfg.home / "config.toml"
    path.write_text(path.read_text().split("[projects.")[0])
    w.ops.cfg.reload()
    page.goto(f"{w.url}/#setup")
    page.goto(f"{w.url}/#queue")
    expect(page.get_by_text("No projects yet…")).to_be_visible()
    first = page.get_by_role("main").get_by_role("link", name="Add project")
    expect(first).to_have_attribute("href", "/account/projects")
    nothing_local(page)
    page.goto("about:blank")


def test_without_a_session_it_goes_to_the_login(w, ui):
    ui.route(
        re.compile("/api/"),
        lambda r: r.fulfill(status=401, content_type="application/json", body=json.dumps({})),
    )
    ui.route(re.compile("/login$"), lambda r: r.fulfill(body="Log in here"))
    ui.reload()  # the stream is refused, and the page asks why
    expect(ui.get_by_text("Log in here")).to_be_visible(timeout=8000)


def test_it_comes_back_after_an_error_in_front_of_it(w, ui):
    down = ui.context.new_page()
    down.route(re.compile("/api/stream"), lambda r: r.fulfill(status=503, body="Starting"))
    down.goto(w.url)
    down.wait_for_timeout(300)
    down.unroute(re.compile("/api/stream"))
    expect(down.get_by_label("Search or describe a task")).to_be_visible(timeout=8000)
    down.close()
