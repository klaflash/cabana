"""Workflows and roles as files: reading them, your own ones, and new versions of ours."""

import pytest
from fastapi.testclient import TestClient
from test_cabana import question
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


def steps(*lines, more=""):
    listed = "".join(f"  - {x}\n" for x in lines)
    return f"---\ndescription: x\n{more}steps:\n{listed}---\nDo it.\n"


@pytest.fixture
def audit(ops):
    put(ops.cfg.home, "workflows/audit.md", AUDIT)
    put(ops.cfg.home, "agents/auditor.md", AUDITOR)


def test_what_cabana_ships_is_valid():
    files = Catalog(REPO)
    assert files.problems == []
    assert list(files.workflows) == ["quick", "simple", "verified", "complex", "epic"]
    assert [w.name for w in files.for_lead("")] == ["simple", "verified", "complex", "epic"]
    assert files.workflows["quick"].model == "quick"
    assert [w.name for w in files.workflows.values() if w.proves] == ["verified"]
    assert files.workflows["complex"].steps[0] == Step("Plan", "planner", ask=True)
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
    with pytest.raises(CabanaError, match="Look: the user has not answered"):
        ops.step(task, "Draft")
    ops.answer(ops.ask(task, question()), "a")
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
        (
            "mine",
            "---\ndescription: x\nprojects:\n---\nDo",
            "projects without a name",
        ),
        ("mine", steps("A (tries: 2)"), "tries without a check: A"),
        ("mine", steps("A (tries: 2, check: x)"), "tries before its check"),
        ("mine", steps("A (check: x, tries: 0)"), "not a whole number from 1: A"),
        ("mine", steps("A (check: x, tries: x)"), "not a whole number from 1"),
        ("mine", steps("A (check:)"), "an empty check: A"),
        ("mine", steps("A (check: , tries: 2)"), "an empty check"),
        ("mine", steps("A (check: 'npm test')"), "quotes around the whole check"),
        ("mine", steps('A (check: "npm test", tries: 2)'), "quotes around the whole check"),
        ("mine", steps("A (optional, check: x)"), "check on an optional step"),
        ("mine", steps("A (skill:)"), "an empty skill: A"),
        ("mine", steps("A (skill: , check: x)"), "an empty skill"),
        ("mine", steps("A (skill: a, skill: b)"), "several skills"),
        ("mine", steps("A (skill: ../a)"), "not the plain name"),
        ("mine", steps("A (builder) (ask)"), "a step that is not"),
        ("mine", steps("A (check: x) more"), "a step that is not"),
        ("mine", steps("A (verifier, check: x)"), "on or after the step that proves"),
        ("mine", steps("A (verifier)", "B (check: x)"), "on or after the step that proves"),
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


def test_an_addition_keeps_the_updates(tmp_path, monkeypatch):
    repo, home = tmp_path / "ours", tmp_path / "home"
    ours = put(repo, "workflows/a.md", steps("Build"))
    put(repo, "agents/b.md", AUDITOR)
    monkeypatch.setattr(workflows, "REPO", repo)
    workflows.install(home)
    put(home, "additions/workflows/a.md", "Compare the buttons.\n")
    put(home, "additions/agents/b.md", "Skip the tests.\n")
    ours.write_text(steps("Build").replace("Do it.", "Do it well."))
    assert workflows.install(home) == ["workflows/a.md"]
    files = Catalog(home, shipped=repo)
    assert files.problems == workflows.outdated(home) == []
    assert files.workflows["a"].text == f"Do it well.\n\n{workflows.ADDED}\n\nCompare the buttons."
    assert files.roles["b"].text.endswith("Skip the tests.")


def test_a_task_keeps_the_addition_it_started_with(ops, task):
    home = ops.cfg.home
    mine = put(home, "additions/workflows/simple.md", "Compare the buttons of TASK.")
    role = put(home, "additions/agents/reviewer.md", "Look at the buttons.")
    ops.start(task)
    mine.write_text("Something else.")
    role.unlink()
    assert ops.choose_workflow(task, "simple").endswith(f"Compare the buttons of T{task}.")
    assert ops.files(task).role("reviewer").text.endswith("Look at the buttons.")


def test_a_bad_addition_is_named(ops, monkeypatch, capsys):
    home = ops.cfg.home
    put(home, "additions/workflows/simple.md", "---\nauto: false\n---\nDo it.")
    put(home, "additions/workflows/nope.md", "Do it.")
    put(home, "additions/workflows/complex.md", "\n")
    files = Catalog(home)
    assert len(files.problems) == 2
    assert "additions/workflows/simple.md has a header" in files.problems[0]
    assert "workflows/nope.md, which does not exist" in files.problems[1]
    with pytest.raises(CabanaError, match="has a header"):
        files.workflow("simple")
    assert workflows.ADDED not in files.workflow("complex").text
    monkeypatch.setenv("CABANA_HOME", str(home))
    cli.run(cli.parser().parse_args(["workflows"]))
    assert "Your addition to workflows/complex.md: " in capsys.readouterr().out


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


def limited(*names):
    listed = "".join(f"  - {n}\n" for n in names)
    return f"---\ndescription: Only some projects\nprojects:\n{listed}---\nDo it.\n"


def with_app(ops, repo):
    path = ops.cfg.home / "config.toml"
    text = (REPO / "config.example.toml").read_text()
    path.write_text(text + f'\n[projects.app]\npath = "{repo}"\nrunner_project = "app"\n')


def test_a_workflow_can_name_its_projects(ops):
    put(ops.cfg.home, "workflows/one.md", limited("web"))
    put(ops.cfg.home, "workflows/two.md", limited("web", "api"))
    put(ops.cfg.home, "workflows/three.md", limited("web", "api", "docs"))
    put(ops.cfg.home, "workflows/all.md", "---\ndescription: All\n---\nDo it.\n")
    files = Catalog(ops.cfg.home)
    assert files.workflow("all").projects == ()
    assert files.workflow("all").fits("app") and files.workflow("all").only_for == ""
    assert files.workflow("one").only_for == "Only for web"
    assert files.workflow("two").only_for == "Only for web and api"
    assert files.workflow("three").only_for == "Only for web, api and docs"
    assert files.workflow("one").fits("web") and not files.workflow("one").fits("app")
    assert files.workflow("one").fits("")
    assert {"one", "two", "three"} <= {w.name for w in files.for_lead("web")}
    assert "one" not in [w.name for w in files.for_lead("app")]


def test_an_unknown_project_is_named_and_the_rest_still_works(ops, repo, monkeypatch, capsys, sup):  # noqa: F811
    put(ops.cfg.home, "workflows/lock-audit.md", limited("app", "foo", "bar"))
    with_app(ops, repo)
    files = Catalog(ops.cfg.home)
    assert files.problems == []
    assert files.workflow("lock-audit").fits("app")
    [line] = files.unknown_projects(["app"])
    assert line == "workflows/lock-audit.md names projects that do not exist: foo, bar."
    assert line in view(ops, sup)["workflow_problems"]
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    cli.run(cli.parser().parse_args(["workflows"]))
    out = capsys.readouterr().out
    assert "lock-audit: Only some projects (only for app, foo and bar)" in out
    assert line in out
    t = ops.store.new_task("Check", "app", workflow="lock-audit")
    ops.start(t)
    assert ops.store.session(t)


def test_a_workflow_that_does_not_fit_is_refused(ops, repo, task, sup, monkeypatch):  # noqa: F811
    put(ops.cfg.home, "workflows/lock-audit.md", limited("web", "api"))
    said = "lock-audit is only for web and api, not app"
    with_app(ops, repo)
    monkeypatch.setenv("CABANA_HOME", str(ops.cfg.home))
    with pytest.raises(CabanaError, match=said):
        cli.run(cli.parser().parse_args(["new", "x", "-p", "app", "--workflow", "lock-audit"]))
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    data = {"title": "x", "project": "app", "workflow": "lock-audit"}
    out = web.post("/api/tasks", json=data)
    assert out.status_code == 409 and said in out.json()["detail"]
    ops.start(task)
    with pytest.raises(CabanaError, match=said):
        ops.choose_workflow(task, "lock-audit")
    saved = ops.store.new_task("Later", "app", workflow="lock-audit")
    put(ops.cfg.home, "workflows/lock-audit.md", limited("web"))
    with pytest.raises(CabanaError, match="only for web, not app"):
        ops.start(saved)


def test_the_first_message_lists_only_what_fits(ops, task):
    put(ops.cfg.home, "workflows/lock-audit.md", limited("web"))
    ops.start(task)
    prompt = ops.runner.started[0][1]
    assert "- simple:" in prompt and "- lock-audit:" not in prompt


def test_a_task_without_a_project_takes_any_workflow(ops, sup):  # noqa: F811
    put(ops.cfg.home, "workflows/lock-audit.md", limited("web"))
    web = TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})
    data = {"title": "x", "project": "", "workflow": "lock-audit"}
    assert web.post("/api/tasks", json=data).status_code == 200


@pytest.mark.parametrize(
    ("line", "step"),
    [
        ("Verify (check: npm run e2e, tries: 5)", Step("Verify", check="npm run e2e", tries=5)),
        ("Verify (check:make)", Step("Verify", check="make")),
        (
            'Build (builder, check: pytest -k "a, b" (x), tries: 2)',
            Step("Build", "builder", check='pytest -k "a, b" (x)', tries=2),
        ),
        ("A (ask, check: sh -c 'a, b')", Step("A", ask=True, check="sh -c 'a, b'")),
        ("A (builder, parts, check: x)", Step("A", "builder", parts=True, check="x")),
        ("A (check: x, tries: 2, y)", Step("A", check="x, tries: 2, y")),
        ("A", Step("A")),
        ("Polish (skill: impeccable)", Step("Polish", skill="impeccable")),
        ("A (builder, skill:x, parts)", Step("A", "builder", parts=True, skill="x")),
        ("A (skill: x, ask, optional)", Step("A", ask=True, optional=True, skill="x")),
        ("A (skill: x, check: y, tries: 2)", Step("A", check="y", tries=2, skill="x")),
        ("A (check: y, skill: x)", Step("A", check="y, skill: x")),
    ],
)
def test_a_step_can_name_a_command_and_a_skill(line, step):
    assert workflows.step_of(line) == step


def test_a_check_before_the_step_that_proves_is_fine(ops):
    put(ops.cfg.home, "workflows/mine.md", steps("A (check: x)", "T (verifier)"))
    assert Catalog(ops.cfg.home).workflow("mine").steps[0].check == "x"


@pytest.mark.parametrize("more", ["", "skills: false\n"])
def test_the_first_message_explains_the_checks(ops, task, more):
    put(ops.cfg.home, "workflows/ship.md", steps("Verify (check: npm run e2e)", more=more))
    ops.store.set("task", task, workflow="ship")
    ops.start(task)
    told = ops.runner.started[0][1]
    assert "## Checks" in told and "- Verify: `npm run e2e`, 3 tries\n" in told
    assert f"run `cabana check T{task} Verify`. It can" in told
    other = ops.store.new_task("Other", "app", workflow="simple")
    ops.start(other)
    assert "## Checks" not in ops.runner.started[1][1]


def test_several_checks_are_all_named(ops, task):
    lines = ("Unit tests (check: a `b`, tries: 1)", "E2E (check: c)")
    put(ops.cfg.home, "workflows/ship.md", steps(*lines))
    ops.start(task)
    told = ops.choose_workflow(task, "ship")
    assert "- Unit tests: `` a `b` ``, 1 try\n- E2E: `c`, 3 tries" in told
    assert f"`cabana check T{task} 'Unit tests'` with that step's name." in told


@pytest.mark.parametrize(
    "command",
    ["'a b' && 'c d'", "'./check.sh'", "'./my check.sh' --all", 'echo "a b"', "echo it's"],
)
def test_other_quotes_in_a_check_stay(command):
    assert workflows.step_of(f"A (check: {command})").check == command
