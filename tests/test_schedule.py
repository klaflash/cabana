"""A task that starts by itself at a set time."""

import time
from datetime import datetime

import pytest
from test_after import line, look, run, started, web  # noqa: F401

from cabana import after, schedule
from cabana.config import CabanaError


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """A Friday morning in New York. Move it with `clock.go`."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()

    class Clock:
        def go(self, local):
            self.now = datetime.fromisoformat(local).astimezone()

    at = Clock()
    at.go("2027-01-01T08:00")
    monkeypatch.setattr(schedule, "clock", lambda: at.now)
    yield at
    monkeypatch.undo()
    time.tzset()


def choose(ops, t, at, repeats=None):
    with ops.store.tx():
        schedule.choose(ops, t, at, repeats)


def waiting(ops):
    """The task that waits for its time, and when that is here."""
    [t] = [t for t in ops.store.tasks() if t["starts_at"]]
    return t["id"], f"{datetime.fromisoformat(t['starts_at']).astimezone():%Y-%m-%dT%H:%M}"


def test_it_starts_at_its_time(ops, sup, task, clock):
    choose(ops, task, "2027-01-01T09:00")
    assert line(ops, sup, task)[:2] == ("waiting", "Starts at 9:00 AM")
    clock.go("2027-01-01T08:59")
    look(ops, sup)
    assert not started(ops, task)
    clock.go("2027-01-01T09:00:03")
    look(ops, sup)
    look(ops, sup)
    assert len(ops.runner.started) == 1 and ops.store.task(task)["starts_at"] is None
    assert ops.store.open_items(task) == [] and not sup.starting.tasks


def test_a_late_one_asks_you_and_never_starts_by_itself(ops, sup, web, task, clock):  # noqa: F811
    choose(ops, task, "2027-01-01T09:00")
    clock.go("2027-01-02T07:30")  # the computer slept
    look(ops, sup)
    look(ops, sup)
    [card] = ops.store.open_items(task)
    assert "missed its start" in card["title"] and "on Jan 1 at 9:00 AM" in card["brief"]
    assert not started(ops, task)
    assert line(ops, sup, task)[:2] == ("need", "Did not start")
    assert web.post(f"/api/tasks/{task}/start").status_code == 200
    assert started(ops, task) and ops.store.open_items(task) == []


def test_a_late_one_can_be_kept_for_later(ops, sup, task, clock):
    choose(ops, task, "2027-01-01T09:00")
    clock.go("2027-01-01T09:11")
    look(ops, sup)
    ops.dismiss(ops.store.open_items(task)[0]["id"])
    look(ops, sup)
    assert line(ops, sup, task)[:2] == ("idle", "Not started")


def test_each_run_of_a_repeating_one_is_a_new_task(ops, sup, clock):
    t = ops.store.new_task("Update packages", "app", "All", name="Packages", workflow="simple")
    ops.store.add_link(t, "https://example.com", "list")
    ops.store.set("task", t, lead="m", lead_agent="codex", automerge=1)
    choose(ops, t, "2027-01-01T09:00", "daily")
    assert line(ops, sup, t)[1] == "Starts at 9:00 AM, every day"
    clock.go("2027-01-01T09:00:02")
    look(ops, sup)
    look(ops, sup)
    assert started(ops, t) and len(ops.runner.started) == 1
    copy, at = waiting(ops)
    assert copy != t and at == "2027-01-02T09:00"
    same = ("title", "name", "body", "project", "workflow", "workflow_by", "automerge")
    same += ("lead", "lead_agent", "cloud")
    assert [ops.store.task(copy)[k] for k in same] == [ops.store.task(t)[k] for k in same]
    assert [x["note"] for x in ops.store.links(copy)] == ["list"]
    ops.delete(copy)  # which ends it
    assert not [x for x in ops.store.tasks() if x["starts_at"]]


def test_a_repeating_one_that_slept_through_several_asks_once(ops, sup, task, clock):
    choose(ops, task, "2027-01-01T09:00", "daily")
    clock.go("2027-01-05T12:00")
    look(ops, sup)
    look(ops, sup)
    copy, at = waiting(ops)
    assert at == "2027-01-06T09:00" and not ops.runner.started
    [card] = ops.store.open_items(task)
    assert f"T{copy}, on Jan 6 at 9:00 AM" in card["brief"]
    assert ops.store.open_items(copy) == []


def test_an_early_start_by_hand_keeps_the_next_run(ops, task):
    choose(ops, task, "2027-01-01T09:00", "weekly")
    ops.start(task)
    copy, at = waiting(ops)
    assert copy != task and at == "2027-01-01T09:00"


@pytest.mark.parametrize(
    ("first", "repeats", "now", "then"),
    [
        ("2027-01-01T09:00", "weekdays", "2027-01-01T09:00", "2027-01-04T09:00"),
        ("2027-01-01T09:00", "weekly", "2027-01-01T09:00", "2027-01-08T09:00"),
        # The clocks change on March 14 at 2:00, so there is no 2:30 that day.
        ("2027-03-13T09:00", "daily", "2027-03-13T09:00", "2027-03-14T09:00"),
        ("2027-03-13T02:30", "daily", "2027-03-14T04:00", "2027-03-15T02:30"),
    ],
)
def test_the_next_run(ops, sup, task, clock, first, repeats, now, then):
    choose(ops, task, first, repeats)
    clock.go(now)
    look(ops, sup)
    assert waiting(ops)[1] == then


def test_weekdays_skip_a_first_run_on_a_weekend(ops, task):
    choose(ops, task, "2027-01-02T09:00", "weekdays")
    assert waiting(ops) == (task, "2027-01-04T09:00")


def test_a_failed_start_asks_you_and_keeps_the_next_run(ops, sup, task, clock, monkeypatch):
    def fail(*args):
        raise CabanaError("no space left")

    monkeypatch.setattr(ops.runner, "start", fail)
    choose(ops, task, "2027-01-01T09:00", "daily")
    clock.go("2027-01-01T09:00")
    look(ops, sup)
    look(ops, sup)
    [card] = ops.store.open_items(task)
    assert "no space left" in card["brief"] and "at 9:00 AM" in card["brief"]
    assert waiting(ops)[1] == "2027-01-02T09:00"


def test_an_ended_task_does_not_start(ops, sup, task, clock):
    choose(ops, task, "2027-01-01T09:00", "daily")
    ops.done(task)
    clock.go("2027-01-01T09:00")
    look(ops, sup)
    assert not ops.runner.started and len(ops.store.tasks(include_done=True)) == 1


def test_it_waits_for_a_time_or_a_task(ops, task):
    first = ops.store.new_task("First", "app")
    choose(ops, task, "2027-01-01T09:00", "daily")
    with ops.store.tx():
        after.choose(ops, task, first)
    t = ops.store.task(task)
    assert (t["starts_after"], t["starts_at"], t["repeats"]) == (first, None, None)
    choose(ops, task, "2027-01-01T09:00")
    assert ops.store.task(task)["starts_after"] is None


def test_what_is_refused(ops, web, task):  # noqa: F811
    def refused(t, why, **body):
        r = web.post(f"/api/tasks/{t}/at", json=body)
        assert r.status_code == 409 and why in r.json()["detail"]

    refused(task, "has passed", at="2027-01-01T07:59")
    refused(task, "needs a time like", at="soon")
    refused(task, "needs a time too", at="2027-01-05")
    refused(task, "repeats daily", at="2027-01-05T09:00", repeats="hourly")
    refused(ops.store.new_task("Nowhere", ""), "no project", at="2027-01-05T09:00")
    ops.start(task)
    refused(task, "has started", at="2027-01-05T09:00")


def test_the_page_sets_and_ends_it(ops, web):  # noqa: F811
    new = {"title": "Add logout", "project": "app", "at": "2027-01-01T14:00:00.000Z"}
    t = web.post("/api/tasks", json=new | {"repeats": "daily"}).json()["created"]
    assert waiting(ops) == (t, "2027-01-01T09:00")
    assert web.post(f"/api/tasks/{t}/at", json={"at": None}).status_code == 200
    assert (ops.store.task(t)["starts_at"], ops.store.task(t)["repeats"]) == (None, None)
    count = len(ops.store.tasks())
    assert web.post("/api/tasks", json=new | {"at": "2020-01-01T09:00"}).status_code == 409
    assert len(ops.store.tasks()) == count  # all or nothing


def test_the_commands(ops, run, capsys):  # noqa: F811
    run("new", "Add logout", "-p", "app", "--at", "2027-01-05T09:00", "--repeat", "weekly")
    t = int(capsys.readouterr().out.strip().removeprefix("T"))
    run("show", f"T{t}")
    run("ls")
    out = capsys.readouterr().out
    says = "on Jan 5 at 9:00 AM, every week"
    assert f"Starts: {says}" in out and f"active, starts {says}" in out
    run("edit", f"T{t}", "--title", "Log out")  # keeps the time
    assert f"It starts by itself {says}." in capsys.readouterr().out
    run("edit", f"T{t}", "--at", "none")
    assert ops.store.task(t)["starts_at"] is None
    for args in (["new", "x", "-p", "app"], ["edit", f"T{t}"]):
        with pytest.raises(CabanaError, match="--repeat needs --at"):
            run(*args, "--repeat", "daily")
