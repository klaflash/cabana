"""cabana on a server that hosts it for someone else: its page, and projects without a folder."""

import socket
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cabana import cloud, config, forge, projects, supervisor
from cabana.config import NOWHERE, CabanaError, Project
from cabana.hosted import Site
from cabana.ops import Ops
from cabana.runner.cursor_cloud import CursorCloud, KeyRefused
from cabana.supervisor import Supervisor
from cabana.web.app import create_app

SITE = "https://app.example.com"


class Claude(CursorCloud):
    agent, label, key_page = "claude-code", "Claude", "[account page](/account)"

    def __init__(self, key="k"):
        super().__init__(lambda: key)


class Server:
    branches = ("main", "dev")

    def __init__(self, project=None):
        pass

    def tip(self, branch):
        return "c" * 40 if branch in self.branches else None


@pytest.fixture
def hosted(ops, monkeypatch):
    monkeypatch.setattr(forge, "forge_for", Server)
    ops.cfg.home.mkdir(exist_ok=True)
    p = Project("app", NOWHERE, repo="me/app", forge_host="github.com")
    ops.cfg.now = replace(ops.cfg.now, projects={"app": p})
    return Ops(ops.cfg, ops.store, ops.runner, Claude(), pipeline=object())


@pytest.fixture
def web(hosted):
    sup = Supervisor(hosted, site=Site(SITE))
    return TestClient(create_app(sup), base_url=SITE, headers={"Origin": SITE})


CLOSED = [
    ("GET", "/api/models/cursor"),
    ("GET", "/api/repositories"),
    ("GET", "/api/repositories/remote"),
    ("POST", "/api/repositories/clone"),
    ("GET", "/api/setup"),
    ("GET", "/api/setup/jobs"),
    ("POST", "/api/setup/agent/cursor"),
    ("POST", "/api/setup/github"),
    ("POST", "/api/setup/gitlab"),
    ("POST", "/api/setup/cloud"),
    ("POST", "/api/setup/cloud/remove"),
    ("POST", "/api/setup/cancel/github"),
    ("POST", "/api/setup/git"),
    ("POST", "/api/setup/notifications"),
    ("POST", "/api/setup/orchestrator"),
    ("POST", "/api/projects/check"),
    ("POST", "/api/projects"),
    ("POST", "/api/settings/project"),
    ("GET", "/api/version"),
    ("POST", "/api/settings/workflows/open"),
    ("GET", "/api/phone"),
    ("POST", "/api/phone/on"),
    ("POST", "/api/phone/off"),
]


@pytest.mark.parametrize("method, path", CLOSED)
def test_what_reaches_this_computer_is_closed(web, method, path):
    assert web.request(method, path, json={} if method == "POST" else None).status_code == 404


def test_only_the_site_is_answered(web):
    assert web.get("/").status_code == 200
    for host in ("127.0.0.1:4317", "localhost:4317", "evil.example"):
        assert web.get("/", headers={"Host": host}).status_code == 403
    new = {"title": "x", "project": ""}
    for origin in ("http://app.example.com", "https://evil.example", "null", ""):
        assert web.post("/api/tasks", json=new, headers={"Origin": origin}).status_code == 403
    assert web.post("/api/tasks", json=new).status_code == 200


def test_every_task_runs_in_the_cloud_on_its_agent(web, hosted):
    said = web.post("/api/tasks", json={"title": "Fix it", "project": "app", "cloud": False}).json()
    t = hosted.store.task(said["created"])
    assert t["cloud"]
    assert hosted.lead(t)["agent"] == "claude-code"
    assert hosted._setup(t).harness == "claude-code"
    assert said["agents"] == {"claude-code": "Claude"}
    assert said["cloud_agent"] == {"id": "claude-code", "label": "Claude"}
    assert said["hosted"]["login"] == "/login"
    with pytest.raises(CabanaError, match="runs on Claude"):
        hosted.pick_lead(t["id"], "cursor", "m")


def test_settings_change_only_the_cloud(web, hosted):
    (hosted.cfg.home / "config.toml").write_text(
        (config.REPO / "config.example.toml").read_text().split("\n[projects.")[0]
    )
    hosted.cfg.reload()
    before = hosted.cfg.now
    models = {k: "claude-opus-5-6@low" for k in config.CLOUD}
    sent = {"agent": "codex", "quick": {"codex": "x"}, "cloud": models}
    assert web.post("/api/settings", json=sent).status_code == 200
    now = hosted.cfg.now
    assert now.cloud == models
    assert (now.harness, now.models, now.quick) == (before.harness, before.models, before.quick)


def test_the_local_page_is_not_hosted(sup):
    here = "http://127.0.0.1:4317"
    web = TestClient(create_app(sup), base_url=here, headers={"Origin": here})
    said = web.post("/api/tasks", json={"title": "x", "project": ""}).json()
    assert said["hosted"] is None and said["cloud_agent"]["label"] == "Cursor"
    assert not sup.store.task(said["created"])["cloud"]
    assert web.get("/api/setup/jobs").status_code == 200


def test_messages_name_the_cloud(hosted):
    watch = cloud.Watch(hosted)
    task = hosted.store.new_task("x", "app", cloud=True)
    watch._ask_for_key(task, str(KeyRefused("No.")))
    [card] = hosted.store.open_items()
    assert card["title"] == "Claude needs a new API key"
    assert "[account page](/account)" in card["brief"]
    with pytest.raises(CabanaError, match="Connect Claude's cloud on the account page first"):
        cloud.ready(Ops(hosted.cfg, hosted.store, hosted.runner, Claude(None)), "app")


def test_the_cloud_is_not_asked_about_access_it_gets_from_us(hosted, monkeypatch):
    def refuse():
        raise AssertionError("asked")

    monkeypatch.setattr(hosted.cloud, "repositories", refuse)
    monkeypatch.setattr(forge, "repo_url", lambda p: "https://github.com/me/app")
    assert cloud.Checks(hosted).round() == {"app": {"problem": None, "warnings": []}}


def test_serve_uses_what_the_host_gives(hosted, monkeypatch):
    used = {}

    class Stop(Exception):
        pass

    def no_loop(*args):
        pass

    def watch(ops, updates=True):
        used["updates"] = updates

    for name in ("test_loop", "cloud_loop", "start_loop", "check_loop"):
        monkeypatch.setattr(supervisor, name, no_loop)
    monkeypatch.setattr(supervisor, "watch_loop", watch)
    monkeypatch.setattr("cabana.web.app.run", lambda sup, sock: used.update(sup=sup, sock=sock))

    def stop(*_):
        raise Stop

    monkeypatch.setattr(supervisor.time, "sleep", stop)
    with socket.socket(socket.AF_UNIX) as sock, pytest.raises(Stop):
        supervisor.serve(hosted, sock, print, Site(SITE))
    assert used["sock"] is sock and used["updates"] is False
    assert used["sup"].notify is print and used["sup"].site.address == SITE


# projects that have only `repo`


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(forge, "forge_for", Server)
    monkeypatch.setenv("CABANA_HOME", str(tmp_path / "away"))
    return config.load()


def away(**kw) -> Project:
    return Project(**{"name": "app", "path": Path(), "repo": "me/app", "test": ["t", " "]} | kw)


def test_a_project_with_only_a_repo_is_added_and_changed(cfg):
    projects.add_away(cfg, away(forge="gitlab", forge_host="gitlab.com"))
    p = config.load(cfg.home).projects["app"]
    assert (p.repo, p.path, p.test, p.forge) == ("me/app", NOWHERE, ["t"], "gitlab")
    assert "path" not in (cfg.home / "config.toml").read_text().split("[projects.app]")[1]
    projects.change_away(cfg, replace(p, base="dev", test=[], lint=["l"], setup=["s"]))
    p = config.load(cfg.home).projects["app"]
    assert (p.base, p.test, p.lint, p.setup) == ("dev", [], ["l"], ["s"])


@pytest.mark.parametrize(
    "change, why",
    [
        ({"repo": "app"}, "owner/name"),
        ({"repo": "me/../x y"}, "owner/name"),
        ({"base": "nope"}, "no branch 'nope'"),
        ({"name": "a b"}, "letters"),
        ({"name": "app"}, "already exists"),
        ({"repo": "ME/one"}, "Already added as app"),
    ],
)
def test_such_a_project_is_refused(cfg, change, why):
    projects.add_away(cfg, away(repo="me/one"))
    with pytest.raises(CabanaError, match=why):
        projects.add_away(cfg, away(**{"name": "two"} | change))
    assert list(config.load(cfg.home).projects) == ["app"]


def test_a_local_project_keeps_its_folder(cfg, tmp_path):
    config.append_project(cfg.home, Project("here", tmp_path))
    cfg.reload()
    with pytest.raises(CabanaError, match="has a folder"):
        projects.change_away(cfg, cfg.projects["here"])
