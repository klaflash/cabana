"""Changing agents and models while cabana runs: the config file, the supervisor and the API."""

import stat
import threading
import tomllib

import pytest
from fastapi.testclient import TestClient
from test_cabana import ao  # noqa: F401

from cabana import config
from cabana.config import ROLES, CabanaError, Project
from cabana.runner.base import Model, RunnerError
from cabana.supervisor import Supervisor, attempt
from cabana.web.app import create_app

HOST = "http://127.0.0.1:4317"
BASE = """\
# my computer
[server]
port = 4317  # the UI

[runner]
harness = "cursor"   # the agent
mode = "chat"

[models]  # exact IDs
lead   = "c-lead"  # small
cheap  = "c-cheap"
strong = "c-strong"
# checks the work
review = "c-review"

[projects.plain]  # no models
path = "/x/plain"
runner_project = "plain"
setup = [
  "npm ci",  # slow
]

[projects.inline]
path = "/x/inline"
runner_project = "inline"
harness = "claude-code"  # mine
models = {lead = "a@low", cheap = "b", strong = "c", review = "d"}  # all four

[projects.table]
path = "/x/table"
runner_project = "table"

# a table of its own
[projects.table.models]
lead = "t-lead"  # only this one

[projects.last]
path = "/x/last"
runner_project = "last"
harness = "cursor"
"""
NEW = {r: f"n-{r}@high" for r in ROLES}


@pytest.fixture
def home(tmp_path):
    folder = tmp_path / "home"
    folder.mkdir(exist_ok=True)
    (folder / "config.toml").write_text(BASE)
    return folder


@pytest.fixture
def live(home, ops):
    """`ops` with its settings from the file."""
    ops.cfg.reload()
    return ops


@pytest.fixture
def web(live, sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


def raw(home):
    return tomllib.loads((home / "config.toml").read_text())


def comments(text):
    return [line.partition("#")[2] for line in text.splitlines() if "#" in line]


@pytest.mark.parametrize("name", ["plain", "inline", "table", "last"])
def test_a_project_save_keeps_everything_else(home, name):
    want = raw(home)
    want["projects"][name] |= {"harness": "claude-code", "models": NEW}
    config.save_models(home, name, "claude-code", NEW)
    assert raw(home) == want
    assert comments((home / "config.toml").read_text()) == comments(BASE)


@pytest.mark.parametrize("name", ["plain", "inline", "table", "last"])
def test_back_to_the_global_settings(home, name):
    want = raw(home)
    for key in ("harness", "models"):
        want["projects"][name].pop(key, None)
    if name == "inline":  # the only one on Claude Code, and a task may still be on it
        models = {"lead": "a@low", "cheap": "b", "strong": "c", "review": "d"}
        want["agents"] = {"claude-code": models}
    config.save_models(home, name, None, None)
    assert raw(home) == want
    assert config.load(home).models_for(name) == want["models"]
    assert "# a table of its own" in (home / "config.toml").read_text()


def test_new_global_models_change_only_their_lines(home):
    config.save_all(home, "cursor", {"cursor": NEW})
    want = BASE
    for r in ROLES:
        want = want.replace(f'"c-{r}"', f'"n-{r}@high"')
    assert (home / "config.toml").read_text() == want
    # A project that replaces one model follows the rest.
    assert config.load(home).models_for("table") == NEW | {"lead": "t-lead"}


def test_a_new_global_agent_leaves_projects_that_rely_on_the_old_one(home):
    before = config.load(home)
    config.save_all(home, "claude-code", {"claude-code": NEW})
    after = config.load(home)
    assert (after.harness, after.models) == ("claude-code", NEW)
    for name in ("table", "last", "inline"):  # some models, an agent without models, both
        assert after.project(name) == before.project(name)
    assert after.harness_for("plain") == "claude-code" and after.models_for("plain") == NEW
    assert comments((home / "config.toml").read_text()) == comments(BASE)


def test_standard_models_of_another_agent(home):
    want = raw(home)
    config.save_all(home, "cursor", {"claude-code": NEW})
    assert raw(home) == want | {"agents": {"claude-code": NEW}}
    assert comments((home / "config.toml").read_text()) == comments(BASE)
    now = config.load(home).now
    assert now.models_on("claude-code", "plain") == NEW
    assert now.project("plain", "claude-code").models == NEW
    assert now.models_on("claude-code", "inline")["lead"] == "a@low"  # its own come first
    config.save_all(home, "cursor", {"claude-code": NEW | {"lead": "x"}})
    assert config.load(home).models_on("claude-code", "plain")["lead"] == "x"
    with pytest.raises(CabanaError, match="Unknown agent"):
        config.save_all(home, "cursor", {"nope": NEW})
    with pytest.raises(CabanaError, match="Unknown agent"):
        config.save_all(home, "nope", {"nope": NEW})


def test_claude_and_codex_have_models_until_you_set_them(home):
    path = home / "config.toml"
    path.write_text(path.read_text().split("[projects.")[0])
    cfg = config.load(home)
    for agent in ("claude-code", "codex"):
        assert cfg.models_on(agent) == config.STANDARD[agent]
        config.save_all(home, "cursor", {agent: NEW})
        assert config.load(home).models_on(agent) == NEW


def test_an_old_agent_keeps_its_models_for_tasks_still_on_it(home):
    before = config.load(home)
    config.save_all(home, "claude-code", {"claude-code": NEW})
    assert config.load(home).models_on("cursor", "plain") == before.models


def test_the_default_agent_changes_without_any_models(home):
    """Each agent keeps its own, however often you switch."""
    before = config.load(home)
    claude = before.models_on("claude-code")
    config.save_all(home, "claude-code", {})
    after = config.load(home)
    assert (after.harness, after.models_on("claude-code")) == ("claude-code", claude)
    assert after.models_on("cursor") == before.models
    config.save_all(home, "cursor", {})
    again = config.load(home)
    assert (again.harness, again.models) == ("cursor", before.models)
    assert again.models_on("claude-code") == claude


def test_one_save_changes_several_agents(home):
    quick, cloud = {"codex": "q@low"}, dict.fromkeys(config.CLOUD, "cloud")
    config.save_all(home, "codex", {"cursor": NEW, "codex": NEW}, quick, cloud)
    now = config.load(home).now
    assert now.harness == "codex" and now.models_on("codex") == now.models_on("cursor") == NEW
    assert (now.quick["codex"], now.cloud) == ("q@low", cloud)


def test_a_default_agent_needs_models(home):
    path = home / "config.toml"
    path.write_text(BASE.split("[projects.")[0].replace('"cursor"', '"codex"'))
    before = path.read_text()
    with pytest.raises(CabanaError, match="models of Cursor first"):
        config.save_all(home, "cursor", {})
    assert path.read_text() == before


def test_the_last_project_on_an_agent_leaves_its_models(home):
    path = home / "config.toml"
    path.write_text(path.read_text().split("[projects.inline]")[0])  # leaves only plain
    assert config.load(home).models_set("claude-code") is None
    config.save_models(home, "plain", "claude-code", NEW)
    assert config.load(home).models_on("claude-code") == NEW  # borrowed from plain
    config.save_models(home, "plain", None, None)
    assert config.load(home).models_on("claude-code", "plain") == NEW


def test_the_sound_of_notifications(web, live, home):
    path, want = home / "config.toml", raw(home)
    assert web.get("/api/settings").json()["sound"] == "ice-clink"
    for sound in ("ice", "mac"):
        out = web.post("/api/settings/sound", json={"sound": sound})
        assert out.json()["settings"]["sound"] == live.cfg.sound == sound
        assert raw(home) == want | {"notifications": {"sound": sound}}
    assert comments(path.read_text()) == comments(BASE)
    before = path.read_text()
    assert web.post("/api/settings/sound", json={"sound": "gong"}).status_code >= 400
    assert path.read_text() == before


def test_an_unknown_layout_is_refused_and_left_alone(home):
    path = home / "config.toml"
    text = BASE.replace('harness = "cursor"\n', 'harness = "cursor"\nmodels.lead = "x"\n')
    path.write_text(text)
    with pytest.raises(CabanaError, match="Change it by hand"):
        config.save_models(home, "last", "claude-code", NEW)
    assert path.read_text() == text
    assert not list(home.glob(".config-*"))


def test_a_save_keeps_the_symlink_the_mode_and_no_leftovers(home, tmp_path):
    real = tmp_path / "dotfiles" / "cabana.toml"
    real.parent.mkdir()
    (home / "config.toml").rename(real)
    real.chmod(0o600)
    (home / "config.toml").symlink_to(real)
    config.save_all(home, "cursor", {"cursor": NEW})
    assert (home / "config.toml").is_symlink() and raw(home)["models"] == NEW
    assert stat.S_IMODE(real.stat().st_mode) == 0o600
    assert [f.name for f in real.parent.iterdir()] == ["cabana.toml"]


@pytest.mark.parametrize(
    "text",
    [
        None,
        "[runner",
        "runner = 5",
        "\xff",
        "[models]\nlead = 1",
        BASE.replace('"c-lead"', "7"),
        BASE.replace('lead = "t-lead"', "lead = 7"),
        BASE + "[projects.x]\npath = 5\n",
        BASE + "[projects]\nx = 5\n",
        BASE + '[projects.x]\npath = "~nosuchuser/x"\nrunner_project = "x"\n',
    ],
)
def test_a_bad_file_keeps_the_old_settings(home, text):
    cfg = config.load(home)
    before, path = cfg.now, home / "config.toml"
    if text is None:
        path.unlink()
    else:
        path.write_bytes(text.encode("latin-1"))
    with pytest.raises(CabanaError, match=r"config\.toml"):
        cfg.reload()
    assert cfg.now is before
    assert path.exists() == (text is not None)


def test_windows_line_ends_are_kept(home):
    path = home / "config.toml"
    path.write_bytes(BASE.replace("\n", "\r\n").encode())
    config.save_models(home, "plain", "claude-code", NEW)
    out = path.read_bytes()
    assert out.count(b"\r\n") == out.count(b"\n")
    assert config.load(home).project("plain").models == NEW


def test_adding_a_project_waits_for_a_save(home):
    add = threading.Thread(
        target=config.append_project, args=(home, Project("extra", home, "extra"))
    )
    with config.locked(home):
        add.start()
        add.join(0.2)
        assert add.is_alive() and (home / "config.toml").read_text() == BASE
    add.join(5)
    config.save_models(home, "extra", "claude-code", NEW)
    assert config.load(home).project("extra").models == NEW


# the supervisor


def test_a_change_of_agent_reaches_the_next_chat_but_no_started_task(live, home, sup):
    first = live.store.new_task("One", "plain", name="One")
    live.start(first)
    config.save_models(home, "plain", "claude-code", NEW)
    sup.refresh()
    live.start(live.store.new_task("Two", "plain", name="Two"))
    live.subagent(first, "planner", "planning", "Job", "s1")  # in the chat that was open
    assert live.runner.agents == [
        ("cursor", "c-lead"),
        ("claude-code", "n-lead@high"),
        ("cursor", "c-strong"),  # a started task keeps its agent
    ]


def test_a_start_never_mixes_two_versions_of_the_settings(live, home):
    p = live.cfg.project("plain")
    config.save_models(home, "plain", "claude-code", NEW)
    live.cfg.reload()
    assert (p.harness, p.models["lead"]) == ("cursor", "c-lead")


def test_the_runner_learns_a_new_agent_once_and_again_after_a_failure(live, home, ops):
    sup = Supervisor(ops)
    sup.refresh()  # a change made while it was not running still arrives
    assert [name for name, _ in ops.runner.registered] == list(ops.cfg.projects)
    ops.runner.registered.clear()
    config.save_models(home, "plain", "claude-code", NEW)
    ops.runner.down = True
    for _ in range(2):
        with pytest.raises(CabanaError, match="plain: agent not applied: ao is down"):
            sup.refresh()
    ops.runner.down = False
    sup.refresh()
    sup.refresh()
    assert ops.runner.registered == [("plain", "claude-code")]
    config.save_models(home, "plain", None, None)
    sup.refresh()
    assert ops.runner.registered[1:] == [("plain", "cursor")]


def test_a_repeated_error_is_logged_once(capsys):
    def step():
        if errors:
            raise CabanaError(errors.pop())

    errors, last = ["b", "a", "a"], {}
    for _ in range(5):
        attempt(step, last)
    assert capsys.readouterr().err == "a\nb\n" and last == {}


def test_a_chat_keeps_its_own_provider(ao, monkeypatch):  # noqa: F811
    runner = ao("session_ls_working")
    runner.status()
    [(rid, harness)] = runner.harnesses.items()
    monkeypatch.setitem(runner.online.__globals__["PROVIDER_HOST"], harness, "nope.invalid")
    monkeypatch.setattr("cabana.runner.ao.getproxies", dict)
    assert not runner.online(rid)


def test_model_list(ao):  # noqa: F811
    assert ao("agent_models").models("claude-code") == [
        Model("claude-haiku-4-5-20251001", "Claude Haiku 4.5", []),
        Model("claude-opus-5-6", "Claude Opus 5.6", ["low", "medium", "high", "xhigh", "max"]),
        # not "Opus 5.6", a shortcut for the one above
        Model("bare", "bare", []),
    ]
    assert ao.args() == ["--json", "call", "agent.models", '--input={"agent": "claude-code"}']


# the API


def test_settings_in_the_browser(web, live, home):
    s = web.get("/api/settings").json()
    assert [a["id"] for a in s["agents"]] == ["cursor", "claude-code", "codex"]
    assert s["all"]["models"]["lead"] == "c-lead"
    assert {n: p["own"] for n, p in s["projects"].items()} == {
        "inline": True,
        "last": True,
        "plain": False,
        "table": True,
    }
    body = {"project": "plain", "agent": "claude-code", "models": NEW}
    out = web.post("/api/settings/project", json=body).json()
    assert out["settings"]["projects"]["plain"] == {
        "agent": "claude-code",
        "models": NEW,
        "own": True,
    }
    assert out["leads"]["plain"] == {"agent": "claude-code", "model": "n-lead@high"}
    assert live.cfg.harness_for("plain") == "claude-code"
    out = web.post("/api/settings/project", json={"project": "plain"}).json()
    assert out["settings"]["projects"]["plain"] == s["projects"]["plain"]
    # a hand edit shows without a restart
    (home / "config.toml").write_text(BASE.replace("c-lead", "by-hand"))
    assert web.get("/api/settings").json()["all"]["models"]["lead"] == "by-hand"


def test_an_agent_set_by_hand_stays_available(web, home):
    (home / "config.toml").write_text(BASE.replace('"claude-code"', '"goose"'))
    assert web.get("/api/settings").json()["agents"][-1] == {"id": "goose", "label": "goose"}
    body = {"project": "plain", "agent": "goose", "models": NEW}
    assert web.post("/api/settings/project", json=body).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"project": "nope"},
        {"project": "nope", "agent": "cursor", "models": NEW},
        {"project": "plain", "models": NEW},
        {"agent": "goose"},
        {"agent": "goose", "models": {"goose": NEW}},
        {"agent": "cursor", "models": {"cursor": {"lead": "x"}}},
        {"agent": "cursor", "models": {"codex": NEW | {"extra": "x"}}},
        {"agent": "cursor", "models": {"cursor": NEW | {"cheap": " "}}},
        {"agent": "cursor", "quick": {"claude-code": "x"}},
        {"agent": "cursor", "quick": {"codex": " "}},
    ],
)
def test_bad_settings_change_nothing(web, home, body):
    path = "/api/settings/project" if "project" in body else "/api/settings"
    assert web.post(path, json=body).status_code == 409
    assert (home / "config.toml").read_text() == BASE


def test_other_sites_cannot_change_or_read_settings(web, home):
    body = {"agent": "claude-code", "models": {"claude-code": NEW}}
    r = web.post("/api/settings", json=body, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403 and (home / "config.toml").read_text() == BASE
    assert web.get("/api/settings", headers={"Host": "evil.example"}).status_code == 403


def test_model_list_in_the_browser(web, live, monkeypatch):
    live.runner.catalog = {"cursor": [Model("c-lead", "C Lead", [])]}
    listed = web.get("/api/models/cursor").json()
    assert listed == [{"id": "c-lead", "label": "C Lead", "efforts": [], "standard": ""}]

    def fail(agent):
        raise RunnerError("ao is down")

    monkeypatch.setattr(live.runner, "models", fail)
    r = web.get("/api/models/cursor")
    assert (r.status_code, r.json()["detail"]) == (409, "ao is down")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("before", ["", '\n[cloud]  # mine\nlead = "old"  # small\n'])
def test_cloud_models_in_the_browser(web, live, home, before, newline):
    path = home / "config.toml"
    path.write_bytes((BASE + before).replace("\n", newline).encode())
    models = {k: f"n-{k}@low" for k in config.CLOUD}
    want = raw(home) | {"cloud": models}
    out = web.post("/api/settings", json={"agent": "cursor", "cloud": models}).json()
    assert out["settings"]["cloud"] == models == live.cfg.now.cloud
    assert raw(home) == want
    text = path.read_bytes().decode()
    assert comments(text) == comments(BASE + before)
    assert text.count("\n") == text.count(newline)
    for bad in ({}, {"lead": "x"}, models | {"lead": " "}, models | {"extra": "x"}):
        body = {"agent": "cursor", "cloud": bad}
        assert web.post("/api/settings", json=body).status_code == 409
    assert path.read_bytes().decode() == text


def test_cloud_model_list_in_the_browser(web, live, monkeypatch):
    monkeypatch.setattr(live.cloud, "models", lambda: [Model("g", "G", ["low"])])
    listed = web.get("/api/models/cloud").json()
    assert listed == [{"id": "g", "label": "G", "efforts": ["low"], "standard": ""}]
