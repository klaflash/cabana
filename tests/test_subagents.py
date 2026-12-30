import io

import pytest
from test_cabana import ao  # noqa: F401

from cabana import cli
from cabana.config import REPO, CabanaError
from cabana.runner.base import RunnerError, SessionLost, SessionStatus, Subagent
from cabana.workflows import Catalog

ROLES = Catalog(REPO).roles


def helper(rid, name="Builder: x", state="working", parent="s1"):
    return Subagent(rid, parent, name, "m", state)


@pytest.mark.parametrize("role", ROLES)
def test_brief_and_model(ops, task, role):
    ops.start(task)
    ops.store.add_link(task, "https://example.com/spec")
    ops.subagent(task, role, "reading  the docs", "Find the format.", "s1")
    [(name, brief, model)] = ops.runner.briefs
    assert name == f"{role.capitalize()}: reading the docs"
    assert model == ops.cfg.models[ROLES[role].model]
    assert brief.startswith(f"You are the {role}.")
    assert "https://example.com/spec" in brief
    assert brief.endswith("Find the format.")
    folder = ops.cfg.home / "files" / f"T{task}" / "work"
    assert folder.is_dir() and str(folder) in brief


def test_one_builder_at_a_time(ops, task):
    ops.start(task)
    ops.runner.helpers = [helper("b1")]
    with pytest.raises(CabanaError, match="already running"):
        ops.subagent(task, "builder", "more", "Job", "s1")
    ops.subagent(task, "researcher", "docs", "Job", "s1")
    ops.runner.helpers = [helper("b1", state="done"), helper("b2", parent="elsewhere")]
    ops.subagent(task, "builder", "more", "Job", "s1")
    assert len(ops.runner.briefs) == 2


def test_builders_in_their_own_worktrees_run_together(ops, task):
    ops.start(task)
    ops.runner.helpers = [helper("b1")]
    ops.subagent(task, "builder", "part 2", "Job", "s1", worktree=True)
    assert ops.runner.worktrees == [True]
    [(_, brief, _)] = ops.runner.briefs
    assert "in your own worktree and branch" in brief and "in its folder" not in brief


def test_a_subagent_cannot_start_another(ops, task):
    ops.start(task)
    ops.runner.helpers = [helper("b1")]
    with pytest.raises(CabanaError, match="Only the lead"):
        ops.subagent(task, "researcher", "docs", "Job", "b1")


def test_needs_a_job_and_a_task_chat(ops, task, monkeypatch):
    with pytest.raises(CabanaError, match="stdin"):
        ops.subagent(task, "researcher", "docs", " ", "s1")
    monkeypatch.delenv("AO_SESSION_ID", raising=False)
    monkeypatch.setattr("sys.stdin", io.StringIO("Job"))
    a = cli.parser().parse_args(["subagent", f"T{task}", "researcher", "docs"])
    with pytest.raises(CabanaError, match="inside a task's chat"):
        cli.agent(ops.store, ops, a)


def test_close_stops_the_lead_then_its_running_subagents(ops, task, monkeypatch):
    ops.start(task)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.runner.helpers = [
        helper("b1"),
        helper("r1", state="needs_input"),
        helper("r2", state="done"),
        helper("b2", parent="elsewhere"),
    ]
    stopped = []
    monkeypatch.setattr(ops.runner, "stop", stopped.append)
    with pytest.raises(CabanaError, match="--force"):
        ops.close(task)
    assert stopped == []
    ops.close(task, force=True)
    assert stopped == ["s1", "b1", "r1"]


@pytest.mark.parametrize(("error", "closed"), [(SessionLost, True), (RunnerError, False)])
def test_close_stays_open_if_a_subagent_may_still_run(ops, task, monkeypatch, error, closed):
    ops.start(task)
    ops.runner.helpers = [helper("b1")]
    real = ops.runner.stop

    def stop(rid):
        if rid == "b1":
            raise error("no")
        real(rid)

    monkeypatch.setattr(ops.runner, "stop", stop)
    if closed:
        ops.close(task)
    else:
        with pytest.raises(CabanaError):
            ops.close(task)
    assert bool(ops.store.session(task)["closed_at"]) is closed


def test_start_arguments(ao, ops):  # noqa: F811
    app = ops.cfg.projects["app"]
    ao("spawn").start_subagent(app, "Builder: x", "-- not a flag", "m-strong")
    assert ao.args() == [
        *("--json", "subagent", "start", "--name=Builder: x", "--agent=cursor"),
        *("--model=m-strong", "--"),
        "-- not a flag",
    ]


def test_start_in_its_own_worktree(ao, ops):  # noqa: F811
    app = ops.cfg.projects["app"]
    ao("spawn").start_subagent(app, "Builder: x", "Job", "m-strong", worktree=True)
    assert ao.args()[-4:] == ["--model=m-strong", "--worktree", "--", "Job"]


def test_new_tasks_use_the_feature_workflow(ops, task):
    ops.start(task)
    assert "cabana-feature skill" in ops.runner.started[0][1]
