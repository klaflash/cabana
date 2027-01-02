"""The setup page's server side, with fake tools instead of real logins."""

import json
import sys
import time
from pathlib import Path

import pytest
from conftest import FakeRunner
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent / "browser"))
from server import CATALOG, new_computer

from cabana import cli, config, onboard, projects
from cabana.config import CabanaError, Project
from cabana.ops import Ops
from cabana.runner import adapters
from cabana.store import Store
from cabana.supervisor import Supervisor
from cabana.web.app import create_app

HOST = "http://127.0.0.1:4317"


@pytest.fixture
def fakes(tmp_path, monkeypatch):
    folder = tmp_path / "computer"
    for key, value in new_computer(folder).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return folder


@pytest.fixture
def cfg(fakes):
    return config.load()


@pytest.fixture
def runner():
    fake = FakeRunner()
    fake.catalog = dict(CATALOG)
    return fake


@pytest.fixture
def jobs(cfg, runner):
    return onboard.Jobs(cfg, runner)


def ended(jobs, step):
    end = time.monotonic() + 10
    while jobs.jobs[step].running:
        assert time.monotonic() < end
        time.sleep(0.02)
    return jobs.jobs[step].error


def until(check):
    end = time.monotonic() + 10
    while not check():
        assert time.monotonic() < end
        time.sleep(0.02)


def test_an_agent_is_installed_logged_in_and_chosen(cfg, runner, jobs, fakes):
    before = onboard.state(cfg, runner)
    assert before["agents"] == dict.fromkeys(("cursor", "claude-code", "codex"), "missing")
    assert (before["agent"], before["github"], before["gitlab"]) == (None, False, [])
    jobs.agent("claude-code")
    until(lambda: jobs.view()["claude-code"]["url"])
    assert jobs.view()["claude-code"]["url"] == "https://claude.example/login"
    with pytest.raises(CabanaError, match="already running"):
        jobs.agent("claude-code")
    (fakes / "go").touch()
    assert ended(jobs, "claude-code") == ""
    now = onboard.state(cfg, runner)
    assert (now["agent"], now["unknown_models"]) == ("claude-code", [])
    assert adapters.program(cfg.home, "claude-agent-acp").exists()
    # Nothing is left that would make cabana look for Cursor.
    assert cfg.now.models_on("cursor") is None and cfg.now.models == config.STANDARD["claude-code"]
    assert cfg.now.standard("", "quick")["agent"] == "claude-code"


def test_an_agent_without_node_is_not_ready(cfg, jobs, fakes):
    """Claude Code does not need Node itself, so it is often there without it."""
    (fakes / "spare/claude").rename(fakes / "bin/claude")
    (fakes / "claude").touch()
    assert onboard.agent_state("claude-code") == "missing"
    jobs.agent("claude-code")
    assert ended(jobs, "claude-code") == ""
    assert onboard.agent_state("claude-code") == "ready" and (fakes / "bin/node").exists()


def test_a_failed_login_says_why_and_chooses_nothing(cfg, jobs):
    jobs.agent("codex")
    assert "no plan" in ended(jobs, "codex")
    assert cfg.now.harness == "cursor"


def test_a_cancelled_login_ends_and_can_start_again(jobs):
    jobs.agent("cursor")
    until(lambda: jobs.view()["cursor"]["url"])
    jobs.cancel("cursor")
    assert ended(jobs, "cursor") == ""
    jobs.agent("cursor")
    until(lambda: jobs.view()["cursor"]["url"])
    jobs.cancel("cursor")
    ended(jobs, "cursor")


def test_a_login_holds_off_an_update(cfg, jobs):
    jobs.agent("cursor")
    until(lambda: jobs.view()["cursor"]["url"])
    assert config.lock(cfg.home, "work") is None
    jobs.cancel("cursor")
    ended(jobs, "cursor")
    until(lambda: config.lock(cfg.home, "work"))


def test_with_a_project_the_agent_stays(cfg, jobs, fakes, tmp_path):
    config.append_project(cfg.home, Project("app", tmp_path))
    cfg.reload()
    (fakes / "go").touch()
    jobs.agent("claude-code")
    assert ended(jobs, "claude-code") == "" and cfg.now.harness == "cursor"
    with pytest.raises(CabanaError, match="under Models"):
        config.choose_agent(cfg.home, "claude-code")


def test_models_outside_your_plan_are_named(cfg, runner, jobs, fakes):
    (fakes / "go").touch()
    jobs.agent("claude-code")
    ended(jobs, "claude-code")
    runner.catalog["claude-code"] = [m for m in CATALOG["claude-code"] if "opus" not in m.id]
    assert onboard.state(cfg, runner)["unknown_models"] == ["claude-opus-5-6"]


def test_github_shows_its_code_then_suggests_your_name(cfg, runner, jobs, fakes):
    jobs.github()
    until(lambda: jobs.view()["github"]["code"])
    assert jobs.view()["github"]["code"] == "AB12-CD34"
    (fakes / "go").touch()
    assert ended(jobs, "github") == ""
    now = onboard.state(cfg, runner)
    assert now["github"] and now["suggested"] == {
        "name": "Sam Lee",
        "email": "7+sam@users.noreply.github.com",
    }
    onboard.save_identity(**now["suggested"])
    assert onboard.state(cfg, runner)["git"] == now["suggested"]


@pytest.mark.parametrize("name, email", [("", "a@b.c"), ("Me", "nope"), ("Me\n[x]", "a@b.c")])
def test_a_bad_identity_is_refused(fakes, name, email):
    with pytest.raises(CabanaError):
        onboard.save_identity(name, email)
    assert onboard.identity() == {"name": "", "email": ""}


def test_gitlab_takes_a_token_and_checks_it(jobs):
    with pytest.raises(CabanaError, match="needs an access token"):
        jobs.gitlab("git.example.com", "")
    with pytest.raises(CabanaError, match="plain name"):
        jobs.gitlab("--help", "good")
    jobs.gitlab("git.example.com", "SECRET")
    assert "did not accept" in ended(jobs, "gitlab")  # glab itself exits with 0
    assert "SECRET" not in json.dumps(jobs.view())
    jobs.gitlab("Git.example.com", "good")
    assert ended(jobs, "gitlab") == "" and onboard.gitlab_hosts() == ["git.example.com"]


def test_repositories_of_every_account(cfg, jobs, fakes):
    assert onboard.repositories(cfg)["accounts"] == []
    (fakes / "go").touch()
    jobs.github()
    jobs.gitlab("git.example.com", "good")
    ended(jobs, "github"), ended(jobs, "gitlab")
    found = onboard.repositories(cfg)
    assert [r["name"] for r in found["repositories"]] == [
        "sam/recipes",
        "team/site",
        "kitchen/menu",
    ]
    assert found["problems"] == []


def test_clone_then_use_the_same_copy(cfg, jobs, fakes):
    (fakes / "go").touch()
    jobs.github()
    ended(jobs, "github")
    said = projects.clone(cfg, "github", "github.com", "sam/recipes")
    assert said["path"] == "~/Repos/recipes" and said["base"] == "main"
    assert said["remote"]["state"] == "found"
    assert projects.clone(cfg, "github", "github.com", "sam/recipes") == said
    with pytest.raises(CabanaError, match="is something else"):
        projects.clone(cfg, "github", "github.com", "other/recipes")
    with pytest.raises(CabanaError, match="not found"):
        projects.clone(cfg, "github", "github.com", "team/site")
    assert [p.name for p in (fakes / "me/Repos").iterdir()] == ["recipes"]  # no leftovers


@pytest.mark.parametrize("name", ["recipes", "--upload-pack=x/y", "../../etc", "a/../b", "a/b c"])
def test_a_bad_name_is_not_cloned(cfg, name):
    with pytest.raises(CabanaError, match="owner/name"):
        projects.clone(cfg, "github", "github.com", name)


def test_the_page_reaches_all_of_it(cfg, runner, fakes):
    ops = Ops(cfg, Store(cfg.home / "cabana.db"), runner)
    web = TestClient(create_app(Supervisor(ops)), base_url=HOST, headers={"Origin": HOST})
    assert web.get("/api/setup").json()["jobs"] == {}
    assert web.post("/api/setup/agent/nope").status_code == 409
    assert web.post("/api/setup/gitlab", json={"host": "x y"}).status_code == 409
    assert web.post("/api/setup/agent/cursor").json()["cursor"]["running"]
    web.post("/api/setup/cancel/cursor")
    until(lambda: not web.get("/api/setup/jobs").json()["cursor"]["running"])
    assert web.post("/api/setup/cancel/nope").status_code == 200


def test_doctor_leaves_the_rest_to_the_page(cfg, monkeypatch, capsys):
    monkeypatch.setattr(cli.service, "loaded", lambda: False)
    cli.doctor(cfg)
    said = capsys.readouterr().out
    assert "todo  an agent (choose one on the page)" in said and "cursor-agent" not in said


@pytest.mark.parametrize(
    ("script", "line"),
    [
        ("echo 1.2.3-045d656", "ok    {} 1.2.3-045d656\n"),
        ("echo 9.0.1 commit abc", "ok    {} 9.0.1 commit abc (last tested: 1.2.3)\n"),
        ("echo broken >&2; exit 1", "FAIL  {} broken (last tested: 1.2.3)\n"),
        ("exit 1", "FAIL  {} printed no version (last tested: 1.2.3)\n"),
    ],
)
def test_doctor_only_notes_another_version(cfg, fakes, monkeypatch, capsys, script, line):
    monkeypatch.setattr(cli.service, "loaded", lambda: False)
    monkeypatch.setattr(cli.tomllib, "loads", lambda _: {"cursor-agent": "1.2.3"})
    path = fakes / "bin/cursor-agent"
    path.write_text(f'#!/bin/sh\n[ "$1" != --version ] || {{ {script}; }}\n')
    path.chmod(0o755)
    cli.doctor(cfg)
    assert line.format("cursor-agent") in capsys.readouterr().out
