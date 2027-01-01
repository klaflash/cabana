"""The checks of a workflow's steps: what counts as passed, what holds the lead, and the card after the
last try."""
# ruff: noqa: F811

import json

import pytest
from conftest import sh
from test_cabana import question
from test_proof import commit, item
from test_push import configure, remote, request, tree  # noqa: F401
from test_repos import other  # noqa: F401
from test_workflows import put, steps

from cabana import cli, gate, prompts, proof, undo
from cabana import ops as ops_module
from cabana.config import CabanaError
from cabana.runner.base import SessionStatus
from cabana.workflows import Step, Workflow

VERIFY = Step("Verify", check="npm run e2e")
OPTIONS = [
    {"key": k, "label": label, "detail": "x.", "recommended": k == "a", "visual": None}
    for k, label in (("a", "Try again"), ("b", "Skip this check"), ("c", "Stop the task"))
]


class Log:
    """Events and cards written by hand, each later than the one before."""

    def __init__(self, store, task):
        self.store, self.task, self.at = store, task, 0

    def next(self):
        self.at += 1
        return f"2026-01-01T00:00:{self.at:02}"

    def ran(self, passed, commit="c1", step=VERIFY):
        body = {"step": step.name, "command": step.check, "passed": passed}
        body |= {"commits": {"app": commit}, "output": ""}
        self.store.event(self.task, "check", json.dumps(body))
        last = self.store.events(self.task, "check")[-1]["id"]
        self.store.set("event", last, created_at=self.next())

    def asked(self, answer=None, step=VERIFY):
        payload = json.dumps({"check": {"step": step.name, "command": step.check}})
        q = self.store.add_item(
            self.task, "decision", "Failed", "b", payload=payload, options=OPTIONS
        )
        if answer:
            at = self.next()
            self.store.set("item", q, state="answered", answer=answer, answered_at=at)
        return q


@pytest.fixture
def log(ops, task):
    return Log(ops.store, task)


def flow(*steps):
    return Workflow("ship", "x", "x", True, "lead", True, steps, "Do it.")


def test_a_pass_counts_at_its_commits(ops, task, log):
    here = (ops.store, task, VERIFY)
    assert not gate.passed(*here) and not gate.passed(*here, {"app": "c1"})
    log.ran(True)
    assert gate.passed(*here) and gate.passed(*here, {"app": "c1"})
    assert not gate.passed(*here, {"app": "c2"}) and not gate.passed(*here, {})
    assert not gate.passed(*here, {"app": "c1", "api": "c1"})
    log.ran(False)
    assert gate.passed(*here) and not gate.passed(*here, {"app": "c1"})


def test_another_command_is_another_check(ops, task, log):
    other = Step("Verify", check="make e2e")
    log.ran(True, step=other)
    log.asked("b. Skip this check: x.", step=other)
    assert gate.runs(ops.store, task, VERIFY) == [] and gate.cards(ops.store, task, VERIFY) == []
    assert not gate.settled(ops.store, task, VERIFY) and gate.settled(ops.store, task, other)


def test_failures_count_from_the_last_pass_or_answer(ops, task, log):
    def count():
        return gate.failures(ops.store, task, VERIFY)

    log.ran(False)
    log.ran(False)
    assert count() == 2
    log.ran(True)
    assert count() == 0
    log.ran(False)
    assert count() == 1
    q = log.asked()  # still open
    assert count() == 1
    ops.store.set("item", q, state="withdrawn")
    log.asked("a. Try again: x.")
    assert count() == 0
    log.ran(False)
    assert count() == 1


@pytest.mark.parametrize(
    ("answer", "key"),
    [
        ("a. Try again: x.", "a"),
        ("b. Skip this check: x.\n\nIt is flaky", "b"),
        ("Skip this check", None),
        ("b. Skip this check: x. But not now", None),
    ],
)
def test_what_you_picked(ops, task, log, answer, key):
    q = log.asked(answer)
    assert gate.picked(ops.store.item(q)) == key
    assert gate.skipped(ops.store, task, VERIFY) == gate.settled(ops.store, task, VERIFY)
    assert gate.skipped(ops.store, task, VERIFY) == (key == "b")


def test_the_open_card(ops, task, log):
    other = ops.store.add_item(task, "decision", "Other", "b")
    assert gate.waiting(ops.store, task) is None
    ops.store.set("item", other, state="withdrawn")
    q = log.asked()
    assert gate.waiting(ops.store, task)["id"] == q
    assert gate.picked(ops.store.item(q)) is None


def test_the_first_step_that_holds_the_lead(ops, task, log):
    smoke = Step("Smoke test", check="make smoke")
    ship = flow(Step("Build"), VERIFY, smoke)
    assert gate.checked(None) == () and gate.first_unsettled(ops.store, task, None) is None
    assert gate.checked(ship) == (VERIFY, smoke)
    assert gate.first_unsettled(ops.store, task, ship) == 1
    log.ran(True)
    assert gate.first_unsettled(ops.store, task, ship) == 2
    log.asked("b. Skip this check: x.", step=smoke)
    assert gate.first_unsettled(ops.store, task, ship) is None
    assert gate.command(12, smoke) == "cabana check T12 'Smoke test'"


# The gate, on a real worktree. The check passes once the file `fixed` is committed.

FIXED = "echo looking; test -e fixed"


@pytest.fixture
def flow_of(ops, task, tree):
    """Puts the task on a workflow with these steps."""

    def use(*lines):
        put(ops.cfg.home, "workflows/ship.md", steps(*lines))
        put(ops._kept_files(task), "workflows/ship.md", steps(*lines))
        ops.store.set("task", task, workflow="ship")

    use("Build (builder)", f"Verify (check: {FIXED})", "Report")
    return use


def fix(tree, name="fixed"):
    (tree / name).write_text("x")
    sh("git", "add", ".", cwd=tree)
    sh("git", "commit", "-m", "fix", cwd=tree)


def ran(ops, task):
    return [json.loads(e["body"])["passed"] for e in ops.store.events(task, "check")]


def fail(ops, task, times=1, name="Verify"):
    """The error of the last of these failures."""
    for _ in range(times):
        with pytest.raises(gate.CheckFailed) as e:
            ops.check(task, name)
    return e.value


def test_a_check_fails_then_passes(ops, task, tree, flow_of):
    e = fail(ops, task)
    again = f"commit and run `cabana check T{task} Verify` again."
    assert str(e) == f"Verify, try 1 of 3: `{FIXED}` failed. Fix the cause, {again}\nlooking"
    assert e.item is None
    fix(tree)
    assert ops.check(task, "Verify") == "Verify passed. Go on."
    assert "already passed" in ops.check(task, "Verify")
    assert ran(ops, task) == [False, True]
    [first, _] = gate.runs(ops.store, task, Step("Verify", check=FIXED))
    assert first["output"] == "looking" and set(first["commits"]) == {"app"}
    assert not ops.store.session(task)["checks_pid"]


def test_the_command_runs_it(ops, task, tree, flow_of, monkeypatch, capsys):
    fix(tree)
    a = cli.parser().parse_args(["check", f"T{task}", "Verify"])
    cli.agent(ops.store, ops, a)
    assert capsys.readouterr().out == "Verify passed. Go on.\n"


@pytest.mark.parametrize(
    ("name", "error"),
    [("Nope", "Unknown step 'Nope'.*check: Verify"), ("Build", "Build has no check.*one: Verify")],
)
def test_what_cannot_be_checked(ops, task, flow_of, name, error):
    with pytest.raises(CabanaError, match=error):
        ops.check(task, name)
    ops.store.set("task", task, workflow=None)
    with pytest.raises(CabanaError, match="Choose the workflow first"):
        ops.check(task, name)


def test_no_check_while_a_question_is_open(ops, task, flow_of):
    ops.ask(task, question())
    with pytest.raises(CabanaError, match="has an open question. End your turn"):
        ops.check(task, "Verify")
    assert ran(ops, task) == []


@pytest.fixture
def api(ops, task, other, tmp_path):
    """The task's folder in a second repository."""
    folder = tmp_path / "api-tree"
    sh("git", "worktree", "add", "-b", "api-branch", str(folder), cwd=other)
    ops.store.add_repo(task, "api", "api-branch", folder)
    return folder


def test_uncommitted_work_in_either_repository(ops, task, tree, flow_of, api):
    for folder in (tree, api):
        (folder / "new.txt").write_text("x")
        with pytest.raises(CabanaError, match="uncommitted work. Commit it first"):
            ops.check(task, "Verify")
        (folder / "new.txt").unlink()
    assert ran(ops, task) == []


def test_a_second_repository_reaches_the_command(ops, task, tree, flow_of, api):
    configure(ops, finds={"api": "API_DIR"})
    flow_of(f'Verify (check: test "$API_DIR" = "{api}")')
    ops.check(task, "Verify")
    sh("git", "commit", "--allow-empty", "-m", "later", cwd=api)
    ops.check(task, "Verify")  # another commit there is another state
    assert ran(ops, task) == [True, True]


def test_a_command_over_the_limit_failed(ops, task, tree, flow_of, monkeypatch):
    monkeypatch.setattr(ops_module, "CHECK_SECONDS", 0.2)
    flow_of("Verify (check: exec sleep 5, tries: 1)")
    e = fail(ops, task)
    assert "ran over 0.0 minutes" in str(e) and ran(ops, task) == [False]
    assert "`exec sleep 5` ran over" in ops.store.item(e.item)["brief"]


def test_a_killed_or_stopped_run_is_no_try(ops, task, tree, flow_of, monkeypatch):
    real = ops_module.run_check

    def killed(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(ops_module, "run_check", killed)
    with pytest.raises(KeyboardInterrupt):
        ops.check(task, "Verify")

    def stopped(*args):
        ops.stop(task)
        ops.note(task, "Go on")  # it works again, but that was another turn
        ops.store.open_turn(1)
        real(*args)

    monkeypatch.setattr(ops_module, "run_check", stopped)
    with pytest.raises(CabanaError, match="The user stopped you"):
        ops.check(task, "Verify")
    fix(tree)
    with pytest.raises(CabanaError, match="The user stopped you"):
        ops.check(task, "Verify")
    assert ran(ops, task) == []


def test_a_check_must_leave_the_folder_as_it_was(ops, task, tree, flow_of):
    flow_of("Verify (check: touch left.txt)")
    with pytest.raises(CabanaError, match="The check left it"):
        ops.check(task, "Verify")
    (tree / "left.txt").unlink()
    flow_of("Verify (check: git commit -q --allow-empty -m x)")
    with pytest.raises(CabanaError, match="moved during"):
        ops.check(task, "Verify")
    assert ran(ops, task) == []


def test_a_started_task_keeps_its_command(ops, task, tree, flow_of):
    put(ops.cfg.home, "workflows/ship.md", steps("Verify (check: true)"))
    fail(ops, task)
    assert ran(ops, task) == [False]


def test_the_lead_cannot_go_past_it(ops, task, tree, flow_of):
    flow_of("Build (builder)", f"Verify (check: {FIXED})", "Review (reviewer, optional)", "Report")
    ops.choose_workflow(task, "simple")  # nothing has failed yet
    ops.choose_workflow(task, "ship")
    fail(ops, task)
    held = f"Verify has not passed yet. Commit, then run `cabana check T{task} Verify`"
    with pytest.raises(CabanaError, match=held):
        ops.step(task, "Report")
    with pytest.raises(CabanaError, match=held):
        ops.subagent(task, "reviewer", "x", "Job", "s1")
    with pytest.raises(CabanaError, match=f"T{task} failed Verify, so it stays on ship"):
        ops.choose_workflow(task, "simple")
    ops.choose_workflow(task, "ship")
    ops.step(task, "Build")  # going back is fine
    ops.step(task, "Verify")
    ops.subagent(task, "builder", "x", "Job", "s1")
    ops.subagent(task, "researcher", "x", "Job", "s1")  # it has no step
    fix(tree)
    ops.check(task, "Verify")
    commit(tree, "later")
    ops.step(task, "Report")  # a pass at an older commit counts
    ops.subagent(task, "reviewer", "x", "Job", "s1")


def skip(ops, task):
    """You skipped the check, whatever came before."""
    step = Step("Verify", check=FIXED)
    ops.store.add_item(
        *(task, "decision", "Verify failed", "b"),
        payload=json.dumps({"check": {"step": step.name, "command": step.check}}),
        options=prompts.check_options(step),
    )
    ops.answer(gate.waiting(ops.store, task)["id"], "b")


def test_the_verifier_waits_for_the_checks(ops, task, tree, flow_of):
    flow_of(f"Verify (check: {FIXED})", "Test (verifier)")

    def verifier():
        ops.subagent(task, "verifier", "x", "Job", "s1")

    with pytest.raises(CabanaError, match="Verify has not passed yet"):
        verifier()
    fix(tree)
    ops.check(task, "Verify")
    verifier()
    commit(tree, "later")
    with pytest.raises(CabanaError, match=f"not passed at this commit.*check T{task} Verify"):
        verifier()
    assert len(proof.runs(ops.store, task)) == 1
    skip(ops, task)
    verifier()


def test_a_revert_needs_no_check(ops, task, tree, flow_of):
    fail(ops, task)
    ops.store.event(task, "revert", "{}")
    assert "needs no checks" in ops.check(task, "Verify")
    ops.step(task, "Report")
    ops.choose_workflow(task, "simple")
    ops.choose_workflow(task, "ship")
    ops.request_push(task, request())
    assert ran(ops, task) == [False]


# The card after the last try


def asked(ops, task):
    """The card's ID, after three failures."""
    e = fail(ops, task, 3)
    assert str(e).endswith(f"looking\nThe user was asked as Q{e.item}. End your turn now.")
    assert "try 3 of 3" in str(e) and "Fix the cause" not in str(e)
    return e.item


def test_the_last_try_asks_you(ops, task, tree, flow_of):
    ops.store.open_turn(1)
    q = asked(ops, task)
    i = ops.store.item(q)
    assert (i["kind"], i["title"], i["state"]) == ("decision", "Verify failed 3 times", "open")
    assert json.loads(i["payload"]) == {"check": {"step": "Verify", "command": FIXED}}
    said = f"The command `{FIXED}` still fails. The end of its output:\n\n```\nlooking\n```"
    assert i["brief"] == said
    options = json.loads(i["options"])
    assert [o["label"] for o in options] == ["Try again", "Skip this check", "Stop the task"]
    assert [o["recommended"] for o in options] == [True, False, False]
    assert options[0]["detail"] == "The agent gets your note and 3 more tries."
    assert not ops.store.session(task)["turn_open"]


def test_a_single_try(ops, task, tree, flow_of):
    flow_of("Verify (check: false, tries: 1)")
    e = fail(ops, task)
    i = ops.store.item(e.item)
    assert i["title"] == "Verify failed" and i["brief"].endswith("It printed nothing.")
    assert "1 more try." in json.loads(i["options"])[0]["detail"]
    ops.answer(e.item, "a")
    assert "You have 1 more try." in ops.store.pending(task)[0]["body"]


def test_a_brief_keeps_the_end_of_the_output():
    brief = prompts.check_brief("x", "\n".join(f"line {n} ```" for n in range(40)))
    assert "\n\n````\nline 25 ```" in brief and brief.endswith("line 39 ```\n````")
    assert len(prompts.check_brief("x", "y" * 9000)) < 1600


@pytest.mark.parametrize(
    ("answer", "note"),
    [("a", ""), ("OPTION\n\nLook at the clock", "Look at the clock"), ("Use a mock", "Use a mock")],
)
def test_try_again(ops, task, tree, flow_of, answer, note):
    q = asked(ops, task)
    option = prompts.option_text(ops.store.item(q), "a")
    ops.answer(q, answer.replace("OPTION", option))
    [m] = ops.store.pending(task)
    first = f"Q{q}: the user wants you to try Verify again. You have 3 more tries."
    run = f"Fix the cause, commit and run `cabana check T{task} Verify`."
    assert m["body"] == "\n\n".join(x for x in (first, note, run, prompts.RULES) if x)
    assert fail(ops, task).item is None
    assert "try 2 of 3" in str(fail(ops, task))
    assert ops.store.item(fail(ops, task).item)["title"] == "Verify failed 3 times"


def test_skip(ops, task, tree, flow_of):
    q = asked(ops, task)
    ops.answer(q, prompts.option_text(ops.store.item(q), "b") + "\n\nIt is flaky")
    [m] = ops.store.pending(task)
    assert m["body"].startswith(f"Q{q}: the user skips Verify for the rest of this task.")
    assert "\n\nIt is flaky\n\n" in m["body"]
    with pytest.raises(CabanaError, match="The user skipped Verify. Go on"):
        ops.check(task, "Verify")
    ops.step(task, "Report")
    ops.request_push(task, request())
    assert ran(ops, task) == [False] * 3


@pytest.mark.parametrize("goes_on", ["message", "resume"])
def test_stop(ops, sup, task, tree, flow_of, goes_on):
    q = asked(ops, task)
    ops.runner.sessions["s1"] = SessionStatus.WORKING
    ops.answer(q, prompts.option_text(ops.store.item(q), "c") + "\n\nNot worth it")
    assert ops.runner.interrupted == ["s1"] and not ops.store.pending(task)
    assert ops.store.item(q)["answer"].endswith("Not worth it")
    s = ops.store.session(task)
    assert s["stopped"] and not s["turn_open"]
    assert ops.store.task(task)["state"] == "active" and tree.exists()
    with pytest.raises(CabanaError, match="The user stopped you"):
        ops.check(task, "Verify")
    if goes_on == "message":
        ops.note(task, "Try once more")
        sup.tick()
    else:
        ops.resume(task)
    assert len(ops.runner.sent) == 1 and not ops.store.session(task)["stopped"]
    assert "try 1 of 3" in str(fail(ops, task))


def test_the_agent_cannot_get_around_the_card(ops, task, tree, flow_of):
    q = asked(ops, task)
    with pytest.raises(CabanaError, match=f"Q{q} is about a failed check. Tell the user"):
        ops.answered(q, "b")
    for command in (ops.done_step, ops.request_push):
        with pytest.raises(CabanaError, match=f"Q{q} waits for the user. End your turn"):
            command(task, request())
    with pytest.raises(CabanaError, match="has an open question"):
        ops.check(task, "Verify")
    assert ops.store.item(q)["state"] == "open" and ran(ops, task) == [False] * 3


@pytest.mark.parametrize("option", ["a", "b", "c"])
def test_undo_brings_the_check_back(ops, task, tree, flow_of, option):
    q = asked(ops, task)
    ops.answer(q, option)
    assert undo.offers(ops.store, ops.store.item(q)) == "undo"
    undo.undo(ops, q)
    assert gate.waiting(ops.store, task)["id"] == q
    assert gate.first_unsettled(ops.store, task, ops._flow(ops.store.task(task))) == 1
    ops.answer(q, "a")
    assert ops.store.pending(task)[-1]["body"].startswith(f"Q{q}: the user wants you to try")
    ops.store.open_turn(1)
    ops.ask(task, question())
    assert undo.offers(ops.store, ops.store.item(q)) is None  # no Change decision


def test_done_step_names_what_did_not_pass(ops, task, tree, flow_of):
    q = ops.done_step(task, "All done.")
    assert ops.store.item(q)["brief"] == "All done.\n\nDid not pass: Verify."
    assert ops.store.task(task)["summary"] == "All done."
    fix(tree)
    ops.check(task, "Verify")
    assert ops.store.item(ops.done_step(task, "Done."))["brief"] == "Done."
    commit(tree, "later")
    assert "Did not pass" in ops.store.item(ops.done_step(task, "Done."))["brief"]


@pytest.mark.parametrize(("note", "kind"), [("", "recheck"), ("\n\nMake it blue", "full")])
def test_only_a_note_asks_the_verifier_for_more(ops, task, tree, flow_of, note, kind):
    flow_of(f"Verify (check: {FIXED})", "Test (verifier)")
    fix(tree)
    ops.check(task, "Verify")
    ops.subagent(task, "verifier", "x", "Job", "s1")
    found = {"items": [item(1, "fail")]}
    proof.path(ops._work(task), 1).write_text(json.dumps(found))
    sh("git", "rm", "-q", "fixed", cwd=tree)
    sh("git", "commit", "-m", "broken", cwd=tree)
    q = asked(ops, task)
    ops.answer(q, prompts.option_text(ops.store.item(q), "a") + note)
    told = prompts.asked(ops.store, task)
    assert (f"## Q{q}\n" in told) == ("Make it blue" in told) == bool(note)
    ops.store.open_turn(1)
    fix(tree)
    ops.check(task, "Verify")
    ops.subagent(task, "verifier", "x", "Job", "s1")
    assert proof.runs(ops.store, task)[-1]["kind"] == kind
