"""Files, images and folders in the bar."""

import re

import pytest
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


def give(page, kind, *files, text="", box=TEXT):
    page.get_by_label(box).evaluate(GIVE, [kind, files, text])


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


def test_a_message_takes_files_and_unsend_gives_them_back(w, ui):  # noqa: F811
    t = w.task()
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    give(page, "paste", "image.png", box="Message the agent")
    remove = button(main, "Remove image.png")
    expect(remove).to_be_visible()
    button(main, "Queue").click()  # a file alone is enough
    expect(remove).to_have_count(0)
    expect(main.get_by_text("image.png")).to_be_visible()
    expect(main.get_by_text("Files from the user")).to_have_count(0)
    [note] = w.store.notes(t)
    assert note["body"].startswith(attached.HEAD) and "/image.png (image)" in note["body"]
    button(main, "Unsend").click()
    expect(remove).to_be_visible()
    expect(page.get_by_label("Message the agent")).to_have_value("")


def test_a_question_takes_files(w, ui):  # noqa: F811
    q = w.ask(w.task())
    page = ui()
    main = page.get_by_role("main")
    box = "Your message"
    give(page, "drop", "design.png", box=box)
    expect(button(main, "Answer and continue")).to_be_visible()  # no longer the recommended option
    page.get_by_label(box).fill("Like this?")
    button(main, "Ask").click()
    expect(button(main, "Remove design.png")).to_have_count(0)  # until then the box has it too
    expect(main.get_by_text("Like this?")).to_be_visible()
    expect(main.get_by_text("design.png")).to_be_visible()
    give(page, "paste", "final.png", box=box)
    button(main, "Answer and continue").click()
    expect(page.get_by_text("Answer saved")).to_be_visible()
    assert "/final.png (image)" in w.store.item(q)["answer"]


@pytest.mark.parametrize("card", [True, False])
def test_what_you_add_while_a_message_is_sent_stays(w, ui, card):  # noqa: F811
    t = w.task()
    if card:
        w.ask(t)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    box, send = ("Your message", "Ask") if card else ("Message the agent", "Queue")
    held = []
    page.route(re.compile(r"/(followup|message)(\?|$)"), lambda r: held.append((r, r.fetch())))
    give(page, "paste", "first.png", box=box)
    expect(button(main, "Remove first.png")).to_be_visible()
    page.get_by_label(box).fill("Like this?")
    button(main, send).click()
    expect(main.get_by_text("Like this?")).to_have_count(2)  # the box still has it
    page.get_by_label(box).press("End")
    page.keyboard.type(" And this")
    give(page, "paste", "second.png", box=box)
    expect(button(main, "Remove second.png")).to_be_visible()
    [(route, response)] = held
    route.fulfill(response=response)
    expect(button(main, "Remove first.png")).to_have_count(0)
    expect(button(main, "Remove second.png")).to_be_visible()
    expect(page.get_by_label(box)).to_have_value("And this")


def test_a_cloud_task_says_why_it_takes_no_files(w, ui):  # noqa: F811
    w.cloud.connect("good")
    t = w.task(cloud=True)
    page = ui(f"#task/{t}")
    give(page, "paste", "image.png", box="Message the agent")
    expect(page.get_by_text("cannot read files on this computer")).to_be_visible()
    expect(button(page, "Remove image.png")).to_have_count(0)


def test_the_brief_takes_files(w, ui, monkeypatch):  # noqa: F811
    monkeypatch.setattr(attached, "pick", lambda: [str(w.repo)])
    t = w.task("Add login", "Login", start=False)
    page = ui(f"#task/{t}")
    main = page.get_by_role("main")
    box = "Task description"
    button(main, "Edit").click()
    give(page, "paste", "image.png", box=box)
    expect(button(main, "Remove image.png")).to_be_visible()
    button(main, "Cancel").click()
    button(main, "Edit").click()
    expect(button(main, "Remove image.png")).to_have_count(0)
    give(page, "drop", "image.png", box=box)
    expect(button(main, "Remove image.png")).to_be_visible()
    button(main, "Add files or folders").click()
    expect(button(main, "Remove repo")).to_be_visible()
    button(main, "Save").click()
    expect(page.get_by_label(box)).to_have_count(0)
    assert [p.rpartition("/")[2] for p in w.store.added(t)] == ["image.png", "repo"]
    button(main, "Edit").click()
    button(main, "Remove repo").click()
    button(main, "Save and start").click()  # a changed file is enough
    expect(page.get_by_label(box)).to_have_count(0)
    expect(button(main, "Edit")).to_have_count(0)
    [path] = w.store.added(t)
    assert path.endswith("/image.png") and path in w.runner.started[0][1]
