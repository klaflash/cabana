"""Automerge that a workflow earns in a project."""
# ruff: noqa: F811

import json

import pytest
from conftest import sh
from fastapi.testclient import TestClient
from test_push import HOST, configure, host, remote, request, tree  # noqa: F401

from cabana import config, earned, revert, undo
from cabana.config import CabanaError
from cabana.store import automatic, now
from cabana.web.app import create_app, view


@pytest.fixture
def saved(ops, repo):
    """Settings in a file, because earning automerge changes it."""
    roles = "".join(f'{r} = "m"\n' for r in config.ROLES)
    path = json.dumps(str(repo))
    text = f'[models]\n{roles}\n[projects.app]\npath = {path}\nrunner_project = "app"\n'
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


def offer(ops, **kw):
    return earned.offered(ops, ops.store.item(push(ops, answer=None, **kw)))


def mine(ops):
    return config.load(ops.cfg.home).now.projects["app"].automerge_workflows


def test_it_is_offered_after_enough_approvals_in_a_row(saved):
    approve(saved, config.NEEDED - 1)
    assert offer(saved) is None
    push(saved, answer="Merged into main as abc1234.")
    assert offer(saved) == config.NEEDED
    assert offer(saved, workflow="complex") is None
    assert offer(saved, repo="web") is None  # the push is for another project
    push(saved, answer="Use a button.")
    assert offer(saved) is None


@pytest.mark.parametrize(
    "payload", [{"automatic": True}, {"approved_as": 3}, {"reverts": True}, {"repo": "web"}]
)
def test_these_approvals_do_not_count(saved, payload):
    approve(saved, config.NEEDED - 1)
    push(saved, **payload)
    assert offer(saved) is None


def test_what_cabana_sent_back_does_not_count_against_it(saved):
    approve(saved)
    push(saved, answer="The branch moved.", by_cabana=True)
    assert offer(saved) == config.NEEDED


def test_no_offer_where_a_setting_decides(saved):
    approve(saved)
    q = push(saved, answer=None)
    item = saved.store.item(q)
    assert earned.offered(saved, item)
    for value in (True, False):
        configure(saved, automerge=value)
        assert earned.offered(saved, item) is None
    configure(saved, automerge=None)
    saved.store.set("task", item["task_id"], automerge=0)
    assert earned.offered(saved, item) is None
    saved.store.set("task", item["task_id"], automerge=None)
    (saved.cfg.home / "automerge.md").write_text("---\nnope: ask\n---\n")
    assert earned.offered(saved, item) is None  # with a mistake in it, everything asks


def test_a_local_project_gets_the_offer_unless_every_push_would_still_ask(saved):
    approve(saved, local="main")
    assert offer(saved, local="main")
    (saved.cfg.home / "automerge.md").write_text("---\nno_remote: ask\n---\n")
    assert offer(saved, local="main") is None


def test_you_can_set_how_many_approvals_it_takes(saved):
    file = saved.cfg.home / "config.toml"
    text = file.read_text()
    file.write_text(text + "\n[push]\nautomerge_after = 3\n")
    saved.cfg.reload()
    approve(saved, 2)
    assert offer(saved) is None
    push(saved)
    assert offer(saved) == 3
    for bad in ("0", "true", '"3"'):
        file.write_text(text + f"\n[push]\nautomerge_after = {bad}\n")
        with pytest.raises(CabanaError, match="automerge_after"):
            config.load(saved.cfg.home)


def test_accepting_counts_from_the_next_push(saved, task, tree, host):
    approve(saved)
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request())
    earned.answer(saved, q, True)
    assert mine(saved) == ["simple"] and not automatic(saved.store.item(q))
    with pytest.raises(CabanaError, match="no longer"):
        earned.answer(saved, q, True)
    assert automatic(saved.store.item(saved.request_push(task, request())))
    saved.store.set("task", task, workflow="quick")
    assert not automatic(saved.store.item(saved.request_push(task, request())))


def test_after_a_no_or_a_removal_the_count_starts_again(saved):
    approve(saved)
    earned.answer(saved, push(saved, answer=None), False)
    assert mine(saved) == [] and offer(saved) is None
    approve(saved)
    earned.answer(saved, push(saved, answer=None), True)
    config.save_earned(saved.cfg.home, "app", "simple", False)
    saved.cfg.reload()
    assert offer(saved) is None
    approve(saved)
    assert offer(saved)


def test_sending_one_back_ends_it_and_undo_restores_it(saved, task, tree, host):
    config.save_earned(saved.cfg.home, "app", "simple", True)
    saved.cfg.reload()
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request(major_risks=["Deletes old logins."]))
    saved.answer(q, "Keep them.")
    lost = json.loads(saved.store.item(q)["payload"])["lost"]
    assert lost == {"project": "app", "workflow": "simple"} and mine(saved) == []
    undo.undo(saved, q)
    assert mine(saved) == ["simple"]
    assert "lost" not in json.loads(saved.store.item(q)["payload"])


def test_a_commit_after_the_request_does_not_end_it(saved, task, tree, host):
    config.save_earned(saved.cfg.home, "app", "simple", True)
    saved.cfg.reload()
    saved.store.set("task", task, workflow="simple")
    q = saved.request_push(task, request(major_risks=["Deletes old logins."]))
    sh("git", "commit", "--allow-empty", "-m", "more", cwd=tree)
    with pytest.raises(CabanaError, match="moved"):
        saved.approve(q)
    assert mine(saved) == ["simple"]
    assert json.loads(saved.store.item(q)["payload"])["by_cabana"]


def test_a_revert_ends_it(saved):
    approve(saved, config.NEEDED - 1)
    q = push(saved)
    t = saved.store.item(q)["task_id"]
    merged = json.dumps({"state": "merged", "checks": "passed"})
    saved.store.set("task", t, state="done", done_at=now(), pr=merged, pr_url="https://x/1")
    config.save_earned(saved.cfg.home, "app", "simple", True)
    saved.cfg.reload()
    assert revert.revert(saved, t) == [{"project": "app", "workflow": "simple"}]
    assert mine(saved) == [] and offer(saved) is None


def test_a_file_that_cannot_be_changed_keeps_the_card_open(saved):
    file = saved.cfg.home / "config.toml"
    file.write_text(file.read_text() + 'automerge_workflows = [\n  "simple",\n  "quick",\n]\n')
    saved.cfg.reload()
    q = push(saved, answer=None)
    with pytest.raises(CabanaError, match="by hand"):
        saved.answer(q, "Use a button.")
    assert saved.store.item(q)["state"] == "open"


@pytest.mark.parametrize("ends", ["\n", "\r\n"])
def test_the_file_keeps_its_layout(saved, ends):
    file = saved.cfg.home / "config.toml"
    before = ("# mine\n" + file.read_text()).replace("\n", ends).encode()
    file.write_bytes(before)
    for name in ("simple", "quick", "simple"):
        config.save_earned(saved.cfg.home, "app", name, True)
    assert mine(saved) == ["simple", "quick"]
    for name in ("simple", "quick"):
        config.save_earned(saved.cfg.home, "app", name, False)
    assert file.read_bytes() == before
    file.write_bytes(before + b'automerge_workflows = "simple"\n')
    with pytest.raises(CabanaError, match="list of names"):
        config.load(saved.cfg.home)


def test_the_page(saved, sup):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    approve(saved)
    q = push(saved, answer=None)
    [card] = view(saved, sup)["items"]
    assert card["earned"] == config.NEEDED
    out = client.post(f"/api/items/{q}/automerge", json={"accept": True}).json()
    assert out["items"][0]["earned"] is None
    assert client.get("/api/settings").json()["automerge"]["workflows"] == {"app": ["simple"]}
    out = client.post(f"/api/items/{q}/answer", json={"text": "Use a button."}).json()
    assert out["lost"] == [{"project": "app", "workflow": "simple"}]
    config.save_earned(saved.cfg.home, "app", "simple", True)
    body = {"project": "app", "workflow": "simple"}
    url = "/api/settings/automerge/workflow"
    out = client.post(url, json=body | {"on": False}).json()
    assert out["settings"]["automerge"]["workflows"] == {"app": []}
    assert client.post(url, json=body | {"on": True}).status_code == 409  # not earned again yet


def test_the_settings_offer_it_without_a_card(saved, sup):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    (saved.cfg.home / "automerge.md").write_text("---\nno_remote: ask\n---\n")
    approve(saved)
    approve(saved, 2, workflow="complex")
    approve(saved, workflow="gone")  # its file no longer exists
    assert earned.available(saved) == {"app": {}}  # it has no remote, so each would still ask
    (saved.cfg.home / "automerge.md").unlink()
    got = client.get("/api/settings").json()["automerge"]
    assert got["available"] == {"app": {"simple": config.NEEDED}}
    body = {"project": "app", "workflow": "simple", "on": True}
    got = client.post("/api/settings/automerge/workflow", json=body).json()["settings"]["automerge"]
    assert (got["workflows"], got["available"]) == ({"app": ["simple"]}, {"app": {}})


def test_the_approval_that_reaches_the_count_says_so(saved, sup, task, tree, remote, host):
    client = TestClient(create_app(sup), base_url=HOST, headers={"origin": HOST})
    saved.store.set("task", task, workflow="simple")
    approve(saved, config.NEEDED - 1)
    q = saved.request_push(task, request())
    out = client.post(f"/api/items/{q}/approve").json()
    assert out["reached"] == {"project": "app", "workflow": "simple"}
    assert earned.reached(saved, push(saved)) is None  # only once
