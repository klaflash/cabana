"""Files, images and folders in the bar."""

from playwright.sync_api import expect
from test_ui import button, composer, project, tagged, ui, w  # noqa: F401

from cabana import attached

TEXT = "Search or describe a task"
GIVE = """(box, [type, files, text]) => {
  const data = new DataTransfer()
  for (const f of files) data.items.add(new File(['x'], f, { type: 'image/png' }))
  if (text) data.setData('text/plain', text)
  box.dispatchEvent(type === 'paste'
    ? new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true })
    : new DragEvent(type, { dataTransfer: data, bubbles: true, cancelable: true }))
}"""


def give(page, kind, *files, text=""):
    page.get_by_label(TEXT).evaluate(GIVE, [kind, files, text])


def test_a_pasted_image_becomes_a_tag_and_goes_with_the_task(w, ui):  # noqa: F811
    page = ui()
    bar = composer(page)
    give(page, "paste", "image.png")
    tagged(bar, "image.png")
    give(page, "paste", "image.png")
    tagged(bar, "image.png", "image-2.png")
    expect(page.get_by_label(TEXT)).to_have_value("")
    button(bar, "Image: image.png").click()  # does not remove it
    button(bar, "Remove image.png").click()
    tagged(bar, "image-2.png")
    page.mouse.click(5, 700)  # closing the bar keeps it
    tagged(bar, "image-2.png")
    page.get_by_label(TEXT).click()
    page.keyboard.type("Match this design")
    project(page, "app")
    button(bar, "Start task").click()
    expect(page.get_by_role("button", name="Files 1")).to_be_visible()
    expect(page.get_by_role("main").get_by_text("image-2.png")).to_be_visible()
    [t] = w.store.tasks()
    [path] = w.store.added(t["id"])
    assert path.endswith("/image-2.png") and t["title"] == "Match this design"


def test_a_pasted_path_becomes_a_tag_only_if_it_exists(w, ui):  # noqa: F811
    (w.folder / "shot one.png").write_bytes(b"x")
    page = ui()
    bar = composer(page)
    give(page, "paste", text=f"{w.folder}/shot one.png")
    tagged(bar, "shot one.png")
    give(page, "paste", text=str(w.repo))
    tagged(bar, "shot one.png", "repo")
    expect(page.get_by_label(TEXT)).to_have_value("")
    give(page, "paste", text="/no/such/file")
    expect(page.get_by_label(TEXT)).to_have_value("/no/such/file")
    tagged(bar, "shot one.png", "repo")


def test_files_can_be_dropped(w, ui):  # noqa: F811
    page = ui()
    bar = page.get_by_role("form", name="Search or start a task")
    give(page, "dragover", "notes.md")
    give(page, "drop", "notes.md", "b.png")
    tagged(bar, "notes.md", "b.png")


def test_the_picker_adds_folders_but_not_in_the_cloud(w, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(attached, "pick", lambda: [str(w.repo)])
    w.cloud.connect("good")
    page = ui()
    bar = composer(page)
    button(bar, "Add files or folders").click()
    tagged(bar, "repo")
    button(bar, "Remove repo").click()
    page.keyboard.type("/add")
    page.keyboard.press("Enter")
    tagged(bar, "repo")
    project(page, "app")
    page.keyboard.type("Fix it")
    expect(button(bar, "Start task")).to_be_enabled()
    page.keyboard.type(" /cloud")
    page.keyboard.press("Enter")
    expect(bar.get_by_text("cannot read files on this computer")).to_be_visible()
    expect(button(bar, "Start task")).to_be_disabled()
