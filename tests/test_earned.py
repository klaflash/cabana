"""Automerge that a workflow earns in a project."""
# ruff: noqa: F811

import json
from dataclasses import replace

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_push import HOST, configure, host, remote, request, tree  # noqa: F401

from cabana import config, earned, revert, undo
from cabana.config import CabanaError
from cabana.store import automatic, now
from cabana.web.app import create_app, view

LOST = {"project": "app", "workflow": "simple"}


@pytest.fixture
def saved(ops, repo):
    """Settings in a file, with automerge once it is earned."""
    roles = "".join(f'{r} = "m"\n' for r in config.ROLES)
    path = json.dumps(str(repo))
    text = f'[models]\n{roles}\n[projects.app]\npath = {path}\nrunner_project = "app"\nautomerge = "earned"\n'
    (ops.cfg.home / "config.toml").write_text(text)
    ops.cfg.reload()
    return ops


def push(ops, workflow="simple", answer="Approved. https://x/1", project="app", **payload):
    """A push request that you answered, or without an answer one that waits."""
    t = ops.store.new_task("Old", project, workflow=workflow)
    p = {"commit": "c" * 40, "checks": [], "files": 1, "added": 1, "removed": 0, "major": []}
    q = ops.store.add_item(t, "push", "feat: x", "Does x.", payload=json.dumps(p | payload))
    if answer:
        ops.store.set("item", q, state="answered", answer=answer, answered_at=now())
    return q


def approve(ops, times=config.NEEDED, **kw):
    for _ in range(times):
        push(ops, **kw)


def on(ops, workflow="simple", project="app"):
    return earned.merges(ops.cfg.now, earned.streaks(ops), project, workflow)


def test_it_starts_after_enough_approvals_in_a_row(saved):
    approve(saved, config.NEEDED - 1)
    assert not on(saved)
    push(saved, answer="Merged into main as abc1234.")
    assert on(saved) and not on(saved, "complex") and not on(saved, None)
    push(saved, answer="Use a button.")
    assert not on(saved)
    approve(saved)
    assert on(saved)


@pytest.mark.parametrize(
    "payload", [{"automatic": True}, {"approved_as": 3}, {"reverts": True}, {"repo": "web"}]
)
def test_these_approvals_do_not_count(saved, payload):
    approve(saved, config.NEEDED - 1)
    push(saved, **payload)
    assert not on(saved)


def test_what_cabana_sent_back_does_not_count_against_it(saved):
    approve(saved)
    push(saved, answer="The branch moved.", by_cabana=True)
    assert on(saved)


@pytest.mark.parametrize(
    ("shared", "own", "want"),
    [
        ("earned", None, True),
        ("earned", False, False),
        (False, "earned", True),
        (False, None, False),
    ],
)
def test_a_project_can_differ(saved, shared, own, want):
    approve(saved)
    saved.cfg.now = replace(saved.cfg.now, automerge=shared)
    configure(saved, automerge=own)
    assert on(saved) is want


def test_a_push_merges_by_itself_once_earned(saved, task, tree, host):
    approve(saved)
    saved.store.set("task", task, workflow="simple")
    assert automatic(saved.store.item(saved.request_push(task, request())))
    risky = saved.request_push(task, request(major_risks=["Deletes old logins."]))
    assert not automatic(saved.store.item(risky))
    saved.store.set("task", task, automerge=0)  # /ask
    assert not automatic(saved.store.item(saved.request_push(task, request())))
    saved.store.set("task", task, automerge=None, workflow="quick")
    assert not automatic(saved.store.item(saved.request_push(task, request())))


def test_sending_one_back_ends_it_and_undo_restores_it(saved, task, tree, host):
    approve(saved)
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request(major_risks=["Deletes old logins."]))
    saved.answer(q, "Keep them.")
    assert json.loads(saved.store.item(q)["payload"])["lost"] == LOST
    assert not on(saved)
    undo.undo(saved, q)
    assert on(saved) and "lost" not in json.loads(saved.store.item(q)["payload"])


def test_it_says_nothing_if_there_was_nothing_to_lose(saved, task, tree, host):
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request())
    saved.answer(q, "Use a button.")
    assert json.loads(saved.store.item(q)["payload"])["lost"] is None


def test_a_commit_after_the_request_does_not_end_it(saved, task, tree, host):
    approve(saved)
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request(major_risks=["Deletes old logins."]))
    sh("git", "commit", "--allow-empty", "-m", "more", cwd=tree)
    with pytest.raises(CabanaError, match="moved"):
        saved.approve(q)
    assert on(saved) and json.loads(saved.store.item(q)["payload"])["by_cabana"]


def test_a_revert_ends_it(saved):
    approve(saved, config.NEEDED - 1)
    t = saved.store.item(push(saved))["task_id"]
    merged = json.dumps({"state": "merged", "checks": "passed"})
    saved.store.set("task", t, state="done", done_at=now(), pr=merged, pr_url="https://x/1")
    assert on(saved)
    assert revert.revert(saved, t) == [LOST]
    assert not on(saved)
    approve(saved)
    assert on(saved)


def test_the_file(saved):
    file = saved.cfg.home / "config.toml"
    text = file.read_text()
    file.write_text(text + "\n[push]\nautomerge_after = 3\n")
    saved.cfg.reload()
    approve(saved, 2)
    assert not on(saved)
    push(saved)
    assert on(saved)
    config.save_automerge(saved.cfg.home, None, "earned")
    config.save_automerge(saved.cfg.home, "app", None)
    assert config.load(saved.cfg.home).now.automerge_for("app") == "earned"
    for line in ("automerge_after = 0", "automerge_after = true", 'automerge = "yes"'):
        file.write_text(text + f"\n[push]\n{line}\n")
        with pytest.raises(CabanaError, match="automerge"):
            config.load(saved.cfg.home)


def test_the_page(saved, sup):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    approve(saved, config.NEEDED)
    approve(saved, 2, workflow="complex")
    q = push(saved, answer=None)

    def last_step():
        flows = {w["name"]: w for w in view(saved, sup)["workflows"]}
        return flows["simple"]["steps"][-1]["name"]

    got = client.get("/api/settings").json()["automerge"]
    assert got["counts"] == {"simple": {"app": config.NEEDED}, "complex": {"app": 2}}
    assert (got["all"], got["projects"], got["after"]) == (False, {"app": "earned"}, config.NEEDED)
    assert last_step() == "Automatic approval"
    out = client.post(f"/api/items/{q}/answer", json={"text": "Use a button."}).json()
    assert out["lost"] == [LOST] and last_step() == "Your approval"
    for value, want in ((False, 200), ("earned", 200), (None, 200), ("yes", 422)):
        body = {"project": "app", "value": value}
        assert client.post("/api/settings/automerge", json=body).status_code == want


def test_the_approval_that_earns_it_says_so(saved, sup, task, tree, remote, host):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    saved.store.set("task", task, workflow="simple")
    approve(saved, config.NEEDED - 1)
    q = saved.request_push(task, request())
    assert client.post(f"/api/items/{q}/approve").json()["reached"] == LOST
    assert earned.reached(saved, push(saved)) is None  # only once
