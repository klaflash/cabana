"""The public install page, built and served as plain files."""

import fcntl
import functools
import re
import subprocess
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.sync_api import expect

from cabana.config import REPO

UI = REPO / "ui"
STEPS = (UI / "site/install.md").read_text()
PROMPT = (
    "Install Cabana on this Mac by running this and following the steps it prints: "
    "curl -fsSL https://cabana.work/install.md"
)


@pytest.fixture
def site(ui_packages, tmp_path, tmp_path_factory):
    out = tmp_path / "out"
    # Tests run in parallel, and Vite refuses a second build of the same project.
    with (tmp_path_factory.getbasetemp().parent / "site-build.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        p = subprocess.run(
            ["npm", "run", "build:site", "--", "--outDir", str(out)],
            cwd=UI,
            check=False,
            capture_output=True,
            text=True,
        )
    assert p.returncode == 0, p.stdout + p.stderr
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(out))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_the_heading_is_the_slogan(site, page):
    page.goto(site)
    expect(page.get_by_role("heading", name="Let Cabana work.", level=1)).to_be_visible()


def test_it_links_to_the_beta_of_cabana_cloud(site, page):
    page.goto(site)
    expect(page.get_by_role("heading", name="Cabana Cloud", level=2)).to_be_visible()
    link = page.get_by_role("link", name="Get early access")
    expect(link).to_have_attribute("href", "https://cloud.cabana.work/?from=site")


@pytest.mark.parametrize("width", [320, 390, 768, 1440])
def test_nothing_is_wider_than_the_screen(site, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(site)
    expect(page.get_by_role("heading", name="Decisions, not chats.")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") == width


def test_every_picture_loads(site, page):
    page.goto(site)
    pictures = page.locator("main img")
    assert pictures.count() == 6
    pictures.evaluate_all("all => all.forEach(i => { i.loading = 'eager' })")
    pictures.evaluate_all("all => Promise.all(all.map(i => i.decode()))")


def test_the_prompt_can_be_copied_from_the_page(site, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(site)
    page.get_by_role("button", name="Copy install prompt").first.click()
    expect(page.get_by_role("button", name="Prompt copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == PROMPT


def test_the_prompt_can_be_read_and_copied_in_a_window(site, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(site)
    page.get_by_role("button", name="View prompt").first.click()
    window = page.get_by_role("dialog", name="Install prompt")
    shown = window.get_by_label("Prompt instructions")
    expect(shown).to_contain_text(PROMPT)
    expect(shown).to_contain_text("Check that this is a Mac.")
    window.get_by_role("button", name="Copy install prompt").click()
    expect(window.get_by_role("button", name="Prompt copied")).to_be_visible()
    assert page.evaluate("navigator.clipboard.readText()") == PROMPT


def test_a_blocked_copy_selects_the_prompt(site, page):
    page.add_init_script("navigator.clipboard.writeText = () => Promise.reject(new Error('no'))")
    page.goto(site)
    page.get_by_role("button", name="Copy install prompt").first.click()
    source = page.get_by_role("textbox", name="Install prompt source")
    expect(source).to_be_focused()
    assert source.evaluate("e => e.value.slice(e.selectionStart, e.selectionEnd)") == PROMPT


def test_the_steps_are_at_the_address_in_the_prompt(site, page):
    found = page.request.get(f"{site}/{PROMPT.rpartition('/')[2]}")
    assert found.ok and found.text() == STEPS


def test_the_steps_name_files_that_exist():
    files = re.findall(r"~/cabana/([\w./-]+\w)", STEPS)
    assert files and all((REPO / f).is_file() for f in files)


def test_browsers_and_phones_find_an_icon(site, page):
    page.goto(site)
    links = page.locator("link[rel=icon], link[rel=apple-touch-icon]")
    # Some places ask for these two without reading the page.
    asked = {f"{site}/favicon.ico", f"{site}/apple-touch-icon.png"}
    linked = set(links.evaluate_all("all => all.map(l => l.href)"))
    assert asked | {f"{site}/favicon.svg"} <= {url.partition("?")[0] for url in linked}
    assert all(page.request.get(url).ok for url in linked | asked)


@pytest.mark.parametrize("name", ["favicon.ico", "robot-tab.png", "favicon.svg"])
def test_the_tab_icon_has_a_transparent_background(site, page, name):
    page.goto(site)
    icon = page.locator(f'link[rel=icon][href$="{name}"]')
    assert icon.evaluate("""async link => {
        const image = new Image()
        image.src = link.href
        await image.decode()
        const ctx = document.createElement('canvas').getContext('2d')
        ctx.drawImage(image, 0, 0, 32, 32)
        return [0, 16, 31].map(x => ctx.getImageData(x, 16, 1, 1).data[3])
    }""") == [0, 255, 0]


def test_each_copy_is_counted(site, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(site)
    with page.expect_request("**/copied") as sent:
        page.get_by_role("button", name="Copy install prompt").first.click()
    assert sent.value.method == "POST"


def test_a_blocked_copy_is_not_counted(site, page):
    page.add_init_script("navigator.clipboard.writeText = () => Promise.reject(new Error('no'))")
    sent = []
    page.on("request", lambda r: sent.append(r.url))
    page.goto(site)
    page.get_by_role("button", name="Copy install prompt").first.click()
    expect(page.get_by_role("textbox", name="Install prompt source")).to_be_focused()
    assert not [url for url in sent if url.endswith("/copied")]
