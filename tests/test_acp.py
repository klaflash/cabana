"""cabana's own runner, with a real host process and a fake agent that speaks ACP."""

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import FakeRunner, sh

from cabana import cli, config, projects, takeover
from cabana.config import CabanaError, Config, Project, Settings
from cabana.ops import Ops
from cabana.runner import adapters, chats, codex, cursor, host, processes
from cabana.runner.acp import AcpRunner
from cabana.runner.base import Model, RunnerError, SessionLost, SessionStatus, Tail
from cabana.runner.both import BothRunners
from cabana.store import Store
from cabana.supervisor import Supervisor
from cabana.web.app import doing_line
from cabana.worktree import git, worktree_for

FAKES = Path(__file__).parent / "fakes"
MODELS = {r: "big-1-low" for r in config.ROLES}
IDLE, WORKING, STOPPED = SessionStatus.IDLE, SessionStatus.WORKING, SessionStatus.STOPPED

# Seconds that no other run of these tests uses, to find a command by.
N1, N2, N3, N4, N5, N6, N7, N8, N9 = (f"{7100 + n}.{os.getpid()}" for n in range(1, 10))


def until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError("it did not happen in time")


def runs(seconds: str) -> bool:
    """A command `sleep SECONDS` is alive. Each test uses a number of its own."""
    return (
        subprocess.run(
            ["pgrep", "-f", f"^sleep {re.escape(seconds)}$"], check=False, capture_output=True
        ).returncode
        == 0
    )


@pytest.fixture
def home(monkeypatch):
    """Short, because the path of a socket may have only 104 characters."""
    path = Path(tempfile.mkdtemp(prefix="cab", dir="/tmp")).resolve()
    monkeypatch.setenv("PATH", f"{FAKES}:{os.environ['PATH']}")
    monkeypatch.setenv("CABANA_HOME", str(path))
    (path / "mine").mkdir()
    (path / "mine" / "cli-config.json").write_text('{"approvalMode": "allowlist"}')
    monkeypatch.setenv("CURSOR_CONFIG_DIR", str(path / "mine"))
    yield path
    end_host(path)
    for meta in chats.read(path).values():
        processes.end(tuple(x) for x in meta.get("family", []))
    shutil.rmtree(path)


def host_pid(home) -> int | None:
    p = subprocess.run(
        ["pgrep", "-f", f"host import main.* {home}$"], check=False, capture_output=True, text=True
    )
    return int(p.stdout.split()[0]) if p.stdout else None


def end_host(home) -> None:
    if pid := host_pid(home):
        os.kill(pid, signal.SIGKILL)
        until(lambda: host_pid(home) is None)


@pytest.fixture
def app(repo):
    return Project("app", repo, "app", harness="cursor", models=MODELS, runner="acp")


@pytest.fixture
def cfg(home, app):
    return Config(home, Settings("cursor", "chat", "auto", MODELS, {"app": app}))


@pytest.fixture
def acp(cfg):
    return AcpRunner(cfg)


@pytest.fixture
def lead(acp, app):
    """An idle chat."""
    id_ = acp.start(app, "T1 x", "say hello", "big-1-low", "cabana/T1-x")
    until(lambda: acp.status()[id_] is IDLE)
    return id_


def said(home, id_, role="agent"):
    return [x["text"] for x in chats.lines(home, id_) if x.get("role") == role]


def folder(home, id_):
    return chats.folder(home) / id_


def test_a_chat_is_stored_for_agents(acp, home, lead, app):
    assert said(home, lead) == ["hello"] and said(home, lead, "user") == ["say hello"]
    acp.send(lead, "say one\nrun 0\nsay two")
    until(lambda: said(home, lead)[-1:] == ["two"] and acp.status()[lead] is IDLE)
    [call] = [x for x in chats.lines(home, lead) if "tool" in x]
    assert call | {"at": 0} == {
        "at": 0,
        "tool": "0001",
        "kind": "execute",
        "for": "sleep 0; echo done",
        "result": "exit 0",
    }
    full = json.loads((folder(home, lead) / "tools" / "0001.json").read_text())
    assert full["output"]["stdout"] == "done\n"
    assert acp.tail(lead) == Tail("hello\n\none\n\ntwo")
    assert acp.url(app, lead) is None


def test_only_the_user_can_read_it(home, lead):
    assert chats.folder(home).stat().st_mode & 0o777 == 0o700
    assert folder(home, lead).stat().st_mode & 0o777 == 0o700
    assert host.socket_path(home).stat().st_mode & 0o777 == 0o600
    copy = folder(home, lead) / "cursor" / "cli-config.json"
    assert copy.stat().st_mode & 0o777 == 0o600
    assert "allowlist" in copy.read_text()


def test_what_the_agent_gets(acp, home, lead, app, monkeypatch):
    acp.send(lead, "env CABANA_CHAT_ID\nenv AO_SESSION_ID\nenv GIT_CONFIG_KEY_0\nask")
    until(lambda: "allow_once" in "".join(said(home, lead)))
    text = "".join(said(home, lead))
    assert f"CABANA_CHAT_ID={lead}" in text and "pushInsteadOf" in text
    tree = worktree_for(app.path, "cabana/T1-x")
    assert "Shell(git push)" in (tree / ".cursor/cli.json").read_text()
    # A file of the agent is not readable by the user alone.
    assert (tree / ".git").stat().st_mode & 0o044


def test_the_host_forgets_the_chat_that_started_it(acp, home, app, monkeypatch):
    monkeypatch.setenv("AO_SESSION_ID", "other")
    monkeypatch.setenv("CABANA_CHAT_ID", "acp-other")
    id_ = acp.start(app, "x", "env AO_SESSION_ID\nenv CABANA_CHAT_ID", "big-1-low", "b")
    until(lambda: said(home, id_))
    assert "AO_SESSION_ID=None" in said(home, id_)[0]
    assert f"CABANA_CHAT_ID={id_}" in said(home, id_)[0]


def test_a_message_during_a_turn_waits(acp, home, lead):
    acp.send(lead, "run 0.5\nsay first")
    acp.send(lead, "say second")
    assert acp.status()[lead] is WORKING
    until(lambda: said(home, lead)[-1] == "second")
    assert said(home, lead) == ["hello", "first", "second"]


def test_interrupt_ends_the_turn_and_its_command(acp, home, lead):
    acp.send(lead, f"run {N1}\nsay never")
    until(lambda: runs(N1))
    assert acp.interrupt(lead) is True
    until(lambda: acp.status()[lead] is IDLE)
    until(lambda: not runs(N1))
    acp.send(lead, "say again")
    until(lambda: said(home, lead)[-1] == "again")


def test_stop_and_resume(acp, home, lead):
    acp.send(lead, f"start {N2}\nrun {N3}")
    until(lambda: runs(N2) and runs(N3))
    acp.stop(lead)
    assert acp.status()[lead] is STOPPED and not runs(N2) and not runs(N3)
    assert acp.interrupt(lead) is False
    with pytest.raises(RunnerError, match="Resume it first"):
        acp.send(lead, "x")
    acp.resume(lead)
    acp.send(lead, "history")
    until(lambda: "say hello" in said(home, lead)[-1])
    assert "from before" not in " ".join(said(home, lead))  # what Cursor repeats


def test_an_agent_that_dies(acp, home, lead):
    acp.send(lead, f"start {N4}\nrun 2.5\ncrash")
    until(lambda: acp.status()[lead] is STOPPED)
    until(lambda: not runs(N4))
    assert "Cursor's process ended." in said(home, lead, "error")
    acp.resume(lead)
    acp.send(lead, "say back")
    until(lambda: said(home, lead)[-1] == "back")


def test_a_turn_that_fails(acp, home, lead):
    acp.send(lead, "fail")
    until(lambda: said(home, lead, "error"))
    assert "no network" in acp.tail(lead).error
    until(lambda: acp.status()[lead] is IDLE)


def test_a_host_that_dies(acp, home, lead):
    acp.send(lead, f"run {N5}")
    until(lambda: runs(N5))
    time.sleep(host.SAMPLE_SECONDS + 0.5)  # it notes what runs every few seconds
    end_host(home)
    assert runs(N5)
    assert acp.status()[lead] is STOPPED  # without starting a host
    assert host_pid(home) is None
    acp.resume(lead)
    assert not runs(N5)
    acp.send(lead, "say back")
    until(lambda: said(home, lead)[-1] == "back")


def test_a_new_version_replaces_the_host_once_idle(acp, home, lead, monkeypatch):
    old = host_pid(home)
    acp.send(lead, "run 1")
    monkeypatch.setattr(host, "version", lambda: "new")
    assert acp.status()[lead] is WORKING and host_pid(home) == old
    until(lambda: acp.status()[lead] is STOPPED)
    until(lambda: host_pid(home) is None)
    acp.resume(lead)
    assert host_pid(home) != old


def test_a_host_that_ends_answers_those_who_wait(acp, home, lead):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(10)
        s.connect(str(host.socket_path(home)))
        assert acp._ask("retire", {}, 10) is True
        with s.makefile("rw") as f:
            f.write(json.dumps({"do": "status", "args": {}}) + "\n")
            f.flush()
            assert json.loads(f.readline()) == {"closing": True}
    until(lambda: host_pid(home) is None)


def test_a_lost_chat(acp, home, lead):
    acp.stop(lead)
    (folder(home, lead) / "cursor" / "session.json").unlink()
    with pytest.raises(SessionLost):
        acp.resume(lead)
    with pytest.raises(SessionLost):
        acp.resume("acp-unknown")
    acp.discard(lead)
    assert acp.status()[lead] is SessionStatus.GONE
    assert said(home, lead) == ["hello"]


# models
@pytest.mark.parametrize(
    ("name", "parts"),
    [
        ("claude-opus-5-6-low", ("claude-opus-5-6", "low", False, False)),
        ("claude-opus-5-5-low-fast", ("claude-opus-5-5", "low", False, True)),
        ("claude-opus-5-thinking-high", ("claude-opus-5", "high", True, False)),
        ("claude-4.6-sonnet-max-thinking", ("claude-sonnet-4-6", "max", True, False)),
        ("claude-4-sonnet", ("claude-sonnet-4", "", False, False)),
        ("cursor-grok-4.6-xhigh-fast", ("grok-4.6", "xhigh", False, True)),
        ("gpt-5.5-extra-high", ("gpt-5.5", "xhigh", False, False)),
        ("gemini-3.1-pro", ("gemini-3.1-pro", "", False, False)),
        ("auto", ("default", "", False, False)),
    ],
)
def test_model_names(name, parts):
    assert cursor.split(name) == parts


def test_the_model_is_set_exactly(acp, home, lead, app):
    picked = json.loads((folder(home, lead) / "cursor" / "model.json").read_text())
    assert picked == {"model": "big-1", "effort": "low", "fast": "false"}


@pytest.mark.parametrize("model", ["big-3-low", "big-1-max", "small-2-low", "small-2-fast"])
def test_an_unknown_model_never_starts(acp, home, app, model):
    with pytest.raises(RunnerError, match="Cursor has no model"):
        acp.start(app, "x", "say x", model, "cabana/T2-y")
    assert chats.read(home) == {}
    assert not repo_has(app, "cabana/T2-y") and worktree_for(app.path, "cabana/T2-y") is None


def repo_has(app, branch):
    return bool(git(app.path, "for-each-ref", f"refs/heads/{branch}"))


def test_a_failed_start_keeps_the_work_of_a_lost_chat(acp, app):
    git(app.path, "branch", "old")
    with pytest.raises(RunnerError):
        acp.start(app, "x", "say x", "nope", "old")
    assert repo_has(app, "old") and worktree_for(app.path, "old") is None


def test_setup_runs_in_the_new_folder(acp, app):
    with pytest.raises(RunnerError, match="`echo no; false` failed: no"):
        acp.start(replace(app, setup=["echo no; false"]), "x", "say x", "big-1-low", "b")
    assert not repo_has(app, "b")
    acp.start(replace(app, setup=["touch made"]), "x", "say x", "big-1-low", "b")
    assert (worktree_for(app.path, "b") / "made").exists()


# sub-agents
def test_two_that_end_together_wake_the_lead_once(acp, home, lead, app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    acp.start_subagent(app, "Researcher: a", "run 1.5\nsay found a", "big-1-low")
    acp.start_subagent(app, "Researcher: b", "run 1\nsay found b", "small-2")
    assert acp.status()[lead] is WORKING  # or the supervisor would remind it
    a, b = acp.subagents(lead)
    assert (a.name, a.state, a.model) == ("Researcher: a", "working", "big-1-low")
    until(lambda: len(said(home, lead, "user")) == 2)
    woke = said(home, lead, "user")[1]
    assert "found a" in woke and "found b" in woke
    a, b = acp.subagents(lead)
    assert (a.state, b.state) == ("done", "done") and a.active_at
    until(lambda: acp.status()[lead] is IDLE)
    assert len(said(home, lead, "user")) == 2


def test_interrupt_ends_the_sub_agents(acp, home, lead, app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    acp.start_subagent(app, "Builder: a", f"run {N6}", "big-1-low")
    until(lambda: runs(N6))
    acp.interrupt(lead)
    until(lambda: not runs(N6))
    [a] = acp.subagents(lead)
    assert a.state == "stopped" and acp.status()[lead] is IDLE
    time.sleep(host.TOGETHER_SECONDS + 0.5)
    assert said(home, lead, "user") == ["say hello"]


def test_one_that_fails_says_so(acp, home, lead, app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    acp.start_subagent(app, "Builder: a", "crash", "big-1-low")
    until(lambda: len(said(home, lead, "user")) == 2)
    assert '"Builder: a" failed' in said(home, lead, "user")[1]
    assert acp.subagents(lead)[0].state == "failed"


def test_one_that_the_host_took_along(acp, home, lead, app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    acp.start_subagent(app, "Builder: a", f"run {N7}", "big-1-low")
    until(lambda: runs(N7))
    time.sleep(host.SAMPLE_SECONDS + 0.5)
    end_host(home)
    acp.resume(lead)
    assert not runs(N7) and acp.subagents(lead)[0].state == "failed"
    acp.send(lead, "say back")
    until(lambda: any("It was cut off." in x for x in said(home, lead, "user")))


def test_one_in_its_own_worktree(acp, home, lead, app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    own = worktree_for(app.path, "cabana/T1-x")
    sh("git", "commit", "--allow-empty", "-m", "part one", cwd=own)
    for n in "ab":
        acp.start_subagent(app, f"Builder: {n}", "say ok", "big-1-low", worktree=True)
    metas = [m for m in chats.read(home).values() if m.get("tree")]
    tree, other = (Path(m["cwd"]) for m in metas)
    assert "part one" in git(tree, "log", "--format=%s")
    (other / "f").write_text("x")
    sh("git", "add", "f", cwd=other)
    sh("git", "commit", "-m", "not taken over", cwd=other)
    acp.discard(lead)
    assert not tree.exists() and not other.exists()
    assert not repo_has(app, metas[0]["tree"]) and repo_has(app, metas[1]["tree"])


def test_what_it_does_now(acp, home, lead):
    assert acp.doing() == {}
    acp.send(lead, f"say looking\nrun {N8}")
    now = until(lambda: (d := acp.doing().get(lead)) and d["for"] and d)
    assert now["for"] == f"sleep {N8}; echo done" and now["kind"] == "execute"
    assert now["recent"] == [{"text": "hello"}, {"text": "looking"}]


def test_a_command_that_has_not_arrived_has_no_name(acp, app, lead):
    acp.send(lead, "unnamed")
    now = until(lambda: (d := acp.doing().get(lead)) and d["since"] and d)
    assert now["kind"] == "execute" and now["for"] == ""
    assert doing_line(now, app) == "Running a command"


# Claude Code
def adapt(home, adapter, tool):
    """Put a fake adapter and its agent where cabana looks for them."""
    bin_ = adapters.program(home, adapter)
    bin_.parent.mkdir(parents=True)
    shutil.copy(FAKES / adapter, bin_)
    (home / "bin").mkdir(exist_ok=True)
    (home / "bin" / tool).write_text("#!/bin/sh\n")
    (home / "bin" / tool).chmod(0o755)
    os.environ["PATH"] = f"{home / 'bin'}:{os.environ['PATH']}"  # `home` puts it back


@pytest.fixture
def claude_app(home, app):
    adapt(home, "claude-agent-acp", "claude")
    models = {r: "claude-opus-5-6@low" for r in config.ROLES}
    return replace(app, harness="claude-code", models=models)


@pytest.fixture
def codex_app(home, app):
    adapt(home, "codex-acp", "codex")
    models = {r: "gpt-6-luna@low" for r in config.ROLES}
    return replace(app, harness="codex", models=models)


@pytest.fixture
def opus(acp, claude_app):
    """An idle chat."""
    id_ = acp.start(claude_app, "T1 x", "say hello", "claude-opus-5-6@low", "cabana/T1-x")
    until(lambda: acp.status()[id_] is IDLE)
    return id_


def test_claude_code_runs_a_turn(acp, home, opus):
    acp.send(opus, "picked\nenv CABANA_CHAT_ID\nenv CLAUDE_CODE_DISABLE_BACKGROUND_TASKS")
    until(lambda: len(said(home, opus)) == 2)
    text = said(home, opus)[-1]
    assert "opus low auto" in text  # its name for claude-opus-5-6
    assert f"CABANA_CHAT_ID={opus}" in text and "BACKGROUND_TASKS=1" in text
    acp.send(opus, "run 0\nexit 3")
    until(lambda: acp.status()[opus] is IDLE and len(said(home, opus, "user")) == 3)
    calls = [x for x in chats.lines(home, opus) if "tool" in x]
    assert [(c["for"], c["result"]) for c in calls] == [
        ("sleep 0; echo done", "completed"),
        ("exit 3", "exit 3"),
    ]


def test_claude_code_keeps_its_model_and_effort_when_loaded(acp, home, opus):
    acp.stop(opus)
    acp.resume(opus)
    acp.send(opus, "picked\nhistory")
    until(lambda: len(said(home, opus)) == 2)
    assert "opus low auto" in said(home, opus)[-1] and "say hello" in said(home, opus)[-1]


def test_a_refused_call_of_claude_code_is_over(acp, home, opus):
    acp.send(opus, "refused\nsay next\nrun 1")
    now = until(lambda: (d := acp.doing().get(opus)) and "sleep" in d["for"] and d)
    assert now["recent"][-1] == {"text": "next"}
    until(lambda: acp.status()[opus] is IDLE)
    calls = [x for x in chats.lines(home, opus) if "tool" in x]
    assert [(c["for"], c["result"]) for c in calls] == [
        ("git push", "failed"),
        ("sleep 1; echo done", "completed"),
    ]


def test_the_cost_of_claude_code_is_its_last_total(acp, home, opus):
    until(lambda: acp.costs()[opus].usd == 0.25)
    acp.stop(opus)
    acp.resume(opus)
    acp.send(opus, "say more")
    until(lambda: acp.costs()[opus].usd == 0.5)
    assert acp.costs()[opus].complete
    acp.stop(opus)
    (home / "claude-session.json").write_text('{"said": [], "cost": 0}')  # it was killed
    acp.resume(opus)
    for total in (0.75, 1.0):
        acp.send(opus, "say more")
        until(lambda total=total: acp.costs()[opus].usd == total)


def test_stop_ends_what_claude_code_left_behind(acp, home, opus):
    acp.send(opus, f"start {N9}\nrun 30")
    left = ["pgrep", "-f", f"time.sleep.{re.escape(N9)}"]
    until(lambda: subprocess.run(left, check=False, capture_output=True).returncode == 0)
    assert acp.interrupt(opus) is True
    assert acp.status()[opus] is STOPPED
    until(lambda: subprocess.run(left, check=False, capture_output=True).returncode == 1)
    acp.resume(opus)
    acp.send(opus, "say back")
    until(lambda: said(home, opus)[-1] == "back")


def test_a_lost_chat_of_claude_code(acp, home, opus):
    acp.stop(opus)
    (home / "claude-session.json").unlink()
    with pytest.raises(SessionLost):
        acp.resume(opus)


@pytest.mark.parametrize("model", ["claude-opus-9@low", "claude-opus-5-6@huge"])
def test_claude_code_never_starts_on_another_model(acp, home, claude_app, model):
    with pytest.raises(RunnerError, match="Claude Code has no"):
        acp.start(claude_app, "x", "say x", model, "cabana/T2-y")
    assert chats.read(home) == {}


def test_a_sub_agent_of_claude_code(acp, home, opus, claude_app, monkeypatch):
    monkeypatch.setenv("CABANA_CHAT_ID", opus)
    acp.start_subagent(claude_app, "Researcher: a", "say found a", "claude-sonnet-5-6@high")
    until(lambda: len(said(home, opus, "user")) == 2)
    assert "found a" in said(home, opus, "user")[1]
    assert acp.subagents(opus)[0].state == "done"


def test_the_models_of_claude_code(both, claude_app):
    assert both.runner.models("claude-code") == [
        Model("claude-opus-5-6", "Claude Opus 5.6", ["low", "medium"]),
        Model("claude-sonnet-5-6", "Claude Sonnet 5.6", ["low", "high"]),
        Model("claude-opus-5-5", "Claude Opus 5.5", ["low", "medium"]),
    ]


def test_a_task_on_claude_code_runs_without_orchestrator(both, claude_app):
    task = both.store.new_task("One", "app", name="One")
    both.store.set("task", task, lead_agent="claude-code")
    both.start(task)
    s = both.store.session(task)
    assert s["runner_id"].startswith("acp-") and s["agent"] == "claude-code"
    assert both.runner.by["ao"].started == []
    both.stop(task)
    assert both.runner.status_of(s["runner_id"]) is STOPPED


def test_the_adapter_is_installed_once(home, monkeypatch):
    bin_ = home / "npm-bin"
    bin_.mkdir()
    npm = "#!/bin/sh\necho x >> $CABANA_HOME/installs\nmkdir -p node_modules/.bin\n"
    for name, text in {
        "node": "#!/bin/sh\necho v22.1.0\n",
        "npm": f"{npm}touch node_modules/.bin/claude-agent-acp\n",
    }.items():
        (bin_ / name).write_text(text)
        (bin_ / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:/usr/bin:/bin")
    assert (
        adapters.install(home, "claude-agent-acp") is True
        and adapters.install(home, "claude-agent-acp") is False
    )
    assert (home / "installs").read_text() == "x\n" and adapters.program(
        home, "claude-agent-acp"
    ).exists()
    shutil.rmtree(adapters.folder(home, "claude-agent-acp"))
    (bin_ / "npm").write_text("#!/bin/sh\necho no network >&2\nexit 1\n")
    with pytest.raises(RunnerError, match="no network"):
        adapters.install(home, "claude-agent-acp")
    (bin_ / "node").write_text("#!/bin/sh\necho v20.0.0\n")
    with pytest.raises(RunnerError, match="Node 22"):
        adapters.install(home, "claude-agent-acp")
    assert list((home / "adapters").iterdir()) == []


def test_old_adapter_versions_go_once_no_chat_runs_them(home):
    def put(folder):
        program = folder / "node_modules" / ".bin" / "codex-acp"
        program.parent.mkdir(parents=True)
        program.write_text("import time; time.sleep(60)")
        return program

    names = ["claude-agent-acp", "codex-acp"]
    pinned = adapters.folder(home, "codex-acp")
    unused, running = (home / "adapters" / f"codex-acp-0.0.{n}" for n in (1, 2))
    making = home / "adapters" / "new-abc"
    put(pinned), put(unused), put(making)
    with subprocess.Popen([sys.executable, str(put(running))]) as chat:
        try:
            assert adapters.old(home, names) == [unused, running]
            assert adapters.prune(home, names) == [unused]
        finally:
            chat.kill()
    assert adapters.prune(home, names) == [running]
    assert sorted((home / "adapters").iterdir()) == sorted([pinned, making])


def test_old_adapter_versions_stay_if_the_processes_are_unknown(home, monkeypatch):
    unused = home / "adapters" / "codex-acp-0.0.1"
    unused.mkdir(parents=True)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", "")
        assert adapters.prune(home, ["codex-acp"]) == [] and unused.exists()


# Codex
@pytest.fixture
def luna(acp, codex_app):
    """An idle chat."""
    id_ = acp.start(codex_app, "T1 x", "say hello", "gpt-6-luna@low", "cabana/T1-x")
    until(lambda: acp.status()[id_] is IDLE)
    return id_


def test_codex_runs_a_turn(acp, home, luna):
    acp.send(luna, "picked\nenv CABANA_CHAT_ID\nrun 0\nexit 3")
    until(lambda: acp.status()[luna] is IDLE and len(said(home, luna)) == 2)
    assert "gpt-6-luna low off agent" in said(home, luna)[-1]
    assert f"CABANA_CHAT_ID={luna}" in said(home, luna)[-1]
    calls = [x for x in chats.lines(home, luna) if "tool" in x]
    assert [(c["for"], c["result"]) for c in calls] == [
        ("sleep 0; echo one; echo two", "exit 0"),
        ("exit 3", "exit 3"),
    ]
    full = json.loads((folder(home, luna) / "tools" / "0001.json").read_text())
    assert full["output"] == "one\ntwo\n"  # it came in two pieces


def test_codex_keeps_its_model_and_effort_when_loaded(acp, home, luna):
    acp.stop(luna)
    acp.resume(luna)
    acp.send(luna, "picked\nhistory")
    until(lambda: len(said(home, luna)) == 2)
    assert "gpt-6-luna low off agent" in said(home, luna)[-1]
    assert "say hello" in said(home, luna)[-1]


def test_a_quick_task_on_codex_is_fast_also_when_loaded(acp, home, codex_app):
    id_ = acp.start(codex_app, "x", "picked", "gpt-6-luna@low", "b", fast=True)
    until(lambda: said(home, id_) == ["gpt-6-luna low fast agent"])
    until(lambda: acp.costs()[id_].usd == pytest.approx(1.22))  # twice the price
    acp.stop(id_)
    acp.resume(id_)
    acp.send(id_, "picked")
    until(lambda: said(home, id_)[1:] == ["gpt-6-luna low fast agent"])


def test_the_cost_of_codex_adds_up(acp, home, luna, codex_app):
    until(lambda: acp.costs()[luna].usd == pytest.approx(0.61))  # 0.1 + 0.01 + 0.5
    acp.stop(luna)
    acp.resume(luna)
    acp.send(luna, "say more")
    until(lambda: acp.costs()[luna].usd == pytest.approx(1.22))
    assert acp.costs()[luna].complete
    other = acp.start(codex_app, "x", "say x", "big-9@low", "b")
    until(lambda: other in acp.costs())
    assert not acp.costs()[other].complete  # no known price


def test_codex_without_usage_left(acp, home, luna):
    acp.send(luna, "limit")
    until(lambda: said(home, luna, "error"))
    tail = acp.tail(luna)
    assert tail.limit and tail.every and tail.resets == "2027-01-01T20:00:00Z"
    assert tail.error.startswith("You’ve hit your usage limit")
    acp.send(luna, "say back")
    until(lambda: said(home, luna)[-1] == "back")
    assert not acp.tail(luna).limit


def test_a_lost_chat_of_codex(acp, home, luna):
    acp.stop(luna)
    (home / "codex-session.json").unlink()
    with pytest.raises(SessionLost):
        acp.resume(luna)


@pytest.mark.parametrize("model", ["gpt-9@low", "gpt-6-luna@huge"])
def test_codex_never_starts_on_another_model(acp, home, codex_app, model):
    with pytest.raises(RunnerError, match="Codex has no"):
        acp.start(codex_app, "x", "say x", model, "cabana/T2-y")
    assert chats.read(home) == {}


def test_the_models_of_codex(acp, codex_app):
    efforts = ["low", "medium", "high"]
    assert acp.models("codex") == [
        Model("gpt-6.3-astra", "GPT-6.3 Astra", efforts),
        Model("big-9", "GPT-9 Big", efforts),
        Model("gpt-6-luna", "GPT-6 Luna", efforts),
    ]


def test_codex_gets_nothing_of_the_chat_that_started_the_host(codex_app, home):
    given = {"PATH": os.environ["PATH"], "CODEX_SANDBOX": "x", "CODEX_HOME": "/c"}
    env = codex.env(home, given, {"model": "gpt-6-luna"})
    assert "CODEX_SANDBOX" not in env and env["CODEX_HOME"] == "/c"
    assert json.loads(env["CODEX_CONFIG"]) == {"model": "gpt-6-luna"}  # your own effort counts


# beside Orchestrator
@pytest.fixture
def both(cfg):
    ops = Ops(cfg, Store(cfg.home / "cabana.db"), BothRunners(cfg, ao=FakeRunner()))
    return ops


def test_a_task_runs_from_start_to_done(both, home, capsys):
    task = both.store.new_task("Add login", "app", name="Login")
    both.start(task)
    s = both.store.session(task)
    assert s["runner_id"].startswith("acp-")
    Supervisor(both).tick()
    cli.list_chats(both.cfg, both.store, task)
    shown = capsys.readouterr().out
    assert f"Lead (big-1-low, idle): {folder(home, s['runner_id'])}" in shown.replace(
        "working", "idle"
    )
    assert both.chat_url(both.store.task(task), s) is None
    both.done(task, force=True)
    assert both.runner.status_of(s["runner_id"]) is STOPPED


def test_a_local_merge_clears_its_folder(both, app):
    task = both.store.new_task("One", "app", name="One")
    both.start(task)
    branch = both.store.task(task)["branch"]
    tree = worktree_for(app.path, branch)
    (tree / "f").write_text("x\n")
    sh("git", "add", "f", cwd=tree)
    sh("git", "commit", "-m", "f", cwd=tree)
    item = {"title": "Add f", "brief": "Adds f.", "summary": "f", "try_it": ""}
    question = both.request_push(task, json.dumps(item | {"risks": [], "decided": []}))
    both.approve(question)
    assert tree.exists()
    both.clear_branches()
    assert not tree.exists() and not repo_has(app, branch)
    assert both.store.events(task, "branch")[-1]["body"] == f"{branch} was deleted here"


def test_one_runner_down_leaves_the_other(both, home):
    ao, acp_task = both.runner.by["ao"], both.store.new_task("One", "app", name="One")
    both.start(acp_task)
    ao_task = both.store.new_task("Two", "app", name="Two")
    rid = ao.start(both.cfg.project("app"), "Two", "x", "m", "b")
    both.store.add_session(ao_task, rid, "m", "cursor")
    both.store.set("session", both.store.session(ao_task)["id"], status="working")
    both.store.add_message(ao_task, "answer", "wait")
    ao.down = True
    sup = Supervisor(both)
    for _ in range(6):
        sup.tick()
    assert sup.error == "ao is down"
    assert both.store.session(ao_task)["status"] == "working"
    assert both.store.session(ao_task)["runner_id"] == rid
    assert both.store.pending(ao_task)[0]["error"] is None
    assert both.store.session(acp_task)["status"] in ("idle", "working")
    with pytest.raises(RunnerError):
        both.runner.status_of(rid)


def test_a_started_task_keeps_its_runner(both, app):
    task = both.store.new_task("One", "app", name="One")
    both.start(task)
    now = both.cfg.now
    both.cfg.now = replace(now, projects={"app": replace(now.projects["app"], runner="ao")})
    assert both._setup(both.store.task(task)).runner == "acp"
    new = both.store.new_task("Two", "app", name="Two")
    assert both._setup(both.store.task(new)).runner == "ao"


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_another_agent_also_runs_without_orchestrator(both, agent):
    task = both.store.new_task("One", "app", name="One")
    both.store.set("task", task, lead_agent=agent)
    assert both._setup(both.store.task(task)).runner == "acp"


def test_another_agent_makes_the_project_known_to_orchestrator(both):
    ao = both.runner.by["ao"]
    project = both.cfg.now.projects["app"]
    assert both.runner.register(project) == "" and ao.registered == []
    codex = replace(project, runner="ao", harness="codex", runner_project="")
    both.runner.start(codex, "One", "x", "m", "b")
    assert ao.registered == [("repo", "codex")] and len(ao.started) == 1


def test_a_project_on_orchestrator_is_not_registered_at_each_start(both):
    ao, now = both.runner.by["ao"], both.cfg.now
    known = replace(now.projects["app"], runner="ao", runner_project="app")
    both.cfg.now = replace(now, projects={"app": known})
    both.runner.start(known, "One", "x", "m", "b")
    assert ao.registered == []


def test_a_project_is_added_without_orchestrator(both, home, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    both.runner.by["ao"].down = True
    path = tmp_path / "new"
    path.mkdir()
    sh("git", "init", "-b", "main", cwd=path)
    sh("git", "config", "user.email", "t@example.com", cwd=path)
    sh("git", "config", "user.name", "t", cwd=path)
    sh("git", "commit", "--allow-empty", "-m", "x", cwd=path)
    (home / "config.toml").write_text((config.REPO / "config.example.toml").read_text())
    cfg = config.load()
    projects.add(cfg, both.runner, path, "new", "main", runs_on="acp")
    p = config.load().projects["new"]
    assert (p.runner, p.runner_project) == ("acp", "")
    assert "runner_project" not in (home / "config.toml").read_text()


def test_the_models_come_from_cursor(both, monkeypatch):
    both.runner.by["ao"].down = True
    assert both.runner.models("cursor") == [
        Model("auto", "Auto", []),
        Model("big-1-low", "Big 1 - Low", []),
    ]
    now = both.cfg.now
    both.cfg.now = replace(now, projects={"app": replace(now.projects["app"], runner="ao")})
    with pytest.raises(RunnerError, match="ao is down"):
        both.runner.models("codex")
    monkeypatch.setenv("FAKE_LOGGED_OUT", "1")
    with pytest.raises(RunnerError, match="list its models: Not logged in"):
        both.runner.models("cursor")


def test_a_lost_chat_goes_on_in_a_new_one(both, home):
    task = both.store.new_task("One", "app", name="One")
    both.start(task)
    old = both.store.session(task)["runner_id"]
    until(lambda: both.runner.status_of(old) is IDLE)
    both.runner.discard(old)
    both._reopen(task, "say new")
    new = both.store.session(task)["runner_id"]
    assert new != old and new.startswith("acp-")


def test_a_stopped_task_goes_on_with_another_agent(both, app, codex_app, home, monkeypatch):
    task = both.store.new_task("One", "app", name="One")
    both.start(task)
    lead, branch = both.store.session(task)["runner_id"], both.store.task(task)["branch"]
    monkeypatch.setenv("CABANA_CHAT_ID", lead)
    for name in ("new", "same"):
        both.runner.start_subagent(app, f"Builder: {name}", "say ok", "big-1-low", worktree=True)
    new, same = (a.branch for a in both.runner.subagents(lead))
    until(lambda: all(a.state == "done" for a in both.runner.subagents(lead)))
    until(lambda: both.runner.status_of(lead) is IDLE)
    (worktree_for(app.path, new) / "part.txt").write_text("x")
    (worktree_for(app.path, branch) / "own.txt").write_text("x")
    both.store.end_turn(task)
    both.store.add_item(task, "stopped", "Stopped early twice", "last words")
    takeover.start(both, task, "codex")
    s = both.store.session(task)
    assert s["runner_id"] != lead and both.runner.by["ao"].started == []
    prompt = said(home, s["runner_id"], "user")[0]
    assert worktree_for(app.path, branch)
    assert git(app.path, "show", f"{branch}:own.txt") == "x"
    assert git(app.path, "show", f"{new}:part.txt") == "x"
    assert repo_has(app, same)  # the runner deletes it with the chat
    assert f"- `{new}` (Builder: new): 1 commit not on yours, the last one unfinished" in prompt
    assert f"- `{same}` (Builder: same): all of it is on yours" in prompt
    assert s["agent"] == "codex"


def test_no_host_for_projects_on_orchestrator(home, cfg):
    runner = BothRunners(cfg, ao=FakeRunner())
    assert runner.status() == {} and runner.subagents() == [] and runner.doing() == {}
    assert host_pid(home) is None and not chats.folder(home).exists()


def test_an_agent_may_not_approve(monkeypatch, home):
    monkeypatch.setenv("CABANA_CHAT_ID", "acp-1")
    with pytest.raises(CabanaError, match="for the user, not an agent"):
        cli.run(cli.parser().parse_args(["approve", "Q1"]))


def test_details_go_after_30_days(both, home):
    ids = []
    for days in (31, 29):
        task = both.store.new_task("One", "app", name="One")
        id_ = f"acp-{days}"
        chat = chats.Chat.create(home, id_, name="x", state="stopped", cwd=str(home))
        chat.add(role="agent", text="kept")
        chats.Chat.create(home, f"{id_}-sub", name="y", parent=id_, cwd=str(home))
        both.store.add_session(task, id_, "m", "cursor")
        ended = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        both.store.set("task", task, state="done", done_at=ended)
        ids.append(id_)
    both.forget_details()
    for id_, kept in zip(ids, (False, True), strict=True):
        for one in (id_, f"{id_}-sub"):
            assert (folder(home, one) / "tools").exists() is kept
            assert (folder(home, one) / "cursor").exists() is kept
        assert said(home, id_) == ["kept"]


def test_the_setting(tmp_path):
    text = (config.REPO / "config.example.toml").read_text()
    text += f'\n[projects.x]\npath = "{tmp_path}"\nrunner_project = "x"\nrunner = '
    assert config.parse(tmp_path, text + '"acp"').now.projects["x"].runner == "acp"
    with pytest.raises(CabanaError, match="must be ao or acp"):
        config.parse(tmp_path, text + '"other"')
    more = "\nharness = \"codex\"\nmodels = {lead='a', cheap='a', strong='a', review='a'}"
    config.parse(tmp_path, text + '"acp"' + more)


@pytest.mark.parametrize("ends", ["\n", "\r\n"])
def test_saving_the_setting(tmp_path, ends):
    file = tmp_path / "config.toml"
    text = (config.REPO / "config.example.toml").read_text()
    text += f'\n[projects.x]  # mine\npath = "{tmp_path}"\n'
    file.write_bytes(text.replace("\n", ends).encode())
    models = {r: "a" for r in config.ROLES}
    config.save_models(tmp_path, "x", None, None, "acp")
    assert config.load(tmp_path).projects["x"].runner == "acp"
    config.save_models(tmp_path, "x", "codex", models)  # another agent keeps the choice
    assert config.load(tmp_path).projects["x"].runner == "acp"
    config.save_models(tmp_path, "x", None, None, "ao")
    assert config.load(tmp_path).projects["x"].runner == "ao"
    left = file.read_bytes().decode()
    assert "# mine" in left and 'runner = "acp"' not in left
    with pytest.raises(CabanaError, match="must be ao or acp"):
        config.save_models(tmp_path, "x", None, None, "other")
