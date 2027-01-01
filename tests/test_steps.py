import json
import os
import subprocess
from datetime import UTC, datetime, timedelta

import pytest
from test_cabana import question
from test_push import configure

from cabana import prompts, store
from cabana.config import CabanaError
from cabana.runner.base import SessionStatus, Subagent
from cabana.supervisor import Supervisor
from cabana.web.app import view
from cabana.workflows import Step


def put(home, name, text):
    path = home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def listed(*lines):
    steps = "".join(f"  - {x}\n" for x in lines)
    return f"---\ndescription: x\nsteps:\n{steps}---\nDo it.\n"


AFTER_BUILD = ["Review", "Fix review findings", "Run tests", "Your approval"]


@pytest.fixture
def sup(ops):
    configure(ops, test=["true"])
    return Supervisor(ops)


@pytest.fixture
def seen(ops, sup, task):
    """The steps as one line of text: + done, > now, ! failed, - not started."""

    def read(*helpers):
        if helpers:
            ops.runner.helpers = [
                Subagent(f"x{n}", "s1", f"{role}: x", "m", state, f"2026-01-01T0{n}:00:00Z", "t")
                for n, (role, state) in enumerate(helpers)
            ]
            sup.subagents = ops.runner.helpers
        marks = {"done": "+", "now": ">", "failed": "!", "next": "-"}
        steps = view(ops, sup, task)["detail"]["steps"]
        return ", ".join(marks[s["state"]] + s["name"] for s in steps)

    return read


def begin(ops, task, level):
    ops.store.set("task", task, workflow=level)
    ops.start(task)


def push(ops, task):
    ops.store.end_turn(task)
    payload = json.dumps({"commit": "c", "checks": [], "files": 1, "added": 1, "removed": 0})
    return ops.store.add_item(task, "push", "t", "b", payload=payload)


def answer_push(ops, task, text):
    q = push(ops, task)
    ops.store.set("item", q, state="answered", answer=text, answered_at="2026-02-01")


def test_a_complex_task_from_start_to_approval(ops, task, seen):
    assert seen() == ""  # not started
    begin(ops, task, "complex")
    rest = "-Review, -Fix review findings, -Run tests, -Your approval"
    assert seen() == f">Plan, -Build, {rest}"
    research = ("Researcher", "working")
    assert seen(research) == f">Research, -Plan, -Build, {rest}"
    planner = ("Planner", "done")
    assert seen(("Planner", "working")) == f">Plan, -Build, {rest}"
    assert seen(planner) == f">Plan, -Build, {rest}"  # the lead has not asked you yet
    q = ops.ask(task, question())
    assert seen() == f">Plan, -Build, {rest}"
    ops.answer(q, "a")
    assert seen() == f"+Plan, >Build, {rest}"
    builder = ("Builder", "done")
    assert seen(planner, ("Builder", "working")) == f"+Plan, >Build, {rest}"
    rest = "-Fix review findings, -Run tests, -Your approval"
    assert seen(planner, builder) == f"+Plan, +Build, >Review, {rest}"
    assert seen(planner, builder, ("Reviewer", "working")) == f"+Plan, +Build, >Review, {rest}"
    seen(planner, builder, ("Reviewer", "done"))
    done = "+Plan, +Build, +Review"
    assert seen() == f"{done}, >Fix review findings, -Run tests, -Your approval"
    ops.store.set("session", 1, checks_pid=os.getpid())
    assert seen() == f"{done}, +Fix review findings, >Run tests, -Your approval"
    push(ops, task)
    assert seen() == f"{done}, +Fix review findings, +Run tests, >Your approval"


def test_a_build_in_parts_lasts_until_the_review(ops, task, seen):
    begin(ops, task, "epic")
    planner, built = ("Planner", "done"), ("Builder", "done")
    seen(planner)
    ops.answer(ops.ask(task, question()), "a")
    end = "-Fix review findings, -Run tests, -Your approval"
    assert seen(planner) == f"+Plan, >Build, -Review, {end}"
    assert seen(planner, ("Builder", "working")) == f"+Plan, >Build, -Review, {end}"
    assert seen(planner, built) == f"+Plan, +Build, >Build, -Review, {end}"  # between two parts
    second = seen(planner, built, ("Builder", "working"))
    assert second == f"+Plan, +Build, >Build, -Review, {end}"
    failed = seen(planner, built, ("Builder", "failed"))
    assert failed == f"+Plan, +Build, !Build, >Build, -Review, {end}"
    review = seen(planner, built, built, ("Reviewer", "working"))
    assert review == f"+Plan, +Build, +Build, >Review, {end}"
    seen(planner, built, built)
    push(ops, task)
    end = "+Review, +Fix review findings, +Run tests, >Your approval"
    assert seen() == f"+Plan, +Build, +Build, {end}"


def planned(ops, task):
    """You answered the question about the plan."""
    ops.runner.helpers = [Subagent("p", "s1", "Planner: x", "m", "done", "2026-01-01", "t")]
    ops.answer(ops.ask(task, question()), "a")
    ops.store.db.execute("UPDATE message SET delivered_at = created_at")
    ops.store.open_turn(1)  # the lead has your answer and works on


def test_the_parts_still_to_come_show_under_build(ops, sup, task):
    begin(ops, task, "epic")
    planned(ops, task)

    def rows(*helpers):
        sup.subagents = [
            Subagent(f"b{n}", "s1", f"Builder: {doing}", "m", state, "t", "t")
            for n, (doing, state) in enumerate(helpers)
        ]
        steps = view(ops, sup, task)["detail"]["steps"]
        return [
            (s["state"], s["agent"]["doing"] if s["agent"] else (s["part"] or {}).get("name"))
            for s in steps
            if s["name"] == "Build"
        ]

    with pytest.raises(CabanaError, match="cabana parts"):
        ops.subagent(task, "builder", "part 1: store", "Job", "s1", worktree=True)
    for wrong in ("", "the store"):
        with pytest.raises(CabanaError, match="ROUND: name"):
            ops.parts(task, wrong)
    assert ops.parts(task, "1: store\n2: page\n2: import\n") == 3
    ops.subagent(task, "builder", "part 1: store", "Job", "s1", worktree=True)
    page, imports = ("next", "page"), ("next", "import")
    assert rows() == [("next", "store"), page, imports]  # still planning
    one = ("part 1: store", "done")
    assert rows(("part 1: store", "working")) == [("now", "part 1: store"), page, imports]
    built = ("done", "part 1: store")
    assert rows(one) == [built, ("now", None), page, imports]
    both = rows(one, ("part 3: import", "working"), ("part 2: page", "working"))
    assert both == [built, ("now", "part 2: page"), ("now", "part 3: import")]
    ops.store.event(task, "step", "Fix review findings")
    assert rows(one) == [built]  # the lead went on without the others


def test_the_leads_own_time_on_a_split_build_stays(ops, sup, task, clock):
    begin(ops, task, "epic")
    planned(ops, task)
    sup.subagents = ops.runner.helpers
    ops.parts(task, "1: store\n2: page")
    ops.step(task, "Build")
    clock(4)
    built = Subagent("b1", "s1", "Builder: part 1: store", "m", "working", "t", None)
    sup.subagents = [*ops.runner.helpers, built]
    clock(30)
    rows = [s for s in view(ops, sup, task)["detail"]["steps"] if s["name"] == "Build"]
    assert [(s["state"], (s["part"] or {}).get("round")) for s in rows] == [
        ("now", 1),
        ("done", None),
        ("next", 2),
    ]
    assert rows[1]["time"]["spent"] == 4 * 60


def test_only_a_workflow_with_parts_takes_them(ops, task):
    begin(ops, task, "simple")
    with pytest.raises(CabanaError, match="no step with parts"):
        ops.parts(task, "1: store")


def test_a_simple_task(ops, task, seen):
    begin(ops, task, "simple")
    assert seen() == ">Build, -Run tests, -Your approval"
    push(ops, task)
    assert seen() == "+Build, +Run tests, >Your approval"


def test_changes_you_ask_for_are_a_step(ops, task, seen):
    begin(ops, task, "simple")
    answer_push(ops, task, "Make it blue")
    ops.store.open_turn(1)
    assert seen() == "+Build, >Make changes, -Run tests, -Your approval"
    answer_push(ops, task, "Approved. ")
    assert seen() == "+Build, +Make changes, +Run tests, +Your approval"


def test_a_pull_request_leaves_nothing_until_you_ask_for_more(ops, task, seen):
    begin(ops, task, "simple")
    answer_push(ops, task, "Approved. ")
    assert seen() == "+Build, +Run tests, +Your approval"
    ops.note(task, "Also on the phone")
    assert seen() == "+Build, >Make changes, -Run tests, -Your approval"


def test_a_failed_sub_agent_is_tried_again(ops, task, seen):
    begin(ops, task, "complex")
    helpers = ("Planner", "done"), ("Builder", "failed")
    assert seen(*helpers).startswith("+Plan, !Build, >Build, -Review")
    assert seen(*helpers, ("Builder", "working")).startswith("+Plan, !Build, >Build, -Review")
    # The lead built it alone.
    assert seen(*helpers, ("Reviewer", "working")).startswith("+Plan, !Build, +Build, >Review")


def test_steps_the_lead_skipped_do_not_show(ops, task, seen):
    name, steps = "workflows/loose.md", ("Plan (planner, ask, optional)", "Build (builder)")
    put(ops.cfg.home, name, listed(*steps, "Review (reviewer, optional)", "Fix review findings"))
    begin(ops, task, "loose")
    push(ops, task)
    assert seen() == "+Build, +Run tests, >Your approval"


def test_a_sub_agent_of_a_closed_chat_stays_done(ops, task, sup, seen):
    begin(ops, task, "simple")
    seen(("Researcher", "done"))
    sup.tick()
    assert seen(("Researcher", "ended")) == "+Research, >Build, -Run tests, -Your approval"


def test_before_the_workflow_is_known(ops, task, seen):
    ops.start(task)
    assert seen() == ">Choose the workflow"
    ops.store.end_turn(task)
    assert seen() == ""


def test_finished_work_has_no_steps_to_come(ops, task, seen):
    begin(ops, task, "complex")
    ops.done_step(task, "Found it.")
    assert seen(("Researcher", "done")) == "+Research"
    ops.done(task)
    assert seen() == "+Research"


def test_a_finished_task_keeps_the_steps_of_an_approved_push(ops, task, seen):
    begin(ops, task, "simple")
    answer_push(ops, task, "Make it blue")
    answer_push(ops, task, "Approved. https://x/pr/1")
    answer_push(ops, task, "Not this one")  # after the approval, so it never shipped
    ops.done(task)
    assert seen() == "+Build, +Make changes, +Run tests, +Your approval"


def test_a_finished_task_merged_without_a_remote_keeps_its_steps(ops, task, seen):
    begin(ops, task, "complex")
    answer_push(ops, task, "Merged into main as abc1234.")
    ops.done(task)
    reviewed = "+Review, +Fix review findings, +Run tests, +Your approval"
    assert seen(("Builder", "done"), ("Reviewer", "done")) == f"+Plan, +Build, {reviewed}"


def test_a_finished_task_whose_push_was_not_approved(ops, task, seen):
    begin(ops, task, "simple")
    answer_push(ops, task, "Drop it")
    ops.done(task)
    assert seen() == ""


def test_a_project_without_tests(ops, task, seen):
    begin(ops, task, "simple")
    configure(ops, test=[])
    assert seen() == ">Build, -Your approval"


def test_a_killed_test_run_is_not_shown(ops, task, seen):
    begin(ops, task, "simple")
    p = subprocess.Popen(["true"])
    p.wait()
    ops.store.set("session", 1, checks_pid=p.pid, status=SessionStatus.WORKING)
    assert seen().startswith(">Build")


@pytest.fixture
def clock(ops, sup, task, monkeypatch):
    """Lets minutes pass, with `cabana serve` looking before and after."""
    at = datetime(2026, 12, 28, tzinfo=UTC)
    monkeypatch.setattr("cabana.store.now", lambda: at.isoformat(timespec="microseconds"))
    sup.checked_at = "t"

    def wait(minutes):
        nonlocal at
        sup.stages()
        at += timedelta(minutes=minutes)
        sup.stages()

    return wait


@pytest.fixture
def minutes(ops, sup, task):
    def read():
        steps = view(ops, sup, task)["detail"]["steps"]
        out = {}
        for s in steps:
            if s["time"]:
                out[s["name"]] = out.get(s["name"], 0) + s["time"]["spent"] / 60
        return out

    return read


def test_the_time_of_each_step(ops, task, clock, minutes):
    begin(ops, task, "simple")
    clock(10)
    ops.store.set("session", 1, checks_pid=os.getpid())
    clock(3)
    push(ops, task)
    clock(60)
    assert minutes() == {"Build": 10, "Run tests": 3, "Your approval": 0}  # the last one still runs
    ops.store.withdraw(task, "push")
    answer_push(ops, task, "Make it blue")
    ops.store.set("session", 1, checks_pid=None)
    ops.store.open_turn(1)
    clock(5)
    push(ops, task)
    clock(20)
    ops.store.db.execute(
        "UPDATE item SET state = 'answered', answer = 'Approved. https://x/pr/1', "
        "answered_at = '2026-12-28' WHERE state = 'open'"
    )
    ops.done(task)
    clock(999)  # nothing counts once it is done
    expected = {"Build": 10, "Make changes": 5, "Run tests": 3, "Your approval": 80}
    assert minutes() == expected


def test_no_time_counts_while_the_lead_waits(ops, task, clock, minutes):
    begin(ops, task, "simple")
    clock(10)
    q = ops.ask(task, question())
    ops.store.set("session", 1, status=SessionStatus.IDLE)
    clock(500)
    assert minutes() == {"Build": 10}
    ops.answer(q, "a")
    ops.store.set("message", ops.store.pending()[0]["id"], delivered_at="t")
    ops.store.open_turn(1)
    clock(7)
    ops.ask(task, question())
    clock(1)
    assert minutes() == {"Build": 17}


def test_a_sub_agents_work_is_not_the_leads(ops, sup, task, clock, minutes):
    begin(ops, task, "complex")
    clock(4)
    sup.subagents = [Subagent("x1", "s1", "Planner: x", "m", "working", "t", None)]
    clock(30)
    sup.subagents = []
    clock(1)
    assert minutes() == {"Plan": 4}


def test_a_late_look_does_not_restart_a_finished_task(ops, task):
    begin(ops, task, "simple")
    ops.store.stage(task, "Build")
    ops.done(task)
    ops.store.stage(task, "Build")
    assert [e["body"] for e in ops.store.events(task, "stage")] == ["Build", ""]


def test_a_verified_task_with_a_recheck(ops, task, seen):
    begin(ops, task, "verified")
    end = "-Run tests, -Your approval"
    assert seen() == f">Build, -Verify, -Fix what failed, {end}"
    first = ("Verifier", "done")
    assert seen(("Verifier", "working")) == f"+Build, >Verify, -Fix what failed, {end}"
    assert seen(first) == f"+Build, +Verify, >Fix what failed, {end}"
    again = f"+Build, +Verify, >Verify, -Fix what failed, {end}"
    assert seen(first, ("Verifier", "working")) == again
    assert seen(first, first) == f"+Build, +Verify, +Verify, >Fix what failed, {end}"


@pytest.fixture
def timeline(ops, sup, task):
    """The rows for these stages and sub-agents, given by the minute at which they began."""

    def read(stages, helpers=()):
        for minute, name in stages:
            ops.store.stage(task, name)
            last = ops.store.events(task, "stage")[-1]["id"]
            ops.store.db.execute(
                "UPDATE event SET created_at = ? WHERE id = ?", (at_time(minute), last)
            )
        sup.subagents = [
            Subagent(f"x{n}", "s1", f"{role}: x", "m", state, at_time(minute), "t")
            for n, (minute, role, state) in enumerate(helpers)
        ]
        steps = view(ops, sup, task)["detail"]["steps"]
        return [
            (s["name"], s["state"], s["time"] and round(s["time"]["spent"] / 60, 1)) for s in steps
        ]

    return read


def at_time(minute):
    return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=minute)).isoformat()


def test_steps_show_in_the_order_they_ran(ops, task, timeline):
    begin(ops, task, "verified")
    answer_push(ops, task, "Make it blue")
    ops.store.open_turn(1)
    ops.store.set("session", 1, checks_pid=os.getpid())
    stages = [(0, "Build"), (8, ""), (12, "Fix what failed"), (12.2, "Run tests")]
    stages += [(15, "Your approval"), (17, "Make changes"), (19, "")]
    stages += [(22, "Make changes"), (22.1, "Run tests")]  # brief: it only began the tests
    helpers = [(8, "Verifier", "done"), (19, "Verifier", "done")]
    assert timeline(stages, helpers) == [
        ("Build", "done", 8),
        ("Verify", "done", None),
        ("Fix what failed", "done", 0.2),
        ("Run tests", "done", 2.8),
        ("Your approval", "done", 2),
        ("Make changes", "done", 2.1),
        ("Verify", "done", None),
        ("Run tests", "now", 0),
        ("Your approval", "next", None),
    ]


def test_a_fix_between_two_checks_of_the_result(ops, task, timeline):
    begin(ops, task, "verified")
    stages = [(0, "Build"), (8, ""), (12, "Fix what failed"), (22, "")]
    helpers = [(8, "Verifier", "done"), (22, "Verifier", "working")]
    assert timeline(stages, helpers) == [
        ("Build", "done", 8),
        ("Verify", "done", None),
        ("Fix what failed", "done", 10),
        ("Verify", "now", None),
        ("Fix what failed", "next", None),
        ("Run tests", "next", None),
        ("Your approval", "next", None),
    ]


def test_a_pause_does_not_split_a_step(ops, task, timeline):
    begin(ops, task, "simple")
    rows = timeline([(0, "Build"), (5, ""), (50, "Build"), (52, "")])
    assert rows[0] == ("Build", "now", 7) and rows[1][0] == "Run tests"


def test_what_the_lead_did_before_a_failed_sub_agent_has_no_row(ops, task, timeline):
    begin(ops, task, "complex")
    stages = [(0, "Build"), (1, ""), (9, "Build")]
    rows = timeline(stages, [(1, "Builder", "failed")])
    assert rows[1:4] == [("Build", "failed", None), ("Build", "now", 0), ("Review", "next", None)]


def test_the_tests_run_beside_your_approval(ops, sup, task, clock, seen):
    begin(ops, task, "simple")
    clock(8)
    q = push(ops, task)
    ops.store.set("item", q, created_at="2026-12-28T00:07:59+00:00")  # the clock stands still

    def tests(**values):
        p = json.loads(ops.store.item(q)["payload"])
        p["tests"] = p.get("tests", {}) | values
        ops.store.set("item", q, payload=json.dumps(p))

    def rows():
        steps = view(ops, sup, task)["detail"]["steps"]
        return [(s["name"], s["state"], s["time"] and s["time"]["spent"] / 60) for s in steps]

    tests(state="waiting")
    assert seen() == "+Build, >Run tests, >Your approval"
    started = store.now()
    tests(state="running", started_at=started)
    clock(3)
    p = json.loads(ops.store.item(q)["payload"])
    ops.store.set("item", q, payload=json.dumps(p | {"approved": True}))
    assert seen() == "+Build, >Run tests, +Your approval"
    clock(2)
    tests(state="passed", ended_at=store.now())
    assert rows() == [
        ("Build", "done", 8),
        ("Run tests", "done", 5),
        ("Your approval", "done", 3),
    ]


def test_a_failed_test_run_keeps_its_row(ops, task, seen):
    begin(ops, task, "simple")
    q = push(ops, task)
    p = json.loads(ops.store.item(q)["payload"])
    tests = {"state": "failed", "started_at": store.now(), "ended_at": store.now()}
    ops.store.set("item", q, state="withdrawn", payload=json.dumps(p | {"tests": tests}))
    ops.store.open_turn(1)
    assert seen() == "!Run tests, >Build, -Run tests, -Your approval"


# Steps with a check


@pytest.fixture
def ship(ops, task):
    """Starts the task on a workflow with these steps, whose checks pass as the test says."""

    def use(*lines):
        put(ops.cfg.home, "workflows/ship.md", listed(*lines))
        begin(ops, task, "ship")

    return use


def ran(ops, task, passed, step="Verify", command="x", commit="c1"):
    body = {"step": step, "command": command, "passed": passed, "commits": {"app": commit}}
    ops.store.event(task, "check", json.dumps(body | {"output": ""}))


def ask_about(ops, task, step="Verify", command="x"):
    return ops.store.add_item(
        *(task, "decision", "Failed", "b"),
        payload=json.dumps({"check": {"step": step, "command": command}}),
        options=prompts.check_options(Step(step, check=command)),
    )


@pytest.fixture
def notes(ops, sup, task):
    def read():
        steps = view(ops, sup, task)["detail"]["steps"]
        return {s["name"]: s["note"] for s in steps if s["note"]}

    return read


def test_the_page_stays_at_a_check_until_it_passes(ops, task, seen, notes, ship):
    ship("Build (builder)", "Verify (check: x)", "Report")
    built = ("Builder", "done")
    end = "-Report, -Run tests, -Your approval"
    assert seen(("Builder", "working")) == f">Build, -Verify, {end}"
    assert seen(built) == f"+Build, >Verify, {end}" and notes() == {}
    ops.store.event(task, "step", "Report")  # whatever it said
    assert seen(built) == f"+Build, >Verify, {end}"
    ran(ops, task, False)
    assert notes() == {"Verify": "try 2 of 3"}
    ran(ops, task, False)
    assert notes() == {"Verify": "try 3 of 3"}
    ran(ops, task, False)
    q = ask_about(ops, task)
    assert notes() == {"Verify": "failed 3 times"} and seen(built) == f"+Build, >Verify, {end}"
    ops.answer(q, "a")
    assert notes() == {}
    ran(ops, task, False)
    assert notes() == {"Verify": "try 2 of 3"}
    ran(ops, task, True)
    assert notes() == {}
    past = "+Build, +Verify, >Report, -Run tests, -Your approval"
    assert seen(built) == past
    ran(ops, task, False, commit="c2")  # it passed before
    assert seen(built) == past and notes() == {}


def test_a_skipped_check_is_noted(ops, task, seen, notes, ship):
    ship("Build", "Verify (check: x, tries: 1)", "Report")
    ops.store.event(task, "step", "Report")
    ran(ops, task, False)
    q = ask_about(ops, task)
    assert notes() == {"Verify": "failed"}
    ops.answer(q, "b")
    assert seen() == "+Build, +Verify, >Report, -Run tests, -Your approval"
    assert notes() == {"Verify": "skipped"}


def test_a_step_that_asks_is_checked_first(ops, task, seen, notes, ship):
    ship("Plan (planner, ask, check: x)", "Build")
    planned = ("Planner", "done")
    rest = "-Build, -Run tests, -Your approval"
    q = ask_about(ops, task, "Plan")
    ops.answer(q, "a")  # not the answer about the plan
    assert seen(planned) == f">Plan, {rest}"
    ran(ops, task, False, "Plan")
    assert notes() == {"Plan": "try 2 of 3"}
    ran(ops, task, True, "Plan")
    assert seen(planned) == f">Plan, {rest}"
    ops.answer(ops.ask(task, question()), "a")
    assert seen(planned) == "+Plan, >Build, -Run tests, -Your approval"


def test_the_first_of_two_checks_holds(ops, task, seen, ship):
    ship("Build", "Lint (check: l)", "Verify (check: x)")
    ops.store.event(task, "step", "Verify")
    ran(ops, task, True)
    assert seen().startswith("+Build, >Lint, -Verify")
    ran(ops, task, True, "Lint", "l")
    assert seen().startswith("+Build, +Lint, >Verify")


def test_a_check_after_a_skipped_step_still_shows(ops, task, seen, ship):
    ship("Build (builder)", "Review (reviewer, optional)", "Verify (check: x)", "Report")
    ran(ops, task, True)
    ops.store.event(task, "step", "Report")
    end = "-Run tests, -Your approval"
    assert seen(("Builder", "done")) == f"+Build, +Verify, >Report, {end}"


@pytest.mark.parametrize(
    ("tests", "check", "row"), [(["true"], "x", "Run tests"), ([], "x", "Run checks"), ([], "", "")]
)
def test_the_checks_before_the_push_card(ops, task, seen, ship, tests, check, row):
    ship("Build", f"Verify (check: {check})" if check else "Verify")
    configure(ops, test=tests, lint=[])
    ops.store.set("session", 1, checks_pid=os.getpid())
    rows = f", >{row}" if row else ""
    assert seen() == f"+Build, +Verify{rows}, -Your approval"


def test_the_time_goes_on_while_the_note_changes(ops, task, clock, minutes, notes, ship):
    ship("Verify (check: x)")
    clock(4)
    ran(ops, task, False)
    clock(5)
    assert notes() == {"Verify": "try 2 of 3"}
    push(ops, task)
    clock(1)
    assert minutes()["Verify"] == 9


def test_a_revert_waits_for_no_check(ops, task, seen, notes, ship):
    ship("Build", "Verify (check: x)", "Report")
    ran(ops, task, False)
    ops.store.event(task, "step", "Report")
    ops.store.event(task, "revert", "{}")
    assert "+Verify, >Report" in seen() and notes() == {}


def test_only_the_last_row_of_a_step_has_the_note(ops, sup, task, seen, ship):
    ship("Build (builder, check: x)", "Report")
    ran(ops, task, False, "Build")
    seen(("Builder", "done"), ("Builder", "done"))
    rows = view(ops, sup, task)["detail"]["steps"]
    assert [s["note"] for s in rows if s["name"] == "Build"] == [None, "try 2 of 3"]
