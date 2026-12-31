"""One task that changes two repositories, with real repositories and remotes and a fake server."""

import json
import subprocess
import tomllib
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import sh
from test_push import out, request

from cabana import cli, config, forge, local, suite
from cabana.config import CabanaError, Project
from cabana.forge import JobLog, PrStatus
from cabana.supervisor import watch_prs
from cabana.web.app import view
from cabana.web.steps import steps_of


class Server:
    """Merges like GitHub: a squash on the remote's main, by someone else."""

    def __init__(self, tmp_path):
        self.tmp, self.prs, self.checks, self.after = tmp_path, {}, "passed", "passed"

    def of(self, project):
        host = Host()
        host.server, host.project = self, project
        return host


class Host:
    def find_pr(self, branch):
        found = [u for u, p in self.server.prs.items() if p["key"] == (self.project.name, branch)]
        return next((u for u in found if self.server.prs[u]["state"] == "open"), None)

    def create_pr(self, branch, base, title, body):
        url = f"https://example.com/{self.project.name}/pull/{len(self.server.prs) + 1}"
        self.server.prs[url] = {"key": (self.project.name, branch), "state": "open"}
        return url

    def update_pr(self, url, title, body):
        assert self.server.prs[url]["state"] == "open"

    def status(self, url):
        pr = self.server.prs[url]
        assert pr["key"][0] == self.project.name  # asked in the right repository
        checks = self.server.after if pr["state"] == "merged" else self.server.checks
        failed = [("test", f"{url}/checks")] if checks == "failed" else []
        at = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
        conflict = pr["state"] == "open" and self.conflicts(pr["key"][1])
        return PrStatus(pr["state"], "c", checks, at, failed, conflict=conflict, complete=True)

    def conflicts(self, branch):
        try:
            local.merge_tree(self.server.tmp / f"{self.project.name}.git", "main", branch)
        except local.Conflict:
            return True
        return False

    def merge(self, url, commit):
        name, branch = self.server.prs[url]["key"]
        clone = self.server.tmp / f"merge-{len(list(self.server.tmp.iterdir()))}"
        sh("git", "clone", "-q", str(self.server.tmp / f"{name}.git"), str(clone), cwd=clone.parent)
        assert out("git", "rev-parse", f"origin/{branch}", cwd=clone) == commit
        who = ("-c", "user.name=s", "-c", "user.email=s@example.com")
        sh("git", "merge", "--squash", f"origin/{branch}", cwd=clone)
        sh("git", *who, "commit", "-m", f"merged {branch}", cwd=clone)
        sh("git", "push", "origin", "main", cwd=clone)
        self.server.prs[url]["state"] = "merged"

    def failed_logs(self, name, url):
        return [JobLog(name, url, "boom")]


def remote(path, name, tmp_path):
    bare = tmp_path / f"{name}.git"
    sh("git", "init", "--bare", "-b", "main", str(bare), cwd=tmp_path)
    sh("git", "remote", "add", "origin", str(bare), cwd=path)
    sh("git", "push", "origin", "main", cwd=path)


@pytest.fixture
def other(ops, tmp_path):
    path = tmp_path / "api"
    path.mkdir()
    sh("git", "init", "-b", "main", cwd=path)
    for k, v in (("user.email", "t@example.com"), ("user.name", "t")):
        sh("git", "config", k, v, cwd=path)
    sh("git", "commit", "--allow-empty", "-m", "x", cwd=path)
    ops.cfg.projects["api"] = Project(name="api", path=path, runner_project="api")
    return path


@pytest.fixture
def tree(ops, task, repo, other, tmp_path):
    """The started task's own folder. No repository has a remote yet."""
    ops.start(task)
    path = tmp_path / "tree"
    sh("git", "worktree", "add", "-b", ops.store.task(task)["branch"], str(path), cwd=repo)
    return path


@pytest.fixture
def server(repo, other, tree, tmp_path, monkeypatch):
    remote(repo, "app", tmp_path)
    remote(other, "api", tmp_path)
    s = Server(tmp_path)
    monkeypatch.setattr(forge, "forge_for", s.of)
    return s


def folder(ops, task):
    return Path(ops.store.repos(task)[0]["folder"])


def commit(cwd, name, text="x\n"):
    (cwd / name).write_text(text)
    sh("git", "add", ".", cwd=cwd)
    sh("git", "commit", "-m", name, cwd=cwd)
    return out("git", "rev-parse", "HEAD", cwd=cwd)


def later(ops):
    """The approval is long ago, so no check can still appear."""
    at = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    ops.store.db.execute("UPDATE item SET answered_at = ? WHERE answered_at IS NOT NULL", (at,))


def follow(ops):
    later(ops)
    for _ in range(3):
        watch_prs(ops, {})


def test_opening_a_repository(ops, task, tree, server):
    ops.cfg.projects["api"] = replace(ops.cfg.projects["api"], setup=["echo x > ready.log"])
    said = ops.open_repo(task, "api")
    path = folder(ops, task)
    assert (path / "ready.log").exists() and str(path) in said and str(tree) in said
    branch = ops.store.task(task)["branch"]
    assert out("git", "branch", "--show-current", cwd=path) == branch
    assert ops.open_repo(task, "api") == said and len(ops.store.repos(task)) == 1
    with pytest.raises(CabanaError, match="own repository"):
        ops.open_repo(task, "app")
    with pytest.raises(CabanaError, match="Unknown project"):
        ops.open_repo(task, "nope")


def test_a_failed_setup_leaves_nothing(ops, task, tree, other, server):
    ops.cfg.projects["api"] = replace(ops.cfg.projects["api"], setup=["echo no; false"])
    with pytest.raises(CabanaError, match="api was not opened: `echo no; false` failed"):
        ops.open_repo(task, "api")
    assert ops.store.repos(task) == []
    assert out("git", "branch", "--format=%(refname:short)", cwd=other) == "main"
    ops.cfg.projects["api"] = replace(ops.cfg.projects["api"], setup=[])
    ops.open_repo(task, "api")


def test_a_task_in_the_cloud_has_one_repository(ops, task, tree, server):
    ops.store.set("task", task, cloud=1)
    with pytest.raises(CabanaError, match="one repository"):
        ops.open_repo(task, "api")


def test_both_repositories_one_after_another(ops, task, tree, other, server, sup, tmp_path):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    commit(tree, "page")
    q = ops.request_push(task, request(repo="api", last=False))
    [card] = view(ops, sup)["items"]
    assert (card["push"]["repo"], card["push"]["more"]) == ("api", True)
    assert ops.approve(q).startswith("https://example.com/api/")
    follow(ops)

    assert ops.store.task(task)["state"] == "active"
    [told] = ops.store.pending(task)
    assert "api is merged" in told["body"] and "now starts from the merged main" in told["body"]
    # The branch starts over, and is gone from the server.
    assert out("git", "log", "-1", "--format=%an", cwd=path) == "s"
    branch = ops.store.task(task)["branch"]
    assert out("git", "branch", "--list", branch, cwd=tmp_path / "api.git") == ""
    sup.tick()
    assert ops.runner.sent[-1][1] == told["body"]
    follow(ops)
    assert ops.store.pending(task) == []  # told once
    steps = [s["name"] for s in steps_of(ops, ops.store.task(task), [], "Working")]
    assert "Next part" in steps and "Make changes" not in steps

    # Back to the first one, on the same branch name.
    commit(path, "fix")
    ops.approve(ops.request_push(task, request(repo="api", last=False)))
    follow(ops)
    assert "api is merged" in ops.store.pending(task)[0]["body"]
    sup.tick()

    ops.approve(ops.request_push(task, request(repo="app", last=True)))
    follow(ops)
    t = ops.store.task(task)
    assert t["state"] == "done" and not path.exists() and ops.store.events(task, "kept") == []
    assert out("git", "branch", "--format=%(refname:short)", cwd=other) == "main"
    assert len([x for x in ops.store.links(task) if x["note"] == "PR"]) == 3
    files = out("git", "ls-tree", "--name-only", "main", cwd=tmp_path / "api.git").split()
    assert files == ["field", "fix"]


def test_a_failed_pipeline_after_the_merge_wakes_the_lead(ops, task, tree, server, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    ops.approve(ops.request_push(task, request(repo="api", last=True)))
    server.after = "failed"
    follow(ops)
    [told] = ops.store.pending(task)
    assert ops.store.open_items() == []
    for text in (f"In api, in {path}: your pull request was merged", "boom", "now starts from"):
        assert text in told["body"]
    sup.tick()
    follow(ops)
    assert ops.store.pending(task) == []
    server.after = "passed"
    commit(path, "fix")
    ops.approve(ops.request_push(task, request(repo="api", last=True)))
    follow(ops)
    assert ops.store.task(task)["state"] == "done"


def test_failed_checks_wake_the_lead_once_and_leave_the_merge_to_you(ops, task, tree, server, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    server.checks = "failed"
    url = ops.approve(ops.request_push(task, request(repo="api", last=False)))
    follow(ops)
    [told] = ops.store.pending(task)
    assert "The checks on your pull request failed" in told["body"].replace(
        "the checks", "The checks"
    )
    assert "`git merge origin/main`" in told["body"]
    sup.tick()
    follow(ops)
    assert ops.store.pending(task) == [] and ops.store.open_items() == []
    # A rerun passes while the lead works on it.
    server.checks = "passed"
    follow(ops)
    assert server.prs[url]["state"] == "open"
    assert [i["title"] for i in ops.store.open_items()] == ["feat: add login"]
    server.checks = "passed"
    commit(path, "fix")
    assert ops.approve(ops.request_push(task, request(repo="api", last=False))) == url
    follow(ops)
    assert server.prs[url]["state"] == "merged"


def test_what_a_request_must_say(ops, task, tree, server):
    commit(tree, "page")
    with pytest.raises(CabanaError, match="cabana repo T1 api"):
        ops.request_push(task, request(repo="api"))
    ops.open_repo(task, "api")
    with pytest.raises(CabanaError, match="repo must be one of app, api"):
        ops.request_push(task, request())
    with pytest.raises(CabanaError, match="last must be true if"):
        ops.request_push(task, request(repo="app"))
    path = folder(ops, task)
    commit(path, "field")
    with pytest.raises(CabanaError, match="api still has work"):
        ops.request_push(task, request(repo="app", last=True))
    (path / "loose").write_text("x")
    with pytest.raises(CabanaError, match="uncommitted work"):
        ops.request_push(task, request(repo="api", last=False))


def test_pull_requests_run_in_turn(ops, task, tree, server):
    ops.open_repo(task, "api")
    commit(folder(ops, task), "field")
    commit(tree, "page")
    url = ops.approve(ops.request_push(task, request(repo="api", last=False)))
    with pytest.raises(CabanaError, match="in api is still open"):
        ops.request_push(task, request(repo="app", last=False))
    server.prs[url]["state"] = "closed"
    ops.request_push(task, request(repo="app", last=False))


def test_more_can_follow_in_one_repository(ops, task, tree, server):
    commit(tree, "page")
    ops.approve(ops.request_push(task, request(last=False)))
    follow(ops)
    assert ops.store.task(task)["state"] == "active"
    assert "app is merged" in ops.store.pending(task)[0]["body"]


def test_checks_find_the_other_repository(ops, task, tree, server):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    commit(tree, "page")
    finds = {"api": "API_DIR"}
    app = replace(ops.cfg.projects["app"], test=['test -f "$API_DIR/field"'], finds=finds)
    ops.cfg.projects["app"] = app
    assert f"`API_DIR={path}`" in ops.open_repo(task, "api")
    q = ops.request_push(task, request(repo="app", last=False))
    assert suite.test_next(ops) and "Tests" in json.loads(ops.store.item(q)["payload"])["checks"]
    ops.cfg.projects["app"] = replace(app, finds={"api": "the path in x.json"})
    assert "How app finds api: the path in x.json" in ops.open_repo(task, "api")


def test_finds_is_read_and_checked(tmp_path):
    text = (config.REPO / "config.example.toml").read_text()
    text += '\n[projects.web]\npath = "/web"\nrunner_project = "web"\nfinds = {api = "API_DIR"}\n'
    assert config.parse(tmp_path, text).projects["web"].finds == {"api": "API_DIR"}
    with pytest.raises(CabanaError, match="web.finds must be text"):
        config.parse(tmp_path, text.replace('"API_DIR"}', "3}"))


def test_without_remotes(ops, task, tree, repo, other, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    commit(tree, "page")
    ops.approve(ops.request_push(task, request(repo="api", last=False)))
    assert ops.store.task(task)["state"] == "active"
    assert "api is merged. Your branch" in ops.store.pending(task)[0]["body"]
    main = out("git", "rev-parse", "main", cwd=other)
    assert out("git", "rev-parse", "HEAD", cwd=path) == main
    sup.tick()
    ops.approve(ops.request_push(task, request(repo="app", last=True)))
    assert ops.store.task(task)["state"] == "done" and not path.exists()
    assert out("git", "ls-tree", "--name-only", "main", cwd=repo) == "page"


def test_cancel_keeps_work_that_is_saved_nowhere_else(ops, task, tree, other, server):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    ops.cancel(task)
    assert path.exists() and "api was kept" in ops.store.events(task, "kept")[-1]["body"]


def test_a_half_finished_change_can_be_cancelled(ops, task, tree, server, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field")
    ops.approve(ops.request_push(task, request(repo="api", last=False)))
    follow(ops)
    assert view(ops, sup, task)["detail"]["merged"] is False
    ops.cancel(task)
    assert not path.exists()


def test_sub_agents_and_new_chats_know_the_folders(ops, task, tree, server):
    ops.open_repo(task, "api")
    ops.subagent(task, "builder", "the field", "Build it.", "s1")
    brief = ops.runner.briefs[-1][1]
    assert "The task changes several repositories" in brief and str(folder(ops, task)) in brief


def test_a_pull_request_you_merged_on_the_website_counts(ops, task, tree, server):
    ops.open_repo(task, "api")
    commit(folder(ops, task), "field")
    commit(tree, "page")
    url = ops.approve(ops.request_push(task, request(repo="api", last=False)))
    ops.done_step(task, "Waits for you to merge it.")  # so cabana no longer watches it
    server.prs[url]["state"] = "merged"
    q = ops.request_push(task, request(repo="app", last=True))
    assert ops.store.item(q)["state"] == "open"


def test_a_conflict_in_the_other_repository(ops, task, tree, other, server, sup):
    ops.open_repo(task, "api")
    path = folder(ops, task)
    commit(path, "field", "mine\n")
    url = ops.approve(ops.request_push(task, request(repo="api", last=False)))
    commit(other, "field", "theirs\n")  # someone else is faster
    sh("git", "push", "origin", "main", cwd=other)
    follow(ops)
    [card] = ops.store.open_items()
    assert card["title"] == "The pull request conflicts with main"
    assert ops.store.pending(task) == [] and server.prs[url]["state"] == "open"
    ops.resume(task)
    said = ops.runner.sent[-1][1]
    assert f"in api, in {path}, conflicts with main" in said
    assert "`git merge origin/main` there" in said

    sh("git", "fetch", "origin", cwd=path)
    with pytest.raises(subprocess.CalledProcessError):
        sh("git", "merge", "origin/main", cwd=path)
    commit(path, "field", "both\n")
    assert ops.approve(ops.request_push(task, request(repo="api", last=False))) == url
    follow(ops)
    assert server.prs[url]["state"] == "merged"
    assert "api is merged" in ops.store.pending(task)[0]["body"]
    assert (path / "field").read_text() == "both\n"


CONFIG = """
[projects.app]  # mine
path = "/app"
runner_project = "app"

[projects.api]
path = "/api"
runner_project = "api"
"""


@pytest.fixture
def saved(ops, task, tree, server):
    """The task has both repositories, and the config is a real file."""
    ops.open_repo(task, "api")
    path = ops.cfg.home / "config.toml"
    path.write_text((config.REPO / "config.example.toml").read_text() + CONFIG)
    return path


def test_the_lead_saves_how_one_finds_the_other(ops, task, saved, monkeypatch, capsys):
    assert f"cabana finds T{task} PROJECT OTHER HOW" in ops.open_repo(task, "api")
    before = saved.read_text()
    monkeypatch.setattr(cli, "BothRunners", lambda cfg: ops.runner)
    cli.run(cli.parser().parse_args(["finds", f"T{task}", "app", "api", "API_DIR"]))
    assert "recorded as D1" in capsys.readouterr().out
    line = '\nfinds = {api = "API_DIR"}\n'
    assert saved.read_text().replace(line, "\n") == before
    assert config.load(ops.cfg.home).projects["app"].finds == {"api": "API_DIR"}
    assert "`API_DIR`" in ops.store.points(task, "decided")[0]["text"]
    with pytest.raises(CabanaError, match="Only the user changes that"):
        ops.save_finds(task, "app", "api", "OTHER")


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (("app", "app", "X"), "two of this task"),
        (("app", "nope", "X"), "two of this task"),
        (("app", "api", "PATH"), "already set"),
        (("app", "api", " "), "one line"),
        (("app", "api", "a\nb"), "one line"),
        (("app", "api", "word " * 13), "at most 12"),
    ],
)
def test_what_cannot_be_saved(ops, task, saved, args, why):
    before = saved.read_text()
    with pytest.raises(CabanaError, match=why):
        ops.save_finds(task, *args)
    assert saved.read_text() == before


@pytest.mark.parametrize("table", ['finds = {web = "WEB"}', '\n[projects.app.finds]\nweb = "WEB"'])
@pytest.mark.parametrize("ends", ["\n", "\r\n"])
def test_saving_keeps_the_other_ones(table, ends):
    text = CONFIG.replace('runner_project = "app"\n', f'runner_project = "app"\n{table}\n')
    new = config.edited_finds(text.replace("\n", ends), "app", "api", 'the "x" file')
    assert tomllib.loads(new)["projects"]["app"]["finds"] == {"web": "WEB", "api": 'the "x" file'}
    assert "# mine" in new and new.count("\n") == new.count(ends)
