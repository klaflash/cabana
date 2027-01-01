"""Steps that a sub-agent must have done before the lead goes on, and how only you can skip them."""

import json

import pytest
from test_cabana import question
from test_cloud import ASK, world  # noqa: F401
from test_push import remote, request, tree  # noqa: F401
from test_steps import listed, put

from cabana import automerge, cli, prompts, revert, undo
from cabana.config import CabanaError
from cabana.runner.base import Subagent
from cabana.supervisor import Supervisor
from cabana.web.app import view


def ran(ops, *helpers):
    """Each one started an hour after the one before, long before any answer."""
    ops.runner.helpers = [
        Subagent(f"x{n}", "s1", f"{role}: x", "m", state, f"2026-01-01T0{n}:00:00+00:00")
        for n, (role, state) in enumerate(helpers)
    ]


PLANNED, BUILT, REVIEWED = ("Planner", "done"), ("Builder", "done"), ("Reviewer", "done")


@pytest.fixture
def complex_task(ops, task, tree):  # noqa: F811
    ops.store.set("task", task, workflow="complex")
    return task


def start(ops, task, role):
    ops.subagent(task, role, "x", "Job", "s1")


def agree(ops, task):
    ops.answer(ops.ask(task, question()), "a")


def test_from_the_plan_to_the_push(ops, complex_task):
    t = complex_task
    start(ops, t, "researcher")  # has no step
    with pytest.raises(CabanaError, match="Plan: no planner has finished"):
        start(ops, t, "builder")
    for state in ("working", "failed"):
        ran(ops, ("Planner", state))
        with pytest.raises(CabanaError, match="no planner has finished"):
            start(ops, t, "builder")
    ran(ops, PLANNED)
    with pytest.raises(CabanaError, match="not answered your question about what the planner"):
        start(ops, t, "builder")
    agree(ops, t)
    start(ops, t, "builder")
    ran(ops, PLANNED, ("Builder", "working"))
    with pytest.raises(CabanaError, match="Builder is still running"):
        start(ops, t, "reviewer")
    ran(ops, PLANNED, BUILT)
    with pytest.raises(CabanaError, match="Review: no reviewer has finished since the build"):
        ops.request_push(t, request())
    start(ops, t, "reviewer")
    ran(ops, PLANNED, BUILT, REVIEWED)
    q = ops.request_push(t, request())
    assert "skipped" not in json.loads(ops.store.item(q)["payload"])
    ops.answer(q, "Make it blue")  # needs no second plan or review
    start(ops, t, "builder")
    ran(ops, PLANNED, BUILT, REVIEWED, BUILT)
    ops.request_push(t, request())


def test_a_review_before_the_build_does_not_count(ops, complex_task):
    ran(ops, PLANNED, REVIEWED, BUILT)
    agree(ops, complex_task)
    with pytest.raises(CabanaError, match="Review: no reviewer"):
        ops.request_push(complex_task, request())


def test_the_lead_may_build_by_itself(ops, complex_task):
    ran(ops, PLANNED, REVIEWED)
    agree(ops, complex_task)
    ops.request_push(complex_task, request())


def test_sub_agents_of_an_earlier_chat_count(ops, complex_task):
    agree(ops, complex_task)
    ran(ops, ("Planner", "ended"))
    with pytest.raises(CabanaError, match="no planner has finished"):
        start(ops, complex_task, "builder")
    ops.store.subagent_done("x0", "2026-01-02")
    start(ops, complex_task, "builder")
    ops.store.event(complex_task, "cancelled", "x0")  # you stopped it
    with pytest.raises(CabanaError, match="no planner has finished"):
        start(ops, complex_task, "builder")


def test_only_you_can_skip_a_step(ops, complex_task, capsys):
    t = complex_task
    ran(ops, PLANNED, BUILT, ("Reviewer", "failed"), ("Reviewer", "failed"))
    agree(ops, t)
    with pytest.raises(CabanaError, match="'Build' is not a required step. .*Plan, Review"):
        ops.skip_step(t, "Build", "why")
    with pytest.raises(CabanaError, match="Plan is done"):
        ops.skip_step(t, "Plan", "why")
    with pytest.raises(CabanaError, match="limit 40"):
        ops.skip_step(t, "Review", "x " * 41)
    cli.agent(ops.store, ops, cli.parser().parse_args(["skip-step", f"T{t}", "Review", "No usage"]))
    assert "Asked Q" in capsys.readouterr().out
    [item] = ops.store.open_items(t)
    assert (item["title"], item["brief"]) == ("Go on without Review?", "No usage")
    for get_around in (
        lambda: ops.answered(item["id"], "b"),
        lambda: ops.request_push(t, request()),
        lambda: ops.done_step(t, "Done"),
    ):
        with pytest.raises(CabanaError, match="answer it in cabana|waits for the user"):
            get_around()
    ops.answer(item["id"], "b")
    told = ops.store.pending(t)[-1]["body"]
    assert "the user skips Review" in told
    assert f"## Q{item['id']}" not in prompts.asked(ops.store, t)
    q = ops.request_push(t, request())
    assert json.loads(ops.store.item(q)["payload"])["skipped"] == ["Review"]
    steps = view(ops, Supervisor(ops), t)["detail"]["steps"]
    assert [s["note"] for s in steps if s["name"] == "Review"][-1] == "skipped"


def test_your_other_answers_do_not_skip_it(ops, complex_task):
    t = complex_task
    ran(ops, PLANNED, BUILT)
    agree(ops, t)
    first = ops.skip_step(t, "Review", "No usage")
    ops.answer(first, "a\n\nUse another model")
    told = ops.store.pending(t)[-1]["body"]
    assert "does not skip Review" in told and "Use another model" in told
    ops.answer(ops.skip_step(t, "Review", "No usage"), "Wait an hour")
    assert "Wait an hour" in ops.store.pending(t)[-1]["body"]
    with pytest.raises(CabanaError, match="Review: no reviewer"):
        ops.request_push(t, request())
    ops.answer(ops.skip_step(t, "Review", "No usage"), "c")
    assert ops.store.session(t)["stopped"]


def test_a_skip_can_be_undone(ops, complex_task):
    t = complex_task
    ran(ops, PLANNED, BUILT)
    agree(ops, t)
    q = ops.skip_step(t, "Review", "No usage")
    ops.answer(q, "b")
    undo.undo(ops, q)
    with pytest.raises(CabanaError, match="waits for the user"):
        ops.request_push(t, request())


def test_a_skipped_step_always_asks_you(ops, complex_task):
    t = complex_task
    ops.store.set("task", t, automerge=1)
    (ops.cfg.home / automerge.FILE).write_text("---\nno_remote: merge\n---\n")
    ran(ops, PLANNED, BUILT)
    agree(ops, t)
    ops.answer(ops.skip_step(t, "Review", "No usage"), "b")
    ops.store.db.execute("UPDATE message SET delivered_at = created_at")
    payload = json.loads(ops.store.item(ops.request_push(t, request()))["payload"])
    assert payload["review_reason"] == "You skipped Review." and not payload.get("automatic")


def test_the_lead_cannot_leave_for_a_workflow_without_them(ops, task):
    ops.choose_workflow(task, "simple")
    told = ops.choose_workflow(task, "complex")
    assert "## Required steps" in told and f'skip-step T{task} Plan "why"' in told
    with pytest.raises(
        CabanaError, match="stays on complex, because simple has no Plan and Review"
    ):
        ops.choose_workflow(task, "simple")
    ops.choose_workflow(task, "epic")  # has both


def test_a_revert_needs_none(ops, complex_task, monkeypatch):
    monkeypatch.setattr(revert, "running", lambda *_: True)
    start(ops, complex_task, "builder")
    ops.request_push(complex_task, request())


@pytest.mark.parametrize("step", ["Look (reviewer, optional)", "Look (builder)", "Look"])
def test_what_is_not_required(ops, task, tree, step):  # noqa: F811
    put(ops._kept_files(task), "workflows/mine.md", listed(step, "Report"))
    ops.store.set("task", task, workflow="mine")
    ops.step(task, "Report")
    ops.request_push(task, request())


def test_in_the_cloud_the_reports_count(world):  # noqa: F811
    world.start()
    world.end(ASK)  # names a planner
    [item] = world.store.open_items(world.task)
    lacks = world.ops._lacking(world.store.task(world.task))
    assert [x.partition(":")[0] for x in lacks] == ["Plan", "Review"]
    world.ops.answer(item["id"], "a")
    lacks = world.ops._lacking(world.store.task(world.task))
    assert [x.partition(":")[0] for x in lacks] == ["Review"]
    world.watch.round()
    world.end({"kind": "skip-step", "step": "Review", "text": "It cannot start"})
    [item] = world.store.open_items(world.task)
    assert item["title"] == "Go on without Review?"
    world.ops.answer(item["id"], "b")
    assert world.ops._lacking(world.store.task(world.task)) == []
