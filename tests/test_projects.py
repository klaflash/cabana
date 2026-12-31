"""Adding a project: what `origin` says, which repositories are offered, and what is refused."""

import io
import json
import os
import threading
from pathlib import Path

import pytest
from conftest import FakeRunner, sh
from fastapi.testclient import TestClient

from cabana import cli, config, forge, projects
from cabana.config import CabanaError
from cabana.ops import Ops
from cabana.runner.base import RunnerError
from cabana.store import Store
from cabana.supervisor import Supervisor
from cabana.web.app import create_app

HOST = "http://127.0.0.1:4317"
TOKEN = "ghp_SECRET"
# What the fake `ssh -G` knows. Real ssh repeats a name that is not in its config.
SSH = """#!/bin/sh
echo "$*" >> "{log}"
case "$3" in
  work) name=GitHub.com ;;
  corp) name=gitlab.corp.example ;;
  plain) name=git.corp.example ;;
  broken) exit 255 ;;
  *) name=$3 ;;
esac
echo "user git"
echo "hostname $name"
"""


@pytest.fixture(autouse=True)
def ssh_calls(tmp_path, monkeypatch):
    """No test reads your SSH or Git config, or your home folder."""
    folder, log = tmp_path / "bin", tmp_path / "ssh.log"
    folder.mkdir()
    (folder / "ssh").write_text(SSH.format(log=log))
    (folder / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    (tmp_path / "me").mkdir()
    return lambda: log.read_text().splitlines() if log.exists() else []


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("CABANA_HOME", str(tmp_path / "cabana-home"))
    monkeypatch.delenv("AO_SESSION_ID", raising=False)
    return config.load()


@pytest.fixture
def runner():
    return FakeRunner()


@pytest.fixture
def web(cfg, runner):
    sup = Supervisor(Ops(cfg, Store(cfg.home / "cabana.db"), runner))
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


def make(path: Path, origin=None, branch="main", commit=True) -> Path:
    path.mkdir(parents=True)
    sh("git", "init", "-b", branch, cwd=path)
    if commit:
        who = ("-c", "user.email=t@example.com", "-c", "user.name=t")
        sh("git", *who, "commit", "--allow-empty", "-m", "x", cwd=path)
    if origin:
        sh("git", "remote", "add", "origin", origin, cwd=path)
    return path


def saved(cfg) -> str:
    return (cfg.home / "config.toml").read_text()


# what `origin` says


@pytest.mark.parametrize(
    "origin, state, kind, host",
    [
        ("https://github.com/me/app.git", "found", "github", "github.com"),
        (f"https://me:{TOKEN}@github.com/me/app", "found", "github", "github.com"),
        (f"https://{TOKEN}@GitHub.com:443/me/app", "found", "github", "github.com"),
        ("git://github.com/me/app", "found", "github", "github.com"),
        ("git@github.com:me/app.git", "found", "github", "github.com"),
        ("github.com:me/app.git", "found", "github", "github.com"),
        ("ssh://git@ssh.github.com:443/me/app.git", "found", "github", "github.com"),
        ("git@altssh.gitlab.com:me/app.git", "found", "gitlab", "gitlab.com"),
        ("https://team.ghe.com/me/app", "found", "github", "team.ghe.com"),
        ("https://gitlab.corp.example:8443/me/app", "found", "gitlab", "gitlab.corp.example:8443"),
        ("ssh://git@gitlab.corp.example:2222/me/app", "found", "gitlab", "gitlab.corp.example"),
        ("https://code.known.example/me/app", "found", "gitlab", "code.known.example"),
        ("git@work:me/app", "found", "github", "github.com"),
        ("corp:me/app", "found", "gitlab", "gitlab.corp.example"),
        # unclear
        ("plain:me/app", "unclear", "", "git.corp.example"),
        ("git@git.corp.example:me/app", "unclear", "", "git.corp.example"),
        ("broken:me/app", "unclear", "", ""),
        ("nowhere:me/app", "unclear", "", ""),
        ("github:me/app", "unclear", "", ""),
        ("git@github.com-other:me/app", "unclear", "", ""),
        ("https://git.corp.example/me/app", "unclear", "", "git.corp.example"),
        (f"https://me:pa/{TOKEN}@github.com/me/app", "unclear", "", ""),
        (f"me:{TOKEN}@github.com:me/app", "unclear", "", ""),
        (f"https://github.com/me/app?private_token={TOKEN}", "unclear", "", ""),
        ("ext::sh -c x", "unclear", "", ""),
        ("-oProxyCommand=x:me/app", "unclear", "", ""),
        ("ssh://-oProxyCommand=x/me/app", "unclear", "", ""),
        # unusable
        ("/srv/git/app.git", "unusable", "", ""),
        ("../app.git", "unusable", "", ""),
        ("file:///srv/git/app.git", "unusable", "", ""),
    ],
)
def test_reading_origin(cfg, tmp_path, ssh_calls, origin, state, kind, host):
    known = make(tmp_path / "known")
    p = config.Project("known", known, "k", forge="gitlab", forge_host="code.known.example")
    config.append_project(cfg.home, p)
    cfg.reload()
    path = make(tmp_path / "app", origin if not origin.startswith("-") else "x")
    sh("git", "config", "remote.origin.url", origin, cwd=path)
    found = projects.check(cfg, path)["remote"]
    assert (found["state"], found["forge"], found["host"]) == (state, kind, host)
    assert bool(found["problem"]) == (state != "found")
    assert "SECRET" not in str(found) and "SECRET" not in repr(forge.origin(path))
    url = forge.repo_url(config.Project("app", path, "app"))
    assert "SECRET" not in str(url)
    assert not any("Proxy" in call for call in ssh_calls())


def test_only_ssh_addresses_ask_ssh(cfg, tmp_path, ssh_calls):
    projects.check(cfg, make(tmp_path / "a", "https://git.corp.example/me/app"))
    projects.check(cfg, make(tmp_path / "b", "git@github.com:me/app"))
    assert ssh_calls() == []
    projects.check(cfg, make(tmp_path / "c", "git@work:me/app"))
    assert ssh_calls() == ["-G -- work"]


def test_no_remote_and_no_origin(cfg, tmp_path):
    path = make(tmp_path / "app")
    assert projects.check(cfg, path)["remote"]["state"] == "none"
    sh("git", "remote", "add", "backup", f"https://me:{TOKEN}@github.com/me/app", cwd=path)
    remote = projects.check(cfg, path)["remote"]
    assert remote["state"] == "unusable" and "called origin" in remote["problem"]
    assert "SECRET" not in str(remote)


# what the dialog fills in


def test_name_base_and_path(cfg, tmp_path):
    path = make(tmp_path / "me/Repos/my app.js", branch="trunk")
    out = projects.check(cfg, "~/Repos/my app.js")
    assert (out["name"], out["base"]) == ("my-app-js", "trunk")
    assert out["path"] == "~/Repos/my app.js"
    sh("git", "branch", "master", cwd=path)
    assert projects.check(cfg, path)["base"] == "master"
    sh("git", "branch", "main", cwd=path)
    assert projects.check(cfg, path)["base"] == "main"
    sh("git", "update-ref", "refs/remotes/origin/develop", "HEAD", cwd=path)
    head = ("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    sh("git", *head, cwd=path)
    assert projects.check(cfg, path)["base"] == "develop"


@pytest.mark.parametrize("given", ["", "app", "./app", "~nosuchuser/x", "/no/such", "/x\0y"])
def test_a_path_that_is_not_a_repository(web, given):
    r = web.post("/api/projects/check", json={"path": given})
    assert r.status_code == 409 and ("full path" in str(r.json()) or "not a Git" in str(r.json()))


def test_a_file_and_an_unreadable_folder(cfg, tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(CabanaError, match="not a Git repository"):
        projects.check(cfg, tmp_path / "file")
    path = make(tmp_path / "app")
    path.chmod(0)
    try:
        with pytest.raises(CabanaError, match="Files and Folders"):
            projects.check(cfg, path)
    finally:
        path.chmod(0o755)


# nearby


def test_nearby(cfg, runner, tmp_path):
    root = tmp_path / "code"
    app = make(root / "app")
    projects.add(cfg, runner, app, "app", "main")
    for name in ("Beta", "alpha", ".hidden", "deep/inside"):
        make(root / name)
    (root / "plain").mkdir()
    (root / "file").write_text("")
    (root / "link").symlink_to(make(tmp_path / "elsewhere/linked"))
    sh("git", "worktree", "add", str(root / "tree"), cwd=app)
    assert [r["name"] for r in projects.nearby(cfg)] == ["alpha", "Beta"]
    assert projects.nearby(cfg)[0]["path"] == str(root / "alpha")
    root.chmod(0)
    try:
        assert projects.nearby(cfg) == []
    finally:
        root.chmod(0o755)


def test_nearby_reads_a_limited_number_of_entries(cfg, tmp_path, monkeypatch):
    for name in "abcd":
        make(tmp_path / "me/Repos" / name)
    monkeypatch.setattr(projects, "MOST_ENTRIES", 3)
    assert len(projects.nearby(cfg)) == 3


def test_nearby_without_projects_never_lists_the_home_folder(cfg, runner, tmp_path):
    home = tmp_path / "me"
    make(home / "Repos/one")
    make(home / "private")
    assert projects.nearby(cfg) == [{"name": "one", "path": "~/Repos/one"}]  # once, on any disk
    projects.add(cfg, runner, make(home / "app"), "app", "main")
    assert [r["name"] for r in projects.nearby(cfg)] == ["one"]


# adding


def test_add_from_the_page(web, cfg, runner, tmp_path):
    path = make(tmp_path / "me/Repos/app", f"https://me:{TOKEN}@github.com/me/app")
    assert web.get("/api/repositories").json() == [{"name": "app", "path": "~/Repos/app"}]
    found = web.post("/api/projects/check", json={"path": "~/Repos/app"})
    assert found.json()["remote"]["host"] == "github.com"
    body = {"path": "~/Repos/app", "name": "app", "base": "main", "setup": ["npm ci", " "]}
    r = web.post("/api/projects", json=body)
    assert r.json()["projects"] == ["app"]
    assert runner.registered == [("app", "cursor")]
    [p] = config.load().projects.values()
    assert (p.path, p.runner_project, p.base) == (path.resolve(), "app", "main")
    assert (p.forge, p.forge_host, p.setup, p.test) == ("github", "github.com", ["npm ci"], [])
    assert "SECRET" not in found.text + r.text + saved(cfg)
    assert web.get("/api/repositories").json() == []


@pytest.mark.parametrize("path", ["/api/projects", "/api/projects/check"])
def test_other_sites_cannot_check_or_add(web, runner, tmp_path, path):
    body = {"path": str(make(tmp_path / "app")), "name": "app", "base": "main"}
    r = web.post(path, json=body, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and runner.registered == []


def test_what_is_refused_never_reaches_the_runner(cfg, runner, tmp_path):
    app = make(tmp_path / "app")
    projects.add(cfg, runner, app, "app", "main")
    sh("git", "worktree", "add", str(tmp_path / "tree"), cwd=app)
    runner.registered.clear()
    before = saved(cfg)
    new = make(tmp_path / "new", "https://git.corp.example/me/new")
    gone = make(tmp_path / "gone", "/srv/git/x.git")
    empty = make(tmp_path / "empty", commit=False)
    old = make(tmp_path / "old", branch="master")
    leak = f"https://me:{TOKEN}@github.com"
    for path, name, base, kind, host, why in [
        (new, "a b", "main", "github", "", "letters"),
        (new, "", "main", "github", "", "letters"),
        (new, "app", "main", "github", "", "already exists"),
        (app, "other", "main", "", "", "Already added as app"),
        (tmp_path / "tree", "other", "main", "", "", "Already added as app"),
        (new, "new", "nope", "github", "", "no branch 'nope'.*looks like main"),
        (new, "new", "", "github", "", "no branch"),
        (old, "old", "main", "", "", "no branch 'main'.*looks like master"),
        (empty, "empty", "main", "", "", "no branch 'main'"),
        (new, "new", "main", "github", leak, "plain name"),
        (new, "new", "main", "github", "-x", "plain name"),
        (new, "new", "main", "", "", "git.corp.example.*--forge and --forge-host"),
        (gone, "gone", "main", "", "", "not on a server.*--forge"),
    ]:
        with pytest.raises(CabanaError, match=why) as e:
            projects.add(cfg, runner, path, name, base, kind, host)
        assert "SECRET" not in str(e.value)
    assert runner.registered == [] and saved(cfg) == before


def test_a_branch_that_is_only_on_the_remote(cfg, runner, tmp_path):
    path = make(tmp_path / "app", "https://github.com/me/app", branch="work")
    sh("git", "update-ref", "refs/remotes/origin/main", "HEAD", cwd=path)
    projects.add(cfg, runner, path, "app", "main")
    assert cfg.projects["app"].base == "main"


def test_two_adds_at_once_register_once(cfg, runner, tmp_path):
    path, errors = make(tmp_path / "app"), []
    start = threading.Barrier(2)

    def add(name):
        own = config.load()  # like the page and the CLI, in their own processes
        start.wait()
        try:
            projects.add(own, runner, path, name, "main")
        except CabanaError as e:
            errors.append(str(e))

    threads = [threading.Thread(target=add, args=(n,)) for n in ("one", "two")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    [name] = config.load().projects
    assert errors == [f"Already added as {name}."] and len(runner.registered) == 1


def test_a_runner_that_is_down_saves_nothing_and_a_retry_works(cfg, runner, tmp_path):
    path, before = make(tmp_path / "app"), saved(cfg)
    runner.down = True
    with pytest.raises(CabanaError, match="ao is down"):
        projects.add(cfg, runner, path, "app", "main")
    assert saved(cfg) == before and not cfg.projects
    runner.down = False
    projects.add(cfg, runner, path, "app", "main")
    assert list(cfg.projects) == ["app"]


@pytest.mark.parametrize("said", [f"https://me:{TOKEN}@github.com/x", f"RET{TOKEN}@github.com/x"])
def test_a_runner_error_never_shows_a_token(web, cfg, runner, tmp_path, monkeypatch, said):
    path = make(tmp_path / "app")

    def fail(*a):
        raise RunnerError(f"ao project: cannot read {said} now")

    register = runner.register
    monkeypatch.setattr(runner, "register", fail)
    r = web.post("/api/projects", json={"path": str(path), "name": "app", "base": "main"})
    assert r.status_code == 409
    assert r.json()["detail"] == "ao project: cannot read github.com/x now"
    monkeypatch.setattr(runner, "register", register)
    projects.add(cfg, runner, path, "app", "main")
    monkeypatch.setattr(runner, "register", fail)
    with pytest.raises(CabanaError) as e:  # logged by `cabana serve`
        Supervisor(Ops(cfg, Store(cfg.home / "cabana.db"), runner)).refresh()
    assert "agent not applied" in str(e.value) and "SECRET" not in str(e.value)


def test_adding_keeps_the_rest_of_the_config_file(cfg, tmp_path):
    before = "# mine\n" + saved(cfg).rstrip("\n")  # no line end
    (cfg.home / "config.toml").write_text(before)
    config.append_project(cfg.home, config.Project("one", tmp_path, "one"))
    assert saved(cfg).startswith(before + "\n[projects.one]\n")
    with pytest.raises(CabanaError, match="already exists"):
        config.append_project(cfg.home, config.Project("one", tmp_path, "one"))
    assert list(config.load().projects) == ["one"]


# the command


@pytest.fixture
def cabana(cfg, runner, monkeypatch):
    monkeypatch.setattr(cli, "BothRunners", lambda cfg: runner)

    def run(*args):
        cli.run(cli.parser().parse_args(["project", "add", *map(str, args)]))
        return config.load().projects[args[0]]

    return run


def test_every_option_of_the_command(cabana, tmp_path, monkeypatch, capsys):
    make(tmp_path / "app", "https://git.corp.example/me/app", branch="dev")
    monkeypatch.chdir(tmp_path)
    p = cabana(
        *("app", "app", "--base", "dev", "--forge", "gitlab", "--forge-host", "git.corp.example"),
        *("--test", "a", "--test", "b", "--lint", "c", "--setup", "d"),
    )
    assert (p.path, p.base) == ((tmp_path / "app").resolve(), "dev")
    assert (p.forge, p.forge_host) == ("gitlab", "git.corp.example")
    assert (p.test, p.lint, p.setup) == (["a", "b"], ["c"], ["d"])
    assert capsys.readouterr().out == "Added app.\n"


@pytest.mark.parametrize(
    "origin, options, kind, host",
    [
        ("git@corp:me/app", [], "gitlab", "gitlab.corp.example"),
        ("git@corp:me/app", ["--forge-host", "github.com"], "github", "github.com"),
        ("https://git.corp.example/a/b", ["--forge", "gitlab"], "gitlab", "git.corp.example"),
        ("nowhere:me/app", ["--forge-host", "gitlab.x.example"], "gitlab", "gitlab.x.example"),
        (None, ["--forge-host", "gitlab.com"], "gitlab", "gitlab.com"),
        (None, ["--forge", "gitlab"], "gitlab", "gitlab.com"),
        (None, [], "github", "github.com"),
    ],
)
def test_an_option_wins_over_origin(cabana, tmp_path, origin, options, kind, host):
    p = cabana("app", make(tmp_path / "app", origin), *options)
    assert (p.forge, p.forge_host) == (kind, host)


@pytest.mark.parametrize(
    "origin, options, why",
    [
        ("https://git.corp.example/a/b", ["--forge-host", "git.corp.example"], "Set --forge too"),
        ("https://github.com/a/b", ["--forge-host", "x.example"], "Set --forge too"),
        ("https://github.com/a/b", ["--forge", "gitlab"], "looks like github, not gitlab"),
        ("nowhere:me/app", ["--forge", "gitlab"], "Set --forge-host too"),
        ("/srv/git/app.git", ["--forge", "github"], "Set --forge-host too"),
    ],
)
def test_one_option_never_guesses_the_other(cabana, runner, tmp_path, origin, options, why):
    with pytest.raises(CabanaError, match=why):
        cabana("app", make(tmp_path / "app", origin), *options)
    assert runner.registered == []


@pytest.mark.parametrize(
    "address", [f"https://me:{TOKEN}@github.com/me/app", f"me:{TOKEN}@github.com:me/app"]
)
def test_an_address_as_the_path_is_not_repeated(cabana, address):
    with pytest.raises(CabanaError, match="does not clone") as e:
        cabana("app", address)
    assert "SECRET" not in str(e.value)


def test_sync_never_shows_a_token(cabana, cfg, runner, tmp_path, monkeypatch):
    cabana("app", make(tmp_path / "app"))

    def fail(*a):
        raise RunnerError(f"no https://me:{TOKEN}@h.example/x or https://h.example/x?t={TOKEN} now")

    monkeypatch.setattr(runner, "register", fail)
    with pytest.raises(CabanaError) as e:
        cli.sync(config.load())
    assert str(e.value) == "no h.example/x or https://h.example/x now"


def test_a_folder_name_with_a_control_character(cabana, tmp_path):
    path = make(tmp_path / "a\x7fb")
    assert cabana("app", path).path == path.resolve()


def test_the_command_is_not_for_agents(cabana, runner, tmp_path, monkeypatch):
    monkeypatch.setenv("AO_SESSION_ID", "s1")
    with pytest.raises(CabanaError, match="for the user"):
        cabana("app", make(tmp_path / "app"))
    assert runner.registered == []


# an agent asks for one


@pytest.fixture
def lead(cfg, runner, tmp_path):
    """A task in a project, and a repository beside it that is not one."""
    projects.add(cfg, runner, make(tmp_path / "code/app"), "app", "main")
    make(tmp_path / "code/api", "https://github.com/me/api.git", branch="trunk")
    ops = Ops(cfg, Store(cfg.home / "cabana.db"), runner)
    task = ops.store.new_task("Show streaks", "app", name="Streaks")
    ops.start(task)
    return ops, task


def wanted(tmp_path, **changes) -> str:
    q = {
        "path": str(tmp_path / "code/api"),
        "why": "The API must return the streak.",
        "setup": ["npm ci"],
        "test": ["npm test", "echo `date`"],
        "lint": [],
        "summary": "Cards are ready.",
    }
    return json.dumps(q | changes)


def test_an_agent_asks_to_add_a_repository(lead, runner, tmp_path):
    ops, task = lead
    q = ops.request_project(task, wanted(tmp_path))
    item = ops.store.item(q)
    assert (item["kind"], item["title"]) == ("decision", "Add api to cabana?")
    assert item["brief"].startswith("The API must return the streak.\n\n- Folder: `")
    assert "- Base branch: `trunk`\n- Remote: GitHub on github.com\n" in item["brief"]
    assert (
        "- Setup: `npm ci`\n- Tests: `npm test`, `` echo `date` ``\n- Lint: None" in item["brief"]
    )
    assert "api" not in ops.cfg.projects  # nothing happens until you answer
    ops.answer(q, "a")
    p = ops.cfg.project("api")
    assert (p.base, p.forge_host) == ("trunk", "github.com")
    assert (p.setup, p.test, p.lint) == (["npm ci"], ["npm test", "echo `date`"], [])
    assert "api" in [name for name, _ in runner.registered]
    [m] = ops.store.pending(task)
    assert f"`cabana repo T{task} api`" in m["body"]


@pytest.mark.parametrize("said", ["b", "Yes, but not now", "a. Something else"])
def test_only_the_add_option_adds_the_repository(lead, tmp_path, said):
    ops, task = lead
    q = ops.request_project(task, wanted(tmp_path))
    ops.answer(q, said)
    assert "api" not in ops.cfg.projects
    assert "is now the project" not in ops.store.pending(task)[0]["body"]


def test_an_agent_cannot_approve_its_own_repository(lead, tmp_path, monkeypatch, capsys):
    ops, task = lead
    monkeypatch.setenv("AO_SESSION_ID", ops.store.session(task)["runner_id"])
    monkeypatch.setattr("sys.stdin", io.StringIO(wanted(tmp_path)))
    cli.run(cli.parser().parse_args(["request-project", f"T{task}"]))
    assert "Asked Q1" in capsys.readouterr().out
    for command in ("answer", "answered"):
        with pytest.raises(CabanaError, match="for the user|answer it in cabana"):
            cli.run(cli.parser().parse_args([command, "Q1", "a"]))
    assert ops.store.item(1)["state"] == "open" and "[projects.api]" not in saved(ops.cfg)


def test_a_repository_that_cannot_be_added_keeps_the_card(lead, runner, tmp_path):
    ops, task = lead
    q = ops.request_project(task, wanted(tmp_path))
    runner.down = True
    with pytest.raises(CabanaError, match="ao is down"):
        ops.answer(q, "a")
    assert ops.store.item(q)["state"] == "open" and not ops.store.pending(task)
    runner.down = False
    projects.add(ops.cfg, runner, tmp_path / "code/api", "backend", "trunk")  # by yourself
    ops.answer(q, "a")
    assert f"`cabana repo T{task} backend`" in ops.store.pending(task)[0]["body"]


def test_the_page_adds_the_repository(lead, tmp_path):
    ops, task = lead
    q = ops.request_project(task, wanted(tmp_path))
    page = TestClient(create_app(Supervisor(ops)), base_url=HOST, headers={"Origin": HOST})
    out = page.post(f"/api/items/{q}/answer", json={"option": "a", "text": "Go"})
    assert out.status_code == 200 and "api" in out.json()["projects"]
    assert "Go" in ops.store.item(q)["answer"]


@pytest.mark.parametrize(
    "changes, why",
    [
        ({"path": "code/api"}, "full path"),
        ({"path": "/nope"}, "not a Git repository"),
        ({"why": "word " * 41}, "41 words"),
        ({"why": "a\u202eb"}, "plain text"),
        ({"test": "npm test"}, "list of one-line commands"),
        ({"test": ["true\nrm x"]}, "list of one-line commands"),
        ({"setup": None}, "list of one-line commands"),
        ({"summary": " "}, "summary is empty"),
        ({"name": "app"}, "Another project is called app"),
        ({"name": "a b"}, "letters, digits"),
    ],
)
def test_a_bad_request_for_a_repository_saves_nothing(lead, tmp_path, changes, why):
    ops, task = lead
    with pytest.raises(CabanaError, match=why):
        ops.request_project(task, wanted(tmp_path, **changes))
    assert ops.store.open_items() == []


def test_a_request_needs_a_repository_that_cabana_can_push(lead, tmp_path):
    ops, task = lead
    with pytest.raises(CabanaError, match="Already added as app"):
        ops.request_project(task, wanted(tmp_path, path=str(tmp_path / "code/app")))
    odd = make(tmp_path / "code/odd", "https://git.example.org/me/odd.git")
    with pytest.raises(CabanaError, match="Ask the user to add"):
        ops.request_project(task, wanted(tmp_path, path=str(odd)))
    ops.request_project(task, wanted(tmp_path))
    with pytest.raises(CabanaError, match="already has an open question"):
        ops.request_project(task, wanted(tmp_path))
