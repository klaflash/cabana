"""Workflows and roles as files: reading them, your own ones, and new versions of ours."""

import pytest
from fastapi.testclient import TestClient
from test_steps import seen, sup  # noqa: F401

from cabana import cli, workflows
from cabana.config import REPO, CabanaError
from cabana.web.app import create_app, view
from cabana.workflows import Catalog, Step

HOST = "http://127.0.0.1:4317"
AUDIT = """---
description: Audit and report
when: The user wants the dependencies checked
model: strong
steps:
  - Look (auditor, ask)
  - Draft
  - Polish
---
Audit it. Report with `cabana done-step TASK`.
"""
AUDITOR = "---\ndescription: Reads the lock files\nmodel: cheap\n---\nYou are the auditor.\n"


def put(home, name, text):
    path = home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def audit(ops):
    put(ops.cfg.home, "workflows/audit.md", AUDIT)
    put(ops.cfg.home, "agents/auditor.md", AUDITOR)


def test_what_cabana_ships_is_valid():
    files = Catalog(REPO)
    assert files.problems == []
    assert list(files.workflows) == ["quick", "simple", "verified", "complex", "epic"]
    assert [w.name for w in files.for_lead()] == ["simple", "verified", "complex", "epic"]
    assert files.workflows["quick"].model == "quick"
    assert [w.name for w in files.workflows.values() if w.proves] == ["verified"]
    assert files.workflows["complex"].steps[0] == Step("Plan", "planner", ask=True, optional=True)
    assert files.workflows["epic"].steps[:2] == (
        Step("Plan", "planner", ask=True),
        Step("Build", "builder", parts=True),
    )
    assert [r.name for r in files.roles.values() if r.edits] == ["builder"]


def test_your_own_workflow_and_role(ops, audit, seen):  # noqa: F811
    t = ops.store.new_task("Check them", "app", name="Check", workflow="audit")
    ops.start(t)
    [(_, prompt, _)] = ops.runner.started
    assert f"cabana done-step T{t}" in prompt and "- auditor: Reads the lock files" in prompt
    assert ops.runner.agents == [("cursor", "m-strong")]
    ops.subagent(t, "auditor", "reading locks", "Read them.", "s1")
    [(name, brief, model)] = ops.runner.briefs
    assert (name, model) == ("Auditor: reading locks", "m-cheap")
    assert brief.startswith("You are the auditor.")
    assert ops.files(t).workflows["audit"].when == "The user wants the dependencies checked"


def test_the_steps_come_from_the_file(ops, audit, task, seen):  # noqa: F811
    ops.store.set("task", task, workflow="audit")
    ops.start(task)
    end = "-Run tests, -Your approval"
    assert seen() == f">Look, -Draft, -Polish, {end}"
    assert seen(("Auditor", "working")) == f">Look, -Draft, -Polish, {end}"
    assert seen(("Auditor", "done")) == f">Look, -Draft, -Polish, {end}"  # it has not asked yet
    with pytest.raises(CabanaError, match="Look, Draft, Polish"):
        ops.step(task, "Paint")
    ops.step(task, "Draft")
    assert seen() == f"+Look, >Draft, -Polish, {end}"
    ops.step(task, "Polish")
    assert seen() == f"+Look, +Draft, >Polish, {end}"


def test_the_lead_can_choose_yours(ops, audit, task):
    ops.start(task)
    assert "- audit: The user wants the dependencies checked" in ops.runner.started[0][1]
    assert ops.choose_workflow(task, "audit").startswith("Audit it.")
    with pytest.raises(CabanaError, match="Unknown workflow"):
        ops.choose_workflow(task, "nope")


def test_a_task_keeps_what_it_started_with(ops, audit, task):
    ops.start(task)
    home = ops.cfg.home
    put(home, "workflows/audit.md", AUDIT.replace("Audit it.", "Do something else."))
    (home / "agents/auditor.md").unlink()
    assert ops.choose_workflow(task, "audit").startswith("Audit it.")
    ops.subagent(task, "auditor", "reading", "Job", "s1")
    ops.runner.discard("s1")  # also in a new chat
    ops._reopen(task, "Go on")
    assert "Audit it." in ops.runner.started[1][1]
    assert "auditor" not in Catalog(home).roles


def test_a_failed_start_keeps_nothing(ops, task):
    ops.runner.down = True
    with pytest.raises(CabanaError):
        ops.start(task)
    assert not (ops.cfg.home / "files" / f"T{task}" / "started-with").exists()


def test_only_one_editing_role_at_a_time(ops, task):
    fixer = "---\ndescription: Fixes\nedits: true\n---\nFix it.\n"
    put(ops.cfg.home, "agents/fixer.md", fixer)
    ops.start(task)
    ops.subagent(task, "fixer", "x", "Job", "s1")
    from test_subagents import helper

    ops.runner.helpers = [helper("f1", "Fixer: x")]
    with pytest.raises(CabanaError, match="Fixer is already running"):
        ops.subagent(task, "builder", "x", "Job", "s1")


@pytest.mark.parametrize(
    ("name", "text", "problem"),
    [
        ("mine", "Just text", "needs a header"),
        ("mine", "---\ndescription: x\n---\n", "no instructions"),
        ("mine", "---\nwhen: x\n---\nDo", "needs description"),
        ("mine", "---\ndescription: x\ncolour: red\n---\nDo", "unknown keys: colour"),
        ("mine", "---\ndescription: x\nmodel: gpt\n---\nDo", "model must be one of"),
        ("mine", "---\ndescription: x\nauto: maybe\n---\nDo", "auto must be true or false"),
        ("mine", "---\ndescription: x\nsteps:\n  - A (painter)\n---\nDo", "agents/: painter"),
        (
            "mine",
            "---\ndescription: x\nsteps:\n  - A (verifier, optional)\n---\nDo",
            "optional step",
        ),
        ("mine", "---\ndescription: x\nsteps:\n  - A (parts)\n---\nDo", "parts but no role"),
        ("mine", "---\ndescription: x\nsteps:\n  - A\n  - A\n---\nDo", "same name"),
        ("save", "---\ndescription: x\n---\nDo", "another command"),
        ("My One", "---\ndescription: x\n---\nDo", "lowercase"),
    ],
)
def test_a_bad_file_says_why_and_stops_nothing(ops, sup, name, text, problem):  # noqa: F811
    put(ops.cfg.home, f"workflows/{name}.md", text)
    state = view(ops, sup)
    assert [w["name"] for w in state["workflows"]] == [
        "quick",
        "simple",
        "verified",
        "complex",
        "epic",
    ]
    [said] = state["workflow_problems"]
    assert said.startswith(f"workflows/{name}.md") and problem in said


def test_a_task_does_not_start_on_a_broken_workflow(ops, sup):  # noqa: F811
    put(ops.cfg.home, "workflows/simple.md", "Just text")
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    data = {"title": "x", "project": "app", "workflow": "simple"}
    out = web.post("/api/tasks", json=data)
    assert out.status_code == 409 and "needs a header" in out.json()["detail"]


def test_updates_keep_what_you_changed(tmp_path, monkeypatch):
    repo, home = tmp_path / "ours", tmp_path / "home"
    for kind in workflows.KINDS:
        (repo / kind).mkdir(parents=True)
    home.mkdir()
    a, b = (put(repo, f"workflows/{n}.md", "one") for n in "ab")
    monkeypatch.setattr(workflows, "REPO", repo)
    assert workflows.install(home) == ["workflows/a.md", "workflows/b.md"]
    assert workflows.install(home) == []
    mine = put(home, "workflows/a.md", "mine")
    assert (workflows.install(home), workflows.outdated(home)) == ([], [])
    a.write_text("two")
    b.write_text("two")
    assert workflows.outdated(home)[0] == "workflows/a.md"
    assert workflows.install(home) == ["workflows/b.md"]
    assert mine.read_text() == "mine"
    assert workflows.outdated(home) == ["workflows/a.md"]
    workflows.keep(home, "workflows/a.md")
    assert workflows.outdated(home) == []
    a.write_text("three")
    assert workflows.outdated(home) == ["workflows/a.md"]
    mine.unlink()  # deleting it brings ours back
    assert workflows.install(home) == ["workflows/a.md"]
    assert mine.read_text() == "three"


def test_a_file_of_yours_that_cabana_ships_later(tmp_path, monkeypatch):
    home = tmp_path / "home"
    mine = put(home, "workflows/simple.md", "mine")
    workflows.install(home)
    assert mine.read_text() == "mine"
    assert workflows.outdated(home) == ["workflows/simple.md"]


def test_the_list(ops, audit, monkeypatch, capsys):
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    cli.run(cli.parser().parse_args(["workflows"]))
    out = capsys.readouterr().out
    assert "quick: As fast as possible (only you choose it)" in out
    assert "audit: Audit and report" in out


def test_a_role_cannot_both_edit_and_prove(ops):
    both = "---\ndescription: x\nedits: true\nproves: true\n---\nDo"
    put(ops.cfg.home, "agents/both.md", both)
    [problem] = Catalog(ops.cfg.home).problems
    assert "both edits and proves" in problem


def test_a_role_of_yours_can_prove(ops):
    put(ops.cfg.home, "agents/tester.md", "---\ndescription: x\nproves: true\n---\nTest it")
    put(ops.cfg.home, "workflows/mine.md", "---\ndescription: x\nsteps:\n  - T (tester)\n---\nDo")
    assert Catalog(ops.cfg.home).workflow("mine").proves == "tester"
