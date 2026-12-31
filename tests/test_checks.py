"""The checks of a workflow's steps: what counts as passed, and what holds the lead."""

import json

import pytest

from cabana import gate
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
