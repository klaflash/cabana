"""A task that starts by itself once another one is done."""

import json

import pytest
from fastapi.testclient import TestClient

from cabana import after, cli, cloud
from cabana.config import CabanaError
from cabana.web.app import create_app, view

HOST = "http://127.0.0.1:4317"
PR = "https://example.com/pull/7"


@pytest.fixture
def web(sup):
    return TestClient(create_app(sup), base_url=HOST, headers={"Origin": HOST})


@pytest.fixture
def run(ops, monkeypatch):
    (ops.cfg.home / "config.toml").write_text(
        '[runner]\nharness = "cursor"\n[models]\n'
        + "".join(f'{r} = "m-{r}"\n' for r in ("lead", "cheap", "strong", "review"))
        + f'[projects.app]\npath = "{ops.cfg.now.projects["app"].path}"\nrunner_project = "app"\n'
    )
    return lambda *args: cli.run(cli.parser().parse_args(args))


@pytest.fixture
def second(ops, task):
    """It waits for `task`, which has started."""
    ops.start(task)
    t = ops.store.new_task("Add logout", "app", name="Logout")
    choose(ops, t, task)
    return t


def choose(ops, t, first):
    with ops.store.tx():
        after.choose(ops, t, first)


def look(ops, sup):
    after.start_ready(ops, sup.starting)


def approved(ops, task):
    """Its push was approved and its pull request is open."""
    push = json.dumps({"commit": "c1"})
    q = ops.store.add_item(task, "push", "x", "x", payload=push)
    ops.store.set("item", q, state="answered", answer=f"Approved. {PR}", answered_at="2027")
    ops.store.set("task", task, pr_url=PR, pr=json.dumps({"state": "open"}))


def merged(ops, task):
    ops.store.set("task", task, pr=json.dumps({"state": "merged", "checks": "running"}))


def line(ops, sup, t):
    [x] = [x for x in view(ops, sup)["tasks"] if x["id"] == t]
    return x["status"], x["line"], x["after"]


def started(ops, t):
    return ops.store.session(t) is not None


def test_it_starts_once_the_other_is_done(ops, sup, task, second):
    assert line(ops, sup, second) == ("waiting", f"Starts after T{task}", task)
    look(ops, sup)
    approved(ops, task)
    look(ops, sup)
    assert not started(ops, second)
    merged(ops, task)  # its pipeline still runs
    look(ops, sup)
    assert not started(ops, second)
    ops.done(task)
    look(ops, sup)
    assert started(ops, second) and ops.store.task(second)["starts_after"] is None
    look(ops, sup)
    assert len(ops.runner.started) == 2 and not sup.starting.tasks
    assert ops.store.open_items(second) == []


def test_it_starts_if_there_was_nothing_to_merge(ops, sup, task, second):
    ops.done(task)
    look(ops, sup)
    assert started(ops, second)


def test_tasks_can_wait_in_a_row(ops, sup, task, second):
    third = ops.store.new_task("Third", "app")
    choose(ops, third, second)
    ops.done(task)
    look(ops, sup)
    assert started(ops, second) and not started(ops, third)
    ops.done(second)
    look(ops, sup)
    assert started(ops, third)


@pytest.mark.parametrize("how", ["cancelled", "deleted", "pull request"])
def test_you_are_asked_if_the_other_did_not_work_out(ops, sup, web, task, how):
    t = ops.store.new_task("Add logout", "app")
    if how == "deleted":
        choose(ops, t, task)
        ops.delete(task)
    else:
        ops.start(task)
        choose(ops, t, task)
        if how == "cancelled":
            ops.cancel(task)
        else:
            approved(ops, task)
            ops.done(task)
    look(ops, sup)
    look(ops, sup)
    [card] = ops.store.open_items(t)
    assert how in card["brief"] and f"T{task} (Login)" in card["brief"]
    assert not started(ops, t)
    assert line(ops, sup, t) == ("need", "Did not start", None)
    assert view(ops, sup)["items"][0]["start"]
    assert web.post(f"/api/tasks/{t}/start").status_code == 200
    assert started(ops, t) and ops.store.open_items(t) == []


def test_it_can_be_kept_for_later(ops, sup, task, second):
    ops.cancel(task)
    look(ops, sup)
    [card] = ops.store.open_items(second)
    ops.dismiss(card["id"])
    look(ops, sup)
    assert line(ops, sup, second) == ("idle", "Not started", None)


def test_a_failed_start_asks_you_once(ops, sup, task, second, monkeypatch):
    def fail(*args):
        raise CabanaError("no space left")

    monkeypatch.setattr(ops.runner, "start", fail)
    ops.done(task)
    look(ops, sup)
    look(ops, sup)
    [card] = ops.store.open_items(second)
    assert "no space left" in card["brief"] and not started(ops, second)
    assert ops.store.task(second)["starts_after"] is None and not sup.starting.tasks


def test_it_gets_the_newest_base_branch(ops, sup, repo, task, second, monkeypatch):
    seen = []
    monkeypatch.setattr("cabana.after.local.no_remote", lambda path: False)
    monkeypatch.setattr(cloud, "fetch", lambda *args: seen.append(args))
    ops.done(task)
    look(ops, sup)
    assert seen == [(repo, "main")] and started(ops, second)


def test_not_twice_at_once(ops, sup, web, task, second):
    ops.done(task)
    sup.starting.claim(second)  # you clicked Start
    look(ops, sup)
    assert not started(ops, second)
    assert web.post(f"/api/tasks/{second}/after", json={"task": None}).status_code == 409
    sup.starting.drop(second)
    ops.start(second)
    look(ops, sup)
    assert len(ops.runner.started) == 2


def test_what_it_cannot_wait_for(ops, web, task, second):
    def refused(t, first, why):
        r = web.post(f"/api/tasks/{t}/after", json={"task": first})
        assert r.status_code == 409 and why in r.json()["detail"]

    third = ops.store.new_task("Third", "app")
    choose(ops, third, second)
    refused(second, second, "already waits")
    refused(second, third, "already waits")
    refused(task, third, "has started")
    refused(third, 99, "No task")
    refused(ops.store.new_task("Nowhere", ""), task, "no project")
    ops.done(task)
    refused(third, task, "already done")
    ops.delete(second)
    fourth = ops.store.new_task("Fourth", "app")
    ops.start(fourth)
    ops.cancel(fourth)
    refused(third, fourth, "was cancelled")


def test_the_page_sets_and_ends_it(ops, web, task):
    ops.start(task)
    t = ops.store.new_task("Add logout", "app")
    url = f"/api/tasks/{t}/after"
    assert web.post(url, json={"task": task}).status_code == 200
    assert ops.store.task(t)["starts_after"] == task
    assert web.post(url, json={"task": None}).status_code == 200
    assert ops.store.task(t)["starts_after"] is None


def test_the_commands(ops, run, task, capsys):
    ops.start(task)
    run("new", "Add logout", "-p", "app", "--after", f"T{task}")
    t = int(capsys.readouterr().out.strip().removeprefix("T"))
    assert ops.store.task(t)["starts_after"] == task
    run("show", f"T{t}")
    run("ls")
    out = capsys.readouterr().out
    assert f"Starts after: T{task}" in out and f"active, starts after T{task}" in out
    run("edit", f"T{t}", "--after", "none")
    assert ops.store.task(t)["starts_after"] is None
    count = len(ops.store.tasks())
    with pytest.raises(CabanaError, match="No task"):
        run("new", "Lost", "-p", "app", "--after", "T99")
    assert len(ops.store.tasks()) == count  # all or nothing


def test_a_new_task_can_wait(ops, web, task):
    new = {"title": "Add logout", "project": "app", "after": task}
    t = web.post("/api/tasks", json=new).json()["created"]
    assert ops.store.task(t)["starts_after"] == task
    count = len(ops.store.tasks())
    assert web.post("/api/tasks", json=new | {"after": 99}).status_code == 409
    assert len(ops.store.tasks()) == count  # all or nothing
