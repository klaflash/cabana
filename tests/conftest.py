import os
import subprocess
import tempfile
from pathlib import Path

import pytest

from cabana import config, robot, service, update
from cabana.config import Config, Project, Settings
from cabana.ops import Ops
from cabana.runner.base import RunnerError, SessionLost, SessionStatus, Tail
from cabana.store import Store
from cabana.supervisor import Supervisor

GIT_CONFIG = """\
[core]
	fsync = none
[gc]
	auto = 0
[maintenance]
	auto = false
"""


def pytest_configure(config):
    """The tests start thousands of Git processes, so skip what none of them needs: sample hooks,
    waiting for the disk, maintenance, and Apple's wrapper that looks for the real Git each time."""
    temp = tempfile.TemporaryDirectory(prefix="cabana-git-")
    config.add_cleanup(temp.cleanup)
    folder = Path(temp.name)
    for name in ("hooks", "info"):
        (folder / "template" / name).mkdir(parents=True)
    (folder / "config").write_text(GIT_CONFIG)
    core = subprocess.run(["git", "--exec-path"], check=True, capture_output=True, text=True)
    os.environ["GIT_TEMPLATE_DIR"] = str(folder / "template")
    os.environ["GIT_CONFIG_SYSTEM"] = str(folder / "config")  # a test's own settings win over it
    os.environ["PATH"] = f"{core.stdout.strip()}{os.pathsep}{os.environ['PATH']}"


def pytest_collection_modifyitems(items):
    """Browser tests last: they and the Git tests slow each other down."""
    browser = Path(__file__).parent / "browser"
    items.sort(key=lambda item: browser in item.path.parents)


@pytest.fixture(autouse=True)
def no_real_notifier(tmp_path, monkeypatch):
    """A test must not send notifications with this computer's own app."""
    monkeypatch.setattr(robot, "app", lambda: tmp_path / "cabana.app")


@pytest.fixture(autouse=True)
def with_cursor(monkeypatch):
    """Whether or not this computer has it."""
    monkeypatch.setattr(config, "has_cursor", lambda: True)
    monkeypatch.setattr(config, "check_cursor", lambda: None)


class FakeRunner:
    def __init__(self):
        self.sessions, self.sent, self.started = {}, [], []
        self.lost, self.down, self.net = set(), False, True
        self.helpers, self.shown, self.briefs = [], [], []
        self.worktrees = []  # for each brief: did it get its own
        self.agents, self.registered = [], []  # what each chat and sub-agent was started on
        self.catalog = {}  # by agent
        self.spent = {}  # each chat's Cost
        self.busy_with = {}  # by chat, as `doing` tells it
        self.last = Tail("last words")
        self.fast = []  # the chats started in fast mode
        self.interrupted, self.stubborn = [], False  # stubborn: an interrupt does not take

    def start(self, project, name, prompt, model, branch, fast=False):
        self._up()
        rid = f"s{len(self.started) + 1}"
        self.started.append((rid, prompt, branch))
        self.sessions[rid] = SessionStatus.IDLE
        self.agents.append((project.harness, model))
        if fast:
            self.fast.append(rid)
        return rid

    def _up(self, rid=None):
        if self.down:
            raise RunnerError("ao is down")
        if rid in self.lost:
            raise SessionLost(f"{rid} is lost")

    def send(self, rid, text):
        self._up(rid)
        assert self.sessions[rid] not in (SessionStatus.STOPPED, SessionStatus.GONE)
        self.sent.append((rid, text))

    def status(self):
        self._up()
        return dict(self.sessions)

    def status_of(self, rid):
        return self.status().get(rid, SessionStatus.GONE)

    def doing(self):
        return self.busy_with

    def show(self, title, page):
        self._up()
        self.shown.append((title, page))
        return True

    def subagents(self, parent=None):
        return [a for a in self.helpers if parent in (None, a.parent)]

    def costs(self):
        return self.spent

    def start_subagent(self, project, name, brief, model, worktree=False):
        self._up()
        self.worktrees.append(worktree)
        self.briefs.append((name, brief, model))
        self.agents.append((project.harness, model))

    def interrupt(self, rid):
        self._up(rid)
        self.interrupted.append(rid)
        if self.sessions[rid] is SessionStatus.STOPPED:
            return False
        self.sessions[rid] = SessionStatus.WORKING if self.stubborn else SessionStatus.IDLE
        return True

    def stop(self, rid):
        self._up()
        self.sessions[rid] = SessionStatus.STOPPED

    def resume(self, rid):
        self._up(rid)
        self.sessions[rid] = SessionStatus.IDLE

    def discard(self, rid):
        self.sessions[rid] = SessionStatus.GONE

    def url(self, project, rid):
        return f"ao://sessions/{project.runner_project}/{rid}"

    def online(self, rid):
        assert rid in self.sessions
        return self.net

    def models(self, agent):
        self._up()
        return self.catalog.get(agent, [])

    def register(self, project):
        self._up()
        self.registered.append((project.path.name, project.harness))
        return project.path.name

    def tail(self, rid):
        return self.last


@pytest.fixture(autouse=True)
def never_the_real_keychain(monkeypatch):
    def refuse(*args, **kw):
        if args[0] == "find-generic-password":
            return subprocess.CompletedProcess(args, 44, "", "")  # there is none
        raise AssertionError("a test reached the real Keychain")

    monkeypatch.setattr("cabana.keychain._security", refuse)


@pytest.fixture(autouse=True)
def never_the_real_cabana(tmp_path, monkeypatch):
    """No test may stop, start or update the cabana on this computer."""

    def refuse(*args):
        raise AssertionError(f"a test reached the real computer: {args}")

    monkeypatch.setattr(service, "launchctl", refuse)
    monkeypatch.setattr(service, "answers", refuse)
    monkeypatch.setattr(service, "LABEL", "test.cabana.serve")
    monkeypatch.setattr(service, "plist_path", lambda: tmp_path / "agents" / "test.plist")
    monkeypatch.setattr(update, "spawn", refuse)
    monkeypatch.setenv("CABANA_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)
    monkeypatch.delenv("CABANA_CHAT_ID", raising=False)
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)  # an agent's chat blocks pushes with it


def sh(*args, cwd: Path):
    subprocess.run(args, cwd=cwd, check=True, capture_output=True)


@pytest.fixture(scope="session")
def ui_packages():
    """Fails without them. A skipped test would hide an outdated UI build."""
    if not (config.REPO / "ui/node_modules").exists():
        pytest.fail("UI packages are not installed. Run `npm ci` in ui/.", pytrace=False)


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    sh("git", "init", "-b", "main", cwd=path)
    sh("git", "config", "user.email", "t@example.com", cwd=path)
    sh("git", "config", "user.name", "t", cwd=path)
    sh("git", "commit", "--allow-empty", "-m", "x", cwd=path)
    return path


@pytest.fixture
def ops(tmp_path, repo):
    models = {r: f"m-{r}" for r in ("lead", "cheap", "strong", "review")}
    project = Project(name="app", path=repo, runner_project="app")
    now = Settings("cursor", "chat", "auto", models, {"app": project})
    cfg = Config(tmp_path / "home", now)
    return Ops(cfg, Store(cfg.home / "cabana.db"), FakeRunner())


@pytest.fixture
def task(ops):
    return ops.store.new_task("Add login", "app", name="Login")


@pytest.fixture
def sup(ops):
    return Supervisor(ops)
