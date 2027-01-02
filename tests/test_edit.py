"""Changing a task that has not started: its text and its workflow."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from cabana import cli
from cabana.config import CabanaError
from cabana.web.app import create_app, view

HOST = "http://127.0.0.1:4317"


@pytest.fixture
def web(sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


@pytest.fixture
def run(ops, monkeypatch):
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    (ops.cfg.home / "config.toml").write_text(
        '[runner]\nharness = "cursor"\n[models]\n'
        + "".join(f'{r} = "m-{r}"\n' for r in ("lead", "cheap", "strong", "review"))
        + f'[projects.app]\npath = "{ops.cfg.now.projects["app"].path}"\nrunner_project = "app"\n'
    )
    return lambda *args: cli.run(cli.parser().parse_args(["edit", *args]))


def limited(ops, name="lock-audit", project="web"):
    folder = ops.cfg.home / "workflows"
    folder.mkdir(parents=True, exist_ok=True)
    text = f"---\ndescription: Audit\nprojects:\n  - {project}\n---\nDo it.\n"
    (folder / f"{name}.md").write_text(text)


def test_the_page_changes_the_text(ops, web, task):
    url = f"/api/tasks/{task}/text?task={task}"
    out = web.post(url, json={"text": " Add logout\n\nOn *every* page\nand menu \n"}).json()
    t = ops.store.task(task)
    assert (t["title"], t["body"], t["name"]) == (
        "Add logout",
        "On *every* page\nand menu",
        "Login",
    )
    assert out["detail"]["text"] == "Add logout\n\nOn *every* page\nand menu"
    assert "<em>every</em>" in out["detail"]["body"]
    assert web.post(url, json={"text": " \n"}).status_code == 409
    assert ops.store.task(task)["title"] == "Add logout"
    ops.start(task)
    prompt = ops.runner.started[0][1]
    assert "Add logout" in prompt and "On *every* page" in prompt and "Add login" not in prompt


def test_the_page_changes_the_files(ops, web, task, tmp_path):
    url = f"/api/tasks/{task}/text"
    old, new = tmp_path / "old.png", tmp_path / "new.png"
    for path in (old, new):
        path.write_bytes(b"x")

    def send(*files):
        return web.post(url, json={"text": "Add logout", "files": [str(f) for f in files]})

    assert send(old).status_code == 200
    web.post(url, json={"text": "Add logout"})  # a page from before the update says nothing of them
    assert ops.store.added(task) == [str(old)]
    old.unlink()
    assert send(old, new).status_code == 200  # one that is gone does not block the rest
    assert ops.store.added(task) == [str(old), str(new)]
    assert send(new, tmp_path / "none.png").status_code == 409
    assert ops.store.added(task) == [str(old), str(new)]
    assert send(new).status_code == 200
    assert ops.store.added(task) == [str(new)]
    ops.start(task)
    assert str(new) in ops.runner.started[0][1]


def test_a_cloud_task_takes_no_files(ops, web, tmp_path):
    t = ops.store.new_task("Add login", "app", cloud=True)
    url = f"/api/tasks/{t}/text"
    assert web.post(url, json={"text": "x", "files": [str(tmp_path)]}).status_code == 409
    assert ops.store.task(t)["title"] == "Add login" and not ops.store.added(t)
    assert web.post(url, json={"text": "x", "files": []}).status_code == 200


def test_a_picked_workflow_is_your_choice(ops, web, task):
    url = f"/api/tasks/{task}/workflow?task={task}"
    ops.choose_workflow(task, "complex")  # by an agent
    out = web.post(url, json={"workflow": "simple"}).json()["detail"]
    assert (out["workflow"], out["workflow_by"]) == ("simple", "user")
    out = web.post(url, json={"workflow": None}).json()["detail"]
    assert (out["workflow"], out["workflow_by"]) == (None, None)
    web.post(url, json={"workflow": "simple"})
    assert web.post(url, json={"workflow": "nope"}).status_code == 409
    ops.start(task)
    with pytest.raises(CabanaError, match="The user set"):
        ops.choose_workflow(task, "complex")
    assert ops.store.task(task)["workflow"] == "simple"


def test_only_before_it_starts(ops, sup, web, run, task):
    done = ops.store.new_task("Other", "app")
    ops.done(done)
    ops.start(task)
    ops.close(task)
    for t in (task, done):
        before = tuple(ops.store.task(t))
        assert web.post(f"/api/tasks/{t}/text", json={"text": "x"}).status_code == 409
        assert web.post(f"/api/tasks/{t}/workflow", json={"workflow": "simple"}).status_code == 409
        with pytest.raises(CabanaError, match="has started|is done"):
            run(f"T{t}", "--body", "x")
        assert tuple(ops.store.task(t)) == before
        assert view(ops, sup, t)["detail"]["text"] is None


def test_not_while_it_starts(ops, run, task, monkeypatch):
    start, seen = ops.runner.start, []

    def slow(*args):
        with pytest.raises(CabanaError, match="is starting"):
            run(f"T{task}", "--body", "Too late")
        seen.append(1)
        return start(*args)

    monkeypatch.setattr(ops.runner, "start", slow)
    ops.start(task)
    assert seen and ops.store.task(task)["body"] == ""


def test_it_can_be_edited_after_a_failed_start(ops, run, task, monkeypatch):
    def fail(*args):
        raise CabanaError("no")

    monkeypatch.setattr(ops.runner, "start", fail)
    with pytest.raises(CabanaError):
        ops.start(task)
    run(f"T{task}", "--body", "Again")
    assert ops.store.task(task)["body"] == "Again"


def test_the_command(ops, run, capsys):
    t = ops.store.new_task("Add login", "app", "Old", name="Login")
    run(f"T{t}", "--body", "New", "--workflow", "simple")
    row = ops.store.task(t)
    assert (row["title"], row["body"]) == ("Add login", "New")
    assert (row["workflow"], row["workflow_by"]) == ("simple", "user")
    assert "Workflow: simple, chosen by the user" in capsys.readouterr().out
    run(f"T{t}", "--title", "Add logout", "--workflow", "auto")
    row = ops.store.task(t)
    assert (row["title"], row["body"], row["workflow"]) == ("Add logout", "New", None)
    with pytest.raises(CabanaError, match="Say what to change"):
        run(f"T{t}")
    with pytest.raises(CabanaError, match="Unknown workflow"):
        run(f"T{t}", "--body", "Lost", "--workflow", "nope")
    assert ops.store.task(t)["body"] == "New"  # all or nothing


def test_an_agent_can_edit_another_task(ops, run, task, monkeypatch):
    other = ops.store.new_task("Other", "app")
    ops.start(task)
    monkeypatch.setenv("AO_SESSION_ID", "s1")
    run(f"T{other}", "--workflow", "simple")
    assert ops.store.task(other)["workflow_by"] == "user"


def test_a_workflow_that_does_not_fit_is_refused(ops, web, task):
    limited(ops)
    r = web.post(f"/api/tasks/{task}/workflow", json={"workflow": "lock-audit"})
    assert r.status_code == 409 and "only for web" in r.json()["detail"]
    ops.store.set("task", task, cloud=1)
    r = web.post(f"/api/tasks/{task}/workflow", json={"workflow": "verified"})
    assert r.status_code == 409 and "cloud" in r.json()["detail"]
    assert ops.store.task(task)["workflow"] is None


CLAUDE = {r: "c@low" for r in ("lead", "cheap", "strong", "review")}


@pytest.mark.parametrize(
    ("picked", "quick"),
    [
        (("cursor", "big"), {"agent": "cursor", "model": "fast"}),
        (("claude-code", "opus"), {"agent": "cursor", "model": "fast"}),
        (("codex", "gpt"), {"agent": "codex", "model": "sol"}),
    ],
)
def test_quick_drops_what_it_cannot_run_on(ops, task, picked, quick):
    ops.cfg.now = replace(
        ops.cfg.now, agents={"claude-code": CLAUDE}, quick={"cursor": "fast", "codex": "sol"}
    )
    ops.pick_lead(task, *picked)
    ops.pick_workflow(task, "simple")
    assert ops.lead(ops.store.task(task)) == {"agent": picked[0], "model": picked[1]}
    ops.pick_workflow(task, "quick")
    assert ops.lead(ops.store.task(task)) == quick
