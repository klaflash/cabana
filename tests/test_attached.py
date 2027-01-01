import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cabana import attached, prompts
from cabana.config import CabanaError
from cabana.web.app import create_app


@pytest.fixture
def web(sup):
    host = f"http://127.0.0.1:{sup.ops.cfg.port}"
    return TestClient(create_app(sup), base_url=host, headers={"Origin": host})


def find(ops, *lines):
    return attached.find(ops.cfg.home, ops.store, lines)


def test_an_uploaded_image_reaches_the_agent(ops, web):
    image = web.post("/api/files?name=Login page.png", content=b"png").json()
    assert (image["name"], image["kind"]) == ("Login page.png", "image")
    assert Path(image["path"]).read_bytes() == b"png"
    new = {"title": "Fix it", "project": "app", "files": [image["path"]]}
    task = web.post("/api/tasks", json=new).json()["created"]
    assert web.get("/api/completed").status_code == 200
    assert f"- {image['path']} (image)" in prompts.context(ops.store, task)
    assert web.post(f"/api/tasks/{task}/delete?task={task}", json={}).status_code == 200
    assert ops.store.all("SELECT * FROM file") == []


@pytest.mark.parametrize("name", ["../../evil.png", "/etc/evil.png", "a\n\\evil.png"])
def test_an_uploaded_name_cannot_leave_its_folder(ops, web, name):
    path = Path(web.post("/api/files", params={"name": name}, content=b"x").json()["path"])
    assert path.parent.parent == ops.cfg.home / "files" / "added"
    assert "\n" not in path.name


def test_too_large_an_upload_leaves_nothing(ops, web, monkeypatch):
    monkeypatch.setattr(attached, "MAX_BYTES", 3)
    assert web.post("/api/files?name=a.txt", content=b"1234").status_code == 409
    assert list((ops.cfg.home / "files" / "added").iterdir()) == []


def test_pasted_paths_are_linked_and_images_copied(ops, tmp_path):
    folder = tmp_path / "my notes"
    folder.mkdir()
    (folder / "a.txt").write_text("a")
    (folder / "shot.png").write_bytes(b"png")
    escaped = str(folder).replace(" ", "\\ ")
    [one, two] = find(ops, f"'{folder}'", f"{escaped}/a.txt")
    assert one == {"path": str(folder), "name": "my notes", "kind": "folder"}
    assert two == {"path": str(folder / "a.txt"), "name": "a.txt", "kind": "file"}
    [image] = find(ops, (folder / "shot.png").as_uri())
    assert image["name"] == "shot.png" and image["path"] != str(folder / "shot.png")
    assert find(ops, image["path"]) == [image]  # not copied twice
    assert find(ops, str(folder), "/no/such/file") == []


def test_a_task_refuses_a_file_that_is_gone_or_in_the_cloud(ops, web, tmp_path):
    new = {"title": "Fix it", "project": "app", "files": [str(tmp_path / "gone.txt")]}
    r = web.post("/api/tasks", json=new)
    assert r.status_code == 409 and "gone.txt is no longer there" in r.json()["detail"]
    r = web.post("/api/tasks", json=new | {"files": [str(tmp_path)], "cloud": True})
    assert "cannot read files" in r.json()["detail"]
    assert ops.store.tasks() == []
    with pytest.raises(CabanaError):
        attached.check("relative.txt")


def test_old_copies_go_unless_a_task_has_them(ops, task, tmp_path):
    (tmp_path / "a.png").write_bytes(b"x")
    used, unused = (Path(find(ops, str(tmp_path / "a.png"))[0]["path"]) for _ in range(2))
    attached.add(ops.store, task, [str(used)])
    old = time.time() - attached.KEEP_SECONDS - 1
    for path in (used, unused):
        os.utime(path.parent, (old, old))
    find(ops, str(tmp_path / "a.png"))
    assert used.exists() and not unused.exists()
