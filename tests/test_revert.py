"""Take back what a finished task merged, with real repositories and a fake server."""

import json
from types import SimpleNamespace

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_cloud import world  # noqa: F401
from test_push import HOST, out, request
from test_repos import Server, commit, folder, follow, other, remote  # noqa: F401

from cabana import forge, revert
from cabana.config import CabanaError
from cabana.runner.base import SessionStatus
from cabana.web.app import create_app, view, view_completed


def start(ops, task, repo, path):
    """The started task's own folder."""
    ops.start(task)
    sh("git", "worktree", "add", "-b", ops.store.task(task)["branch"], str(path), cwd=repo)
    return path


@pytest.fixture
def tree(ops, task, repo, tmp_path):
    return start(ops, task, repo, tmp_path / "tree")


@pytest.fixture
def server(repo, tree, tmp_path, monkeypatch):
    remote(repo, "app", tmp_path)
    s = Server(tmp_path)
    monkeypatch.setattr(forge, "forge_for", s.of)
    return s


def ask_push(ops, task, tree, name, **changes):
    """The agent commits and asks you."""
    commit(tree, name)
    return ops.request_push(task, request(title=f"feat: {name}", **changes))


def ship(ops, task, tree, name="login", **changes):
    """One change from the commit to the merged pull request."""
    q = ask_push(ops, task, tree, name, **changes)
    ops.approve(q)
    follow(ops)
    return q


def payload(ops, q):
    return json.loads(ops.store.item(q)["payload"])


def state(ops, task):
    t = ops.store.task(task)
    return t["state"], t["cancelled"], t["pr_url"], t["pr"]


def completed(ops):
    return [view_completed(ops, t) for t in ops.store.completed()]


def told(ops, task):
    [message] = ops.store.pending(task)
    assert (message["kind"], message["item_id"]) == ("answer", None)
    return message["body"]


def revert_commit(tree, ref):
    """What the agent does: take back the merge commit on top of the newest base branch."""
    branch = out("git", "branch", "--show-current", cwd=tree)
    sh("git", "fetch", "-q", "origin", cwd=tree)
    sh("git", "switch", "-q", "-C", branch, "origin/main", cwd=tree)
    sh("git", "revert", "--no-edit", ref, cwd=tree)


def test_after_a_merged_pull_request(ops, task, tree, server, sup, tmp_path):
    ops.store.set("task", task, automerge=1)
    q = ask_push(ops, task, tree, "login")
    ops.approve_routine()
    assert ops.store.merges() == 0  # approved, not merged yet
    follow(ops)
    assert ops.store.task(task)["state"] == "done"
    assert view(ops, sup)["merges"] == 1
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    assert view(ops, sup, task)["detail"]["can_revert"]
    assert web.get("/api/completed").json()[0]["can_revert"]

    r = web.post(f"/api/tasks/{task}/revert?task={task}")
    assert r.status_code == 200 and not r.json()["detail"]["can_revert"]
    assert state(ops, task) == ("active", 0, None, None)
    assert ops.store.task(task)["done_at"] is None
    assert ops.store.merges() == 1  # opening it again takes back no merge
    assert r.json()["tasks"][0]["line"] == "Sending"
    text = told(ops, task)
    url = "https://example.com/app/pull/1"
    for part in (
        f"T{task} is open again",
        f"- app: feat: login. {url}. Approved commit {payload(ops, q)['commit'][:7]}.",
        "`git fetch origin` and `git switch -C cabana/T1-add-login origin/main`",
        "`cabana request-push`",
        '"Revert"',
    ):
        assert part in text
    assert "cabana repo" not in text
    follow(ops)  # the merged pull request of before does not finish it again
    assert ops.store.task(task)["state"] == "active"

    sup.tick()
    assert ops.runner.sent[-1][1] == text and ops.store.pending(task) == []
    revert_commit(tree, "origin/main")
    undo = ops.request_push(task, request(title="Revert: feat: login"))
    assert payload(ops, undo)["reverts"] and "automatic" not in payload(ops, undo)
    ops.approve_routine()
    assert ops.store.item(undo)["state"] == "open"  # also with automerge, it waits for you
    (ops.cfg.home / "automerge.md").write_text("---\nrevert: merge\n---\n")
    assert ops._routine(task, "app", payload(ops, undo), None)  # unless the file says otherwise
    ops.approve(undo)
    follow(ops)
    assert ops.store.task(task)["state"] == "done"
    files = out("git", "ls-tree", "--name-only", "main", cwd=tmp_path / "app.git")
    assert files == ""
    assert ops.store.merges() == 2
    [entry] = completed(ops)
    assert (entry["title"], entry["can_revert"]) == ("Revert: feat: login", False)
    with pytest.raises(CabanaError, match="Nothing to revert"):
        revert.revert(ops, task)


def test_after_a_local_merge(ops, task, tree, repo, sup, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    before = out("git", "rev-parse", "main", cwd=repo)
    q = ask_push(ops, task, tree, "login")
    ops.approve(q)
    landed = out("git", "rev-parse", "main", cwd=repo)
    assert ops.store.task(task)["state"] == "done"
    p = payload(ops, q)
    assert (p["landed_on"], p["landed"]) == (before, landed)
    assert ops.store.merges() == 1

    revert.revert(ops, task)
    text = told(ops, task)
    assert f"Merged into main as {landed[:7]}. Approved commit" in text
    assert f"on main {before[:7]}..{landed[:7]}." in text
    assert f"`git switch -C {ops.store.task(task)['branch']} main`" in text
    assert "git fetch" not in text

    sh("git", "switch", "-q", "-C", ops.store.task(task)["branch"], "main", cwd=tree)
    sh("git", "revert", "--no-edit", landed, cwd=tree)
    undo = ops.request_push(task, request(title="Revert: feat: login"))
    assert payload(ops, undo)["reverts"]
    ops.approve(undo)
    assert ops.store.task(task)["state"] == "done"
    assert out("git", "ls-tree", "--name-only", "main", cwd=repo) == ""
    assert [e["title"] for e in completed(ops)] == ["Revert: feat: login"]
    assert not revert.offered(ops, ops.store.task(task))


def test_what_is_not_offered(ops, task, tree, server):
    def refused(why):
        assert not revert.offered(ops, ops.store.task(task))
        with pytest.raises(CabanaError, match=why):
            revert.revert(ops, task)

    refused(f"T{task} is not done")
    ship(ops, task, tree)
    ops.store.set("task", task, cancelled=1)
    refused("Nothing to revert")
    ops.store.set("task", task, cancelled=0)
    revert.revert(ops, task)
    refused(f"T{task} is not done")  # a second press
    assert len(ops.store.pending(task)) == 1

    plain = ops.store.new_task("Research", "app", name="Research")
    ops.done(plain)
    with pytest.raises(CabanaError, match="Nothing to revert"):
        revert.revert(ops, plain)


@pytest.fixture
def two(ops, task, tree, repo, other, tmp_path, monkeypatch):  # noqa: F811
    """A done task that merged a push in each of two repositories."""
    remote(repo, "app", tmp_path)
    remote(other, "api", tmp_path)
    s = Server(tmp_path)
    monkeypatch.setattr(forge, "forge_for", s.of)
    ops.open_repo(task, "api")
    ship(ops, task, folder(ops, task), "field", repo="api", last=False)
    ship(ops, task, tree, "page", repo="app", last=True)
    assert ops.store.task(task)["state"] == "done" and not folder(ops, task).exists()
    return task


def test_every_push_is_listed_and_the_folders_open_again(ops, two, sup):
    revert.revert(ops, two)
    text = told(ops, two)
    assert text.index("- app: feat: page.") < text.index("- api: feat: field.")
    assert f"Open the other repositories first, with `cabana repo T{two} api`" in text
    assert "- app: `git fetch origin`" in text and "- api: `git fetch origin`" in text
    assert ops.store.repos(two) == []
    sup.tick()
    ops.open_repo(two, "api")
    assert folder(ops, two).exists() and (folder(ops, two) / "field").exists()


def test_cancel_goes_back_to_the_done_task(ops, task, tree, repo, server):
    q = ship(ops, task, tree)
    before = state(ops, task)
    done_at = ops.store.task(task)["done_at"]
    was = completed(ops)

    revert.revert(ops, task)
    ops.cancel(task)
    assert state(ops, task) == before and ops.store.task(task)["done_at"] == done_at
    assert ops.store.pending(task) == [] and completed(ops) == was
    assert was[0]["can_revert"] and ops.store.shipped(task)["id"] == q
    # Its folder and branch held only what was merged.
    assert not tree.exists() and ops.store.events(task, "kept") == []

    # The same after you approved the revert, whose pull request then never merges.
    revert.revert(ops, task)
    branch = ops.store.task(task)["branch"]
    sh("git", "worktree", "add", "-q", "-b", branch, str(tree), "origin/main", cwd=repo)
    revert_commit(tree, "origin/main")
    server.checks = "running"
    undo = ops.request_push(task, request(title="Revert: feat: login"))
    ops.approve(undo)
    ops.cancel(task)
    assert state(ops, task) == before and completed(ops) == was
    assert ops.store.item(undo)["state"] == "answered"
    assert ops.store.events(task, "kept") == []
    revert.revert(ops, task)
    assert "Revert: feat: login" not in told(ops, task)
    assert not ops.store.pr_open(task)


def test_the_agent_checks_a_push_that_was_still_open(ops, task, tree, server):
    """You marked the task done while its last pull request was still open."""
    ship(ops, task, tree, last=False)
    commit(tree, "extra")
    server.checks = "running"
    q = ops.request_push(task, request(title="feat: extra"))
    ops.approve(q)
    ops.done(task)
    revert.revert(ops, task)
    [line] = [x for x in told(ops, task).splitlines() if "feat: extra" in x]
    assert "Check whether it merged. If not, leave it out." in line
    assert not ops.store.pr_open(task)
    assert [i["title"] for i in revert.merged_pushes(ops, ops.store.task(task))] == ["feat: login"]
    assert ops.store.merges() == 1


def test_a_chat_that_is_gone_is_replaced(ops, task, tree, server, sup):
    ship(ops, task, tree)
    ops.runner.sessions["s1"] = SessionStatus.GONE
    revert.revert(ops, task)
    text = told(ops, task)
    sup.tick()
    rid, prompt, branch = ops.runner.started[-1]
    assert rid == "s2" and branch == ops.store.task(task)["branch"] and text in prompt


def test_a_task_in_the_cloud(world, monkeypatch):  # noqa: F811
    ops, store = world.ops, world.store
    world.start()
    world.end(world.push())
    host = SimpleNamespace(
        find_pr=lambda b: None, create_pr=lambda *a: "https://github.com/me/app/pull/1"
    )
    monkeypatch.setattr(forge, "forge_for", lambda p: host)
    [item] = store.open_items(world.task)
    ops.approve(item["id"])
    store.set("task", world.task, pr=json.dumps({"state": "merged", "checks": "passed"}))
    ops.done(world.task)
    turns = len(world.agent.runs)

    revert.revert(ops, world.task)
    world.watch.round()
    assert store.pending(world.task) == [] and len(world.agent.runs) == turns + 1
    text = world.agent.runs[-1]["text"]
    assert "taken back" in text and "`git merge origin/main`" in text and "switch -C" not in text
    assert not world.session["closed_at"]


def test_the_revert_can_be_pushed_over_a_branch_that_is_still_there(ops, task, tree, server):
    ship(ops, task, tree)
    revert.revert(ops, task)
    assert f"git merge -s ours origin/{ops.store.task(task)['branch']}" in told(ops, task)


@pytest.mark.parametrize("recorded", [True, False])
def test_a_fix_after_a_failed_pipeline_does_not_hide_the_first(ops, task, tree, server, recorded):
    server.after = "failed"
    first = ship(ops, task, tree)
    server.after = "passed"
    ship(ops, task, tree, "fix")
    assert ops.store.task(task)["state"] == "done"
    assert payload(ops, first)["over"]
    if not recorded:  # as an older version left it
        p = payload(ops, first)
        del p["over"]
        ops.store.set("item", first, payload=json.dumps(p))
    revert.revert(ops, task)
    lines = [x for x in told(ops, task).splitlines() if x.startswith("- app: feat")]
    assert ["fix" in lines[0], "login" in lines[1], len(lines)] == [True, True, 2]
    assert ("Check whether it merged" in lines[1]) is not recorded
    assert "Check whether" not in lines[0]
