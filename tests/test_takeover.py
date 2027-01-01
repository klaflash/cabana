"""Continue a stopped task on another agent."""

import json
import subprocess

import pytest
from conftest import sh
from test_cabana import question
from test_web import web  # noqa: F401

from cabana import cli, takeover
from cabana.config import CabanaError
from cabana.runner.ao import AoRunner
from cabana.runner.base import RunnerError, SessionStatus, Subagent
from cabana.web.app import view
from cabana.worktree import worktree_for


def out(cwd, *args):
    p = subprocess.run(("git", *args), cwd=cwd, check=True, capture_output=True, text=True)
    return p.stdout.strip()


def commit(cwd, name, text="x"):
    (cwd / name).write_text(text)
    sh("git", "add", name, cwd=cwd)
    sh("git", "commit", "-m", f"add {name}", cwd=cwd)


@pytest.fixture
def stopped(ops, task, repo, tmp_path):
    """A task whose agent stopped, with its own worktree. Returns the worktree."""
    ops.start(task)
    folder = tmp_path / "lead"
    sh("git", "worktree", "add", "-b", ops.store.task(task)["branch"], str(folder), cwd=repo)
    stop(ops, task)
    return folder


def stop(ops, task):
    ops.store.end_turn(task)
    return ops.store.add_item(task, "stopped", "Cursor's plan has no usage left", "last words")


def part(ops, repo, tmp_path, name="part-1", parent="s1", state="done"):
    folder = tmp_path / name
    sh("git", "worktree", "add", "-b", name, str(folder), cwd=repo)
    helper = Subagent(f"a-{name}", parent, f"Builder: {name}", "m", state, branch=name)
    ops.runner.helpers.append(helper)
    ops.runner.sessions[helper.id] = SessionStatus.IDLE
    return folder


def prompt(ops):
    return ops.runner.started[-1][1]


def test_it_goes_on_in_a_new_chat_on_the_same_branch(ops, task, stopped, repo):
    commit(stopped, "done.txt")
    branch = ops.store.task(task)["branch"]
    tip = out(repo, "rev-parse", branch)
    takeover.start(ops, task, "codex")
    s = ops.store.session(task)
    model = ops.cfg.now.standard("app", "lead", "codex")["model"]
    assert ops.runner.started[-1][0] == s["runner_id"] == "s2"
    assert ops.runner.started[-1][2] == branch
    assert ops.runner.agents[-1] == ("codex", model) == (s["agent"], s["model"])
    assert ops.runner.sessions["s1"] is SessionStatus.GONE
    assert out(repo, "rev-parse", branch) == tip  # nothing to save, so no commit
    assert worktree_for(repo, branch) is None  # the runner makes the new one
    assert "a chat on Cursor" in prompt(ops) and "## Unfinished work" not in prompt(ops)
    assert ops.store.open_items(task) == [] and s["turn_open"]


def test_sub_agents_then_run_on_the_new_agent(ops, task, stopped):
    ops.store.set("task", task, lead="m-own", lead_agent="cursor")
    takeover.start(ops, task, "codex")
    ops.subagent(task, "researcher", "looking", "Look.", "s2")
    models = ops.cfg.now.models_on("codex", "app")
    assert ops.runner.agents[-1][0] == "codex" and ops.runner.agents[-1][1] in models.values()
    assert (ops.store.task(task)["lead"], ops.store.task(task)["lead_agent"]) == (None, "codex")


def test_a_lost_chat_stays_on_the_new_agent(ops, task, stopped):
    takeover.start(ops, task, "codex")
    ops.runner.lost.add("s2")
    ops._reopen(task, "go on")
    assert ops.store.session(task)["runner_id"] == "s3"
    assert ops.runner.agents[-1][0] == "codex"


def test_uncommitted_work_becomes_a_marked_commit(ops, task, stopped, repo):
    commit(stopped, "a.txt", "old")
    (stopped / "a.txt").write_text("new")
    (stopped / "b.txt").write_text("untracked")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    takeover.start(ops, task, "codex")
    branch = ops.store.task(task)["branch"]
    assert out(repo, "log", "-1", "--format=%s", branch) == takeover.WIP
    assert out(repo, "show", f"{branch}:a.txt") == "new"
    assert out(repo, "show", f"{branch}:b.txt") == "untracked"
    assert "## Unfinished work" in prompt(ops) and "branch in app is" in prompt(ops)


def test_a_merge_with_conflicts_names_the_files(ops, task, stopped, repo):
    commit(stopped, "a.txt", "ours")
    commit(repo, "a.txt", "theirs")
    subprocess.run(("git", "merge", "main"), cwd=stopped, check=False, capture_output=True)
    takeover.start(ops, task, "codex")
    branch = ops.store.task(task)["branch"]
    assert "Unresolved conflicts:\n- a.txt" in out(repo, "log", "-1", "--format=%B", branch)


def test_branches_of_sub_agents_stay_and_are_listed(ops, task, stopped, repo, tmp_path):
    one = part(ops, repo, tmp_path, "part-1", state="working")
    commit(one, "one.txt")
    (one / "half.txt").write_text("half")
    two = part(ops, repo, tmp_path, "part-2")
    commit(two, "two.txt")
    part(ops, repo, tmp_path, "part-3")
    other = part(ops, repo, tmp_path, "elsewhere", parent="another-task")
    (other / "x").write_text("x")
    sh("git", "cherry-pick", "part-2", cwd=stopped)
    tips = {n: out(repo, "rev-parse", n) for n in ("part-2", "part-3")}
    discard = ops.runner.discard

    def takes_its_parts_along(rid):  # as `AcpRunner.discard` does
        discard(rid)
        for name in ("part-2", "part-3"):
            sh("git", "worktree", "remove", str(tmp_path / name), cwd=repo)
            sh("git", "branch", "-D", name, cwd=repo)

    ops.runner.discard = takes_its_parts_along
    takeover.start(ops, task, "codex")
    ops.runner.discard = discard
    said = prompt(ops)
    assert "- `part-1` (Builder: part-1): 2 commits not on yours, the last one unfinished\n" in said
    assert "- `part-2` (Builder: part-2): all of it is on yours\n" in said
    assert "- `part-3`" in said and "elsewhere" not in said
    assert {n: out(repo, "rev-parse", n) for n in tips} == tips
    assert out(repo, "show", "part-1:half.txt") == "half"
    assert ops.runner.sessions["a-part-1"] is SessionStatus.STOPPED
    assert (other / "x").exists() and out(other, "status", "--porcelain") == "?? x"
    branch = ops.store.task(task)["branch"]  # nothing was merged
    assert "one.txt" not in out(repo, "ls-tree", "--name-only", branch)
    stop(ops, task)
    takeover.start(ops, task, "claude-code")  # a second switch still knows them
    assert "- `part-1`" in prompt(ops)


def test_a_failed_start_loses_nothing(ops, task, stopped, repo, monkeypatch):
    (stopped / "b.txt").write_text("x")
    monkeypatch.setattr(ops.runner, "start", lambda *a: (_ for _ in ()).throw(RunnerError("no")))
    with pytest.raises(RunnerError):
        takeover.start(ops, task, "codex")
    assert ops.store.session(task)["agent"] == "cursor"
    assert takeover.stop_card(ops.store, task)
    monkeypatch.undo()
    takeover.start(ops, task, "codex")
    assert "## Unfinished work" in prompt(ops)
    assert ops.store.session(task)["agent"] == "codex"


def test_the_new_agent_gets_what_the_old_one_did_not_finish(ops, task, stopped):
    q = ops.ask(task, question())
    ops.answer(q, "a")
    ops.send(task)  # delivered, and then it stopped
    ops.store.withdraw(task, "stopped")
    stop(ops, task)
    with ops.store.tx():
        ops.store.add_message(task, "note", "Also make it blue")
        ops.store.add_message(task, "nudge", "Go on!")
    takeover.start(ops, task, "codex")
    now = prompt(ops).partition("## Now\n")[2]
    assert f"Answer to Q{q}" in now and "Also make it blue" in now and "Go on!" not in now
    assert ops.store.pending(task) == []


def test_what_was_reported_on_is_not_sent_again(ops, task, stopped):
    q = ops.ask(task, question())
    ops.answer(q, "a")
    ops.send(task)
    second = ops.ask(task, question())
    ops.answer(second, "b")
    ops.send(task)
    stop(ops, task)
    takeover.start(ops, task, "codex")
    now = prompt(ops).partition("## Now\n")[2]
    assert f"Answer to Q{second}" in now and f"Answer to Q{q} " not in now


@pytest.mark.parametrize(
    ("agent", "why"),
    [("cursor", "already runs on Cursor"), ("nope", "Unknown agent")],
)
def test_other_agents_only(ops, task, stopped, agent, why):
    with pytest.raises(CabanaError, match=why):
        takeover.start(ops, task, agent)
    assert ops.runner.sessions["s1"] is SessionStatus.IDLE


def test_only_a_task_that_stopped(ops, task):
    ops.start(task)
    with pytest.raises(CabanaError, match="has not stopped early"):
        takeover.start(ops, task, "codex")
    payload = json.dumps({"failed": 1, "label": "Pipeline failed"})
    ops.store.add_item(task, "stopped", "The pipeline failed", "x", payload=payload)
    with pytest.raises(CabanaError, match="has not stopped early"):
        takeover.start(ops, task, "codex")


def test_a_rebase_under_way_is_refused_before_anything_changes(ops, task, stopped, repo):
    commit(stopped, "a.txt", "ours")
    commit(repo, "a.txt", "theirs")
    subprocess.run(("git", "rebase", "main"), cwd=stopped, check=False, capture_output=True)
    with pytest.raises(CabanaError, match="A rebase is under way"):
        takeover.start(ops, task, "codex")
    assert ops.runner.sessions["s1"] is SessionStatus.IDLE and len(ops.runner.started) == 1


def test_never_in_your_own_folder(ops, task, repo):
    ops.start(task)
    stop(ops, task)
    sh("git", "switch", "-c", ops.store.task(task)["branch"], cwd=repo)
    (repo / "mine.txt").write_text("mine")
    with pytest.raises(CabanaError, match="your own folder"):
        takeover.start(ops, task, "codex")
    assert out(repo, "status", "--porcelain") == "?? mine.txt"


def test_it_never_switches_by_itself(ops, task, stopped, sup):
    for _ in range(5):
        sup.tick()
    assert len(ops.runner.started) == 1


def test_the_page_offers_the_others(ops, task, stopped, sup, web):  # noqa: F811
    [item] = view(ops, sup)["items"]
    assert set(item["others"]) == {"claude-code", "codex"} and all(item["others"].values())
    assert web.post(f"/api/tasks/{task}/continue", json={"agent": "cursor"}).status_code == 409
    got = web.post(f"/api/tasks/{task}/continue?task={task}", json={"agent": "codex"}).json()
    assert got["items"] == [] and got["detail"]["agent"] == "codex"


def test_not_in_the_cloud(ops, task, stopped):
    ops.store.set("task", task, cloud=1)
    assert takeover.offers(ops, ops.store.task(task)) == {}
    with pytest.raises(CabanaError, match="cloud runs on Cursor"):
        takeover.start(ops, task, "codex")


def test_the_terminal(ops, task, stopped, monkeypatch, capsys):
    monkeypatch.setattr(cli.config, "load", lambda *a: ops.cfg)
    monkeypatch.setattr(cli, "BothRunners", lambda cfg: ops.runner)
    monkeypatch.setattr(cli.config, "own_chat", lambda: "s1")
    args = cli.parser().parse_args(["continue", f"T{task}", "codex"])
    with pytest.raises(CabanaError, match="for the user, not an agent"):
        cli.run(args)
    monkeypatch.setattr(cli.config, "own_chat", lambda: None)
    cli.run(args)
    assert capsys.readouterr().out == "Started s2\n"


def test_ao_names_the_branch_of_a_sub_agent(monkeypatch):
    rows = [{"id": "a"}, {"id": "b", "branch": "orchestrator/b/root"}]
    ao = AoRunner.__new__(AoRunner)
    monkeypatch.setattr(ao, "_ao", lambda *a: {"data": rows})
    assert [a.branch for a in ao.subagents()] == ["", "orchestrator/b/root"]
