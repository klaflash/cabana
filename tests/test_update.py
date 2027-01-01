"""Updating the running cabana. All of it runs against a throwaway checkout and a fake launchd."""

import json
import os
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
from conftest import sh
from fastapi.testclient import TestClient

from cabana import cli, config, notify, service, supervisor, update
from cabana.config import Project, lock, locked
from cabana.web.app import create_app

HOST = "http://127.0.0.1:4317"
REAL_SPAWN = update.spawn
REAL_ANSWERS = service.answers
SETUP = """#!/bin/sh
echo setup >> "{log}"
{more}
"""


def out(*args, cwd):
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


class World:
    """The checkout that cabana runs from, its origin, and a service that holds `serve.lock`."""

    def __init__(self, tmp_path, ops, repo):
        self.ops, self.home, self.repo = ops, ops.cfg.home, repo.resolve()
        self.tmp, self.log = tmp_path, tmp_path / "steps.log"
        self.serving, self.broken, self.sent = None, False, []
        self.setup_starts, self.page = True, True
        self.origin = tmp_path / "origin"
        sh("git", "clone", str(repo), str(self.origin), cwd=tmp_path)
        sh("git", "config", "user.email", "t@example.com", cwd=self.origin)
        sh("git", "config", "user.name", "t", cwd=self.origin)
        sh("git", "remote", "add", "origin", str(self.origin), cwd=repo)
        self.setup_script()

    def setup_script(self, more=""):
        script = self.repo / "scripts" / "setup.sh"
        script.parent.mkdir(exist_ok=True)
        script.write_text(SETUP.format(log=self.log, more=more))
        script.chmod(0o755)
        sh("git", "add", "scripts", cwd=self.repo)
        sh("git", "commit", "-m", "setup", cwd=self.repo)
        sh("git", "pull", cwd=self.origin)
        sh("git", "fetch", "origin", cwd=self.repo)

    def merged_upstream(self, name="new.txt"):
        """A pull request that merged on the server."""
        (self.origin / name).write_text("new")
        sh("git", "add", name, cwd=self.origin)
        sh("git", "commit", "-m", name, cwd=self.origin)
        sh("git", "fetch", "origin", cwd=self.repo)

    def note(self, line):
        with self.log.open("a") as f:
            f.write(f"{line}\n")

    def steps(self):
        return self.log.read_text().split() if self.log.exists() else []

    def head(self):
        return out("git", "rev-parse", "main", cwd=self.repo)

    def done(self, title="Work", project="app", state="merged"):
        t = self.ops.store.new_task(title, project)
        self.ops.store.set("task", t, state="done", pr=json.dumps({"state": state}))
        return t

    def error(self):
        return update.state(self.home)["error"]

    # launchd

    def boot(self):
        self.serving = self.serving or lock(self.home)

    def launchctl(self, verb, *args):
        assert "test.cabana.serve" in args[0] or verb == "bootstrap"
        code = 0
        if verb == "print":
            code = 0 if self.serving else 1
        elif verb == "bootout":
            self.note("stop" if out("git", "ls-files", "new.txt", cwd=self.repo) == "" else "late")
            self.serving.close()
            self.serving = None
        elif verb == "bootstrap":
            self.note("start")
            if self.broken:
                code = 5
            else:
                self.boot()
        return SimpleNamespace(returncode=code, stderr="cannot start")


@pytest.fixture
def world(tmp_path, ops, repo, monkeypatch):
    w = World(tmp_path, ops, repo)
    monkeypatch.setattr(config, "REPO", w.repo)
    monkeypatch.setenv("XPC_SERVICE_NAME", service.LABEL)
    monkeypatch.setattr(service, "launchctl", w.launchctl)
    monkeypatch.setattr(service, "answers", lambda home: bool(w.serving) and w.page)
    monkeypatch.setattr(service, "START_SECONDS", 0.3)
    monkeypatch.setattr(service, "SETTLE_SECONDS", 0.01)
    monkeypatch.setattr(update, "RECHECK_SECONDS", 0.3)
    monkeypatch.setattr(service.sys, "platform", "darwin")
    monkeypatch.setattr(service.shutil, "which", lambda name, path=None: f"/fake/{name}")
    monkeypatch.setattr(notify, "attempt", lambda cmd: w.sent.append(cmd))
    monkeypatch.setattr(update, "POLL_SECONDS", 0.01)
    w.spawned = []
    monkeypatch.setattr(update, "spawn", lambda home, held: w.spawned.append(home))
    # The last thing the real one does is `cabana service install`.
    real = update.setup

    def setup():
        said = real()
        if w.setup_starts and said.endswith("code 0"):
            service.install(w.home)
        return said

    monkeypatch.setattr(update, "setup", setup)
    w.boot()
    yield w
    if w.serving:
        w.serving.close()


# which merges start an update


def test_a_done_and_merged_task_of_this_checkout_starts_one_update(world):
    world.merged_upstream()
    a, b = world.done("One"), world.done("Two")
    update.start(world.ops)
    assert world.spawned == [world.home]
    assert all(len(world.ops.store.events(t, "update")) == 1 for t in (a, b))
    update.start(world.ops)  # also after a restart, because the store remembers
    assert len(world.spawned) == 1
    assert "did not finish" in world.error()


def test_a_symlink_to_the_checkout_counts(world, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(world.repo)
    world.ops.cfg.now.projects["linked"] = Project("linked", link, "linked")
    world.merged_upstream()
    world.done(project="linked")
    update.start(world.ops)
    assert world.spawned


def test_other_tasks_start_nothing(world):
    projects = world.ops.cfg.now.projects
    projects["cabana"] = Project("cabana", world.origin, "cabana")  # only its name fits
    projects["dev"] = Project("dev", world.repo, "dev", base="dev")
    world.merged_upstream()
    world.done(project="cabana")
    world.done(project="dev")
    world.done(project="")
    world.done(state="closed")
    running = world.done()  # merged, but its pipeline has not passed
    world.ops.store.set("task", running, state="active")
    world.ops.store.set("task", world.done(), pr=None)
    before = world.head()
    update.start(world.ops)
    assert not world.spawned and world.error() is None and world.head() == before
    assert not world.ops.store.all("SELECT * FROM event WHERE kind = 'update'")


def test_a_task_that_finishes_during_an_update_gets_the_next_one(world):
    world.merged_upstream()
    t = world.done()
    with lock(world.home, "update"):
        update.start(world.ops)
        assert not world.spawned and not world.ops.store.events(t, "update")
        assert update.state(world.home) == {"running": True, "error": None}
    update.start(world.ops)
    assert world.spawned


def test_nothing_to_pull_changes_nothing(world):
    update.save(world.home, "an earlier problem")
    world.done()
    update.start(world.ops)
    assert not world.spawned and world.error() == "an earlier problem"


def test_an_unreachable_server_is_reported_once(world):
    sh("git", "remote", "set-url", "origin", str(world.tmp / "gone"), cwd=world.repo)
    world.done()
    update.start(world.ops)
    assert "gone" in world.error() and "git pull && scripts/setup.sh" in world.error()
    (world.home / "update.error").unlink()
    update.start(world.ops)
    assert not world.spawned and world.error() is None


def test_in_a_terminal_it_says_what_to_run(world, monkeypatch):
    monkeypatch.delenv("XPC_SERVICE_NAME")
    world.done()
    update.start(world.ops)
    assert world.error() is None  # it is up to date
    world.merged_upstream()
    world.done()
    update.start(world.ops)
    assert not world.spawned and "runs in a terminal. Stop it, then run" in world.error()


def test_the_updater_keeps_the_lock_in_its_own_session(world, monkeypatch, tmp_path):
    """A shell script stands in for Python, so nothing here can reach the real service."""
    stub = tmp_path / "python"
    stub.write_text(f'#!/bin/sh\necho $$ > "{tmp_path}/pid"\nsleep 30\n')
    stub.chmod(0o755)
    monkeypatch.setattr(update, "sys", SimpleNamespace(executable=str(stub)))
    held = lock(world.home, "update")
    REAL_SPAWN(world.home, held)
    held.close()
    pid = tmp_path / "pid"
    assert service.wait_for(lambda: pid.exists() and pid.read_text())
    n = int(pid.read_text())
    assert os.getsid(n) == n != os.getsid(0)
    assert update.state(world.home)["running"]
    os.killpg(n, 9)
    assert service.wait_for(lambda: not update.state(world.home)["running"])


# a new version, for those who do not work on cabana


@pytest.fixture
def friend(world):
    world.ops.cfg.now.projects.clear()
    return world


def test_a_new_version_starts_one_update(friend):
    update.follow(friend.ops)
    assert not friend.spawned  # nothing new
    friend.merged_upstream()
    update.follow(friend.ops)
    update.follow(friend.ops)
    assert friend.spawned == [friend.home]
    friend.merged_upstream("newer.txt")
    update.follow(friend.ops)
    assert len(friend.spawned) == 2


def test_a_new_release_brings_its_tag(friend):
    friend.merged_upstream()
    sh("git", "reset", "-q", "--hard", "origin/main", cwd=friend.repo)
    sh("git", "tag", "release-2026-01-02-0304", cwd=friend.origin)
    update.follow(friend.ops)
    assert update.name(friend.head()) == "release-2026-01-02-0304"


def test_who_works_on_cabana_only_follows_merges(world):
    world.merged_upstream()
    update.follow(world.ops)
    assert not world.spawned


def test_in_a_terminal_a_new_version_is_left_alone(friend, monkeypatch):
    monkeypatch.delenv("XPC_SERVICE_NAME")
    friend.merged_upstream()
    update.follow(friend.ops)
    assert not friend.spawned and friend.error() is None


def test_offline_it_looks_again_later(friend):
    friend.merged_upstream()
    sh("git", "remote", "set-url", "origin", str(friend.tmp / "gone"), cwd=friend.repo)
    with pytest.raises(config.CabanaError):
        update.follow(friend.ops)
    assert not friend.spawned and friend.error() is None
    sh("git", "remote", "set-url", "origin", str(friend.origin), cwd=friend.repo)
    update.follow(friend.ops)
    assert friend.spawned


@pytest.mark.parametrize("working", [True, False])
def test_a_new_version_waits_for_the_agents(friend, monkeypatch, working):
    class Stop(Exception):
        pass

    looked = []
    task = friend.ops.store.new_task("Work", "app")
    s = friend.ops.store.add_session(task, "s1", "m")
    friend.ops.store.set("session", s, turn_open=int(working))
    monkeypatch.setattr(supervisor, "watch_prs", lambda *a: None)
    monkeypatch.setattr(update, "follow", looked.append)

    def end(seconds):
        raise Stop

    clock = SimpleNamespace(sleep=end, monotonic=time.monotonic, time=time.time)
    monkeypatch.setattr(supervisor, "time", clock)
    with pytest.raises(Stop):
        supervisor.watch_loop(friend.ops)
    assert bool(looked) != working


def looks(friend, monkeypatch, clock, follow=lambda ops: None):
    """When the loop looks for a new version, if each round is at the next time in `clock`."""

    class Stop(Exception):
        pass

    looked, times = [], iter(clock)
    at = [next(times)]

    def sleep(seconds):
        at[0] = next(times, None)
        if at[0] is None:
            raise Stop

    def look(ops):
        looked.append(at[0])
        follow(ops)

    monkeypatch.setattr(supervisor, "watch_prs", lambda *a: None)
    monkeypatch.setattr(update, "follow", look)
    # `monotonic` stands still, as while the computer sleeps.
    fake = SimpleNamespace(sleep=sleep, monotonic=lambda: 1.0, time=lambda: at[0])
    monkeypatch.setattr(supervisor, "time", fake)
    with pytest.raises(Stop):
        supervisor.watch_loop(friend.ops)
    return looked


def test_time_asleep_counts_towards_the_next_look(friend, monkeypatch):
    start = 1_000_000
    clock = [start, start + 3599, start + 3600, start + 3605]
    assert looks(friend, monkeypatch, clock) == [start, start + 3600]


def test_a_clock_that_was_set_back_does_not_stop_the_looks(friend, monkeypatch):
    clock = [1_000_000, 500_000, 500_005]
    assert looks(friend, monkeypatch, clock) == [1_000_000, 500_000]


def test_a_failed_look_is_repeated_soon_and_logged_once(friend, monkeypatch, capsys):
    def follow(ops):
        raise config.CabanaError("offline")

    start = 1_000_000
    clock = [start, start + 5, start + 60, start + 65]
    assert looks(friend, monkeypatch, clock, follow) == [start, start + 60]
    assert capsys.readouterr().err.count("offline") == 1


# the release branch


@pytest.fixture
def released(world):
    """This computer follows `release`, which starts level with `main`."""
    sh("git", "branch", "release", cwd=world.origin)
    sh("git", "fetch", "origin", cwd=world.repo)
    sh("git", "checkout", "release", cwd=world.repo)
    return world


def test_on_release_a_merge_waits_until_it_is_released(released):
    """Also with a project for cabana itself."""
    released.merged_upstream()
    released.done()
    update.start(released.ops)
    update.follow(released.ops)
    assert not released.spawned and released.error() is None
    assert update.release() == ["new.txt"]
    update.follow(released.ops)
    assert released.spawned == [released.home]
    update.update(released.home)
    assert released.error() is None and (released.repo / "new.txt").exists()
    assert out("git", "branch", "--show-current", cwd=released.repo) == "release"
    assert update.release() == []


def test_release_works_from_main_and_leaves_the_checkout_alone(released):
    sh("git", "checkout", "main", cwd=released.repo)
    released.merged_upstream()
    before = released.head()
    update.release()
    tip = out("git", "rev-parse", "release", cwd=released.origin)
    assert tip == out("git", "rev-parse", "main", cwd=released.origin)
    assert released.head() == before


def test_each_release_is_tagged(released):
    assert update.release() == []
    assert not out("git", "tag", cwd=released.origin)
    released.merged_upstream()
    update.release()
    tag = out("git", "tag", "--list", "release-*", cwd=released.origin)
    tip = out("git", "rev-parse", "refs/heads/release", cwd=released.origin)
    assert out("git", "rev-parse", f"refs/tags/{tag}", cwd=released.origin) == tip


def test_a_release_with_its_own_commits_is_refused(released):
    released.merged_upstream()
    sh("git", "checkout", "release", cwd=released.origin)
    sh("git", "commit", "--allow-empty", "-m", "stray", cwd=released.origin)
    before = out("git", "rev-parse", "release", cwd=released.origin)
    with pytest.raises(config.CabanaError, match="not on main"):
        update.release()
    assert out("git", "rev-parse", "release", cwd=released.origin) == before


# the update itself


def test_it_stops_then_updates_then_starts(world):
    # The hook would run setup.sh twice.
    hook = world.repo / ".git/hooks/post-merge"
    hook.write_text(f'#!/bin/sh\necho hook >> "{world.log}"\n')
    hook.chmod(0o755)
    world.merged_upstream()
    world.done()
    (world.repo / "notes.txt").write_text("mine")  # untracked files are fine
    update.start(world.ops)
    update.update(world.home)
    assert world.steps() == ["stop", "setup", "start"]
    assert (world.repo / "new.txt").exists() and (world.repo / "notes.txt").exists()
    assert world.serving and update.state(world.home) == {"running": False, "error": None}


def branch(w):
    sh("git", "checkout", "-b", "mine", cwd=w.repo)


def detached(w):
    sh("git", "checkout", "--detach", cwd=w.repo)


def changed(w):
    (w.repo / "scripts/setup.sh").write_text("# mine")


def staged(w):
    (w.repo / "mine.txt").write_text("mine")
    sh("git", "add", "mine.txt", cwd=w.repo)


def ahead(w):
    sh("git", "commit", "--allow-empty", "-m", "mine", cwd=w.repo)


@pytest.mark.parametrize("spoil", [branch, detached, changed, staged, ahead])
def test_a_checkout_in_use_is_left_alone(world, spoil):
    world.merged_upstream()
    world.done()
    spoil(world)
    state = ("git", "status", "--porcelain", "--branch")
    update.start(world.ops)
    before = world.head(), out(*state, cwd=world.repo)
    update.update(world.home)
    assert (world.head(), out(*state, cwd=world.repo)) == before
    assert world.steps() == [] and world.serving
    assert "Fix that, then run `cd " in world.error()
    update.start(world.ops)
    assert len(world.spawned) == 1


@pytest.mark.parametrize("ignored", [False, True])
def test_your_untracked_file_is_never_overwritten(world, ignored):
    world.merged_upstream()
    world.done()
    if ignored:
        (world.repo / ".git/info/exclude").write_text("new.txt\n")
    (world.repo / "new.txt").write_text("mine")
    before = world.head()
    update.start(world.ops)
    update.update(world.home)
    assert (world.repo / "new.txt").read_text() == "mine" and world.head() == before
    assert world.steps() == ["stop", "start"] and world.serving
    assert "new.txt" in world.error() and not world.sent


def test_a_failed_setup_starts_the_service_again(world):
    world.setup_script("exit 3")
    world.merged_upstream()
    world.done()
    update.start(world.ops)
    update.update(world.home)
    assert world.steps() == ["stop", "setup", "start"] and world.serving
    assert "exit code 3" in world.error() and "update.log" in world.error()
    assert not world.sent
    update.start(world.ops)
    assert len(world.spawned) == 1


def test_a_setup_that_hangs_is_ended(world, monkeypatch):
    monkeypatch.setattr(update, "SETUP_SECONDS", 0.5)
    world.setup_script("sleep 60 & wait")
    world.merged_upstream()
    update.update(world.home)
    assert world.serving and "did not finish" in world.error()


def test_a_failure_after_the_service_started_still_counts_as_updated(world, monkeypatch):
    def setup():
        service.install(world.home)
        return "ended with exit code 1"  # `cabana doctor` found something else

    monkeypatch.setattr(update, "setup", setup)
    world.merged_upstream()
    update.update(world.home)
    assert world.serving and world.error() is None


def test_a_service_that_never_starts_is_tried_once_and_reported(world):
    world.broken = True
    world.merged_upstream()
    update.update(world.home)
    # Once by setup.sh and once by the updater.
    assert world.steps() == ["stop", "setup", "start", "start"] and not world.serving
    assert "cabana did not start again: launchctl: cannot start" in world.error()
    assert world.sent[0][0] == "terminal-notifier"


def test_a_service_without_a_page_is_not_a_success(world):
    """The process runs and holds its lock, but its web server died."""
    world.page = False
    world.merged_upstream()
    update.update(world.home)
    assert world.serving and "cabana did not start again" in world.error()
    assert world.sent[0][0] == "terminal-notifier"


def test_a_page_that_dies_right_away_is_not_a_start(world, monkeypatch):
    seen = []
    monkeypatch.setattr(service, "answers", lambda home: not seen.append(1) and len(seen) == 1)
    assert not service.started(world.home, 0.1)


def test_a_page_answers(world):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Page(BaseHTTPRequestHandler):
        code = 200

        def do_GET(self):
            self.send_response(self.code)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    (world.home / "config.toml").write_text(f"[server]\nport = {server.server_port}\n")
    assert REAL_ANSWERS(world.home)
    Page.code = 500
    assert not REAL_ANSWERS(world.home)
    server.shutdown()
    server.server_close()
    assert not REAL_ANSWERS(world.home)


def test_an_unexpected_error_starts_the_service_again(world, monkeypatch):
    def setup():
        raise PermissionError("scripts/setup.sh")

    monkeypatch.setattr(update, "setup", setup)
    world.merged_upstream()
    update.update(world.home)
    assert world.serving and "PermissionError" in world.error()


def test_a_service_that_is_slow_to_stop_is_started_again(world, monkeypatch):
    old, stop = [], service.stop

    def slow(home):
        if not old:  # launchd has let go of it, but the process still runs
            old.append(world.serving)
            world.serving = None
            threading.Timer(0.5, old[0].close).start()
        else:
            stop(home)

    monkeypatch.setattr(service, "stop", slow)
    world.merged_upstream()
    before = world.head()
    update.update(world.home)
    assert world.serving and world.head() == before
    assert "could not be stopped" in world.error() and not world.sent


def test_installing_by_hand_clears_the_problem(world):
    update.save(world.home, "a problem")
    service.install(world.home)
    assert world.error() is None


# what an update waits for


@pytest.fixture
def web(sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


def busy_during(world, monkeypatch, run, block):
    """`run` reaches `block`, which must hold off the update until it returns."""
    reached, go = threading.Event(), threading.Event()

    def slow(*args, **kw):
        reached.set()
        assert go.wait(10)

    block(slow)
    worker = threading.Thread(target=run)
    worker.start()
    assert reached.wait(10)
    updater = threading.Thread(target=update.update, args=(world.home,))
    updater.start()
    time.sleep(0.2)
    assert world.steps() == []
    go.set()
    worker.join(10)
    updater.join(20)
    assert world.steps() == ["stop", "setup", "start"]


def test_it_waits_for_an_approval(world, web, monkeypatch):
    world.merged_upstream()
    busy_during(
        world,
        monkeypatch,
        lambda: web.post("/api/items/1/approve"),
        lambda slow: monkeypatch.setattr("cabana.ops.Ops.approve", slow),
    )


def test_it_waits_for_a_merge(world, monkeypatch):
    world.merged_upstream()
    t = world.ops.store.new_task("Work", "app")
    monkeypatch.setattr(world.ops, "watched", lambda task: task["id"] == t)
    busy_during(
        world,
        monkeypatch,
        lambda: supervisor.watch_prs(world.ops, {}),
        lambda slow: monkeypatch.setattr(world.ops, "watch_pr", slow),
    )


def test_it_waits_for_a_delivery(world, monkeypatch):
    class Stop(Exception):
        pass

    def end(seconds):
        raise Stop

    def serve():
        with pytest.raises(Stop):
            supervisor.serve(world.ops)

    world.merged_upstream()
    monkeypatch.setattr(supervisor, "lock", lambda home: True)
    monkeypatch.setattr(supervisor.socket, "create_server", lambda *a: None)
    monkeypatch.setattr("cabana.web.app.run", lambda *a: None)
    monkeypatch.setattr(supervisor, "watch_loop", lambda ops: None)
    monkeypatch.setattr(supervisor, "time", SimpleNamespace(sleep=end))
    monkeypatch.setattr(supervisor.Supervisor, "refresh", lambda self: None)
    busy_during(
        world,
        monkeypatch,
        serve,
        lambda slow: monkeypatch.setattr(supervisor.Supervisor, "tick", slow),
    )


def test_reading_holds_nothing(world, web):
    with lock(world.home, "work"):
        assert web.get("/").status_code == 200


def test_a_merge_and_an_update_cannot_wait_for_each_other(world, web, monkeypatch):
    """An approval takes `work` and then `merge`. The updater only ever takes `work`, and does not
    block others while it waits."""
    world.merged_upstream()

    entered = []

    def approve(ops, item):
        entered.append(item)
        with locked(world.home, "merge"):
            time.sleep(0.3)

    monkeypatch.setattr("cabana.ops.Ops.approve", approve)
    threads = [
        threading.Thread(target=web.post, args=(f"/api/items/{n}/approve",)) for n in range(3)
    ]
    with locked(world.home, "merge"):  # `cabana approve` in a terminal, which takes no `work`
        for t in threads:
            t.start()
        assert service.wait_for(lambda: len(entered) == 3)
        updater = threading.Thread(target=update.update, args=(world.home,))
        updater.start()
        time.sleep(0.2)
        assert world.steps() == []
    for t in (*threads, updater):
        t.join(20)
        assert not t.is_alive()
    assert world.steps() == ["stop", "setup", "start"] and world.error() is None


def test_it_gives_up_when_cabana_stays_busy(world, monkeypatch):
    monkeypatch.setattr(update, "WAIT_SECONDS", 0.1)
    world.merged_upstream()
    with locked(world.home, "work", shared=True):
        update.update(world.home)
    assert "cabana was busy" in world.error()
    assert world.steps() == [] and world.serving


# what the page gets


def test_the_page_gets_the_problem_and_its_version(world, web):
    update.save(world.home, "a\nproblem")
    state = web.post("/api/tasks", json={"title": "Work", "project": ""}).json()
    assert state["update"] == {"running": False, "error": "a problem"}
    assert len(state["version"]) == 12


def test_the_guard_holds():
    with pytest.raises(AssertionError):
        service.loaded()
    with pytest.raises(AssertionError):
        update.spawn(None, None)
    assert service.LABEL != "local.cabana.serve"


def test_reinstalling_leaves_an_unchanged_plist_alone(world, monkeypatch):
    # macOS announces a rewritten file as a new background item.
    service.install(world.home)
    path = service.plist_path()
    os.utime(path, (1, 1))
    service.install(world.home)
    assert path.stat().st_mtime == 1
    monkeypatch.setattr(service.shutil, "which", lambda name, path=None: f"/moved/{name}")
    service.install(world.home)
    assert b"/moved/cabana" in path.read_bytes()


def test_a_git_hook_writes_the_same_plist_as_a_run_by_hand(tmp_path, monkeypatch):
    for folder in ("git-core", "bin"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "git").touch(mode=0o755)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    by_hand = service.definition(tmp_path, "cabana")
    monkeypatch.setenv("PATH", f"{tmp_path / 'git-core'}:{tmp_path / 'bin'}")
    assert service.definition(tmp_path, "cabana") == by_hand


# which version runs


def test_a_version_is_named_after_its_release(world, monkeypatch):
    head = world.head()
    assert update.name(head) == head[:7]
    sh("git", "tag", "other", cwd=world.repo)
    sh("git", "tag", "release-2026-01-02-0304", "HEAD~1", cwd=world.repo)
    assert update.name(head) == f"release-2026-01-02-0304 + 1 commit ({head[:7]})"
    sh("git", "tag", "release-2026-01-03-0304", cwd=world.repo)
    assert update.name(head) == "release-2026-01-03-0304"
    package = world.repo / "shipped"  # inside a checkout that is not cabana's
    package.mkdir()
    monkeypatch.setattr(config, "REPO", package)
    assert update.commit() is None


def test_the_page_and_doctor_name_the_version_that_runs(world, monkeypatch, capsys):
    old = world.head()
    web = TestClient(create_app(supervisor.Supervisor(world.ops)), base_url=HOST)
    monkeypatch.setattr(service, "ask", lambda home, path: web.get(path).content)
    (world.repo / "versions.toml").write_text('ao = "1"\ncursor-agent = "1"\n')
    cli.doctor(world.ops.cfg)
    assert f"ok    it runs {old[:7]}\n" in capsys.readouterr().out
    world.merged_upstream()
    sh("git", "merge", "-q", "--ff-only", "origin/main", cwd=world.repo)
    assert web.get("/api/version").json() == {"commit": old, "name": old[:7]}
    cli.doctor(world.ops.cfg)
    new = world.head()[:7]
    said = capsys.readouterr().out
    assert f"FAIL  it runs {old[:7]}, not {new} (cabana service install)\n" in said
